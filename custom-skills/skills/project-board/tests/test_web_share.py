"""Tests for the Cloudflare tunnel share, its web server, and the old tailnet way."""
import contextlib, fcntl, http.client, io, os, socket, subprocess, time, unittest
from unittest import mock

from tests.base import BOARD, BoardTest, fake
from engine import VERSION, cli, project, share, store as store_mod, timer, web

URL = "https://board.example.com/"
TOKEN_TEXT = "plain-tunnel-token-content"


def read_text(path):
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def settings():
    return {"projectBoard": 1, "name": "demo", "mainRef": "main", "readRefs": [], "denyPaths": [],
            "adapters": {}, "lanes": [{"id": "core", "name": "Core", "serial": True}],
            "limits": {"recordBehindMinutes": 60, "questionHours": 24, "silentMinutes": 20}, "push": False}


@contextlib.contextmanager
def ready(cloudflared="/opt/cloudflared/cloudflared"):
    """cloudflared found, a fixed HOME and a fixed unit PATH, so the unit texts can be compared exactly."""
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(share.shutil, "which",
                                              lambda name: cloudflared if name == "cloudflared" else None))
        stack.enter_context(mock.patch.dict(os.environ, {"HOME": "/home/tester"}))
        stack.enter_context(mock.patch.object(timer, "_fixed_path", lambda bin_dir: bin_dir + ":" + timer.BASE_PATH))
        yield


class ShareTunnelTest(BoardTest):
    def set_config(self, url=URL, token=None, port=None, mode=0o600):
        data = {"url": url, "tokenFile": token if token else os.path.join(self.root, "token.txt")}
        if port is not None:
            data["port"] = port
        os.makedirs(self.config, exist_ok=True)
        project.write_json(os.path.join(self.config, "share.json"), data)
        write_text(data["tokenFile"], TOKEN_TEXT + "\n")
        os.chmod(data["tokenFile"], mode)
        return data

    def curl_answer(self, text):
        os.makedirs(os.path.join(self.home, "dry"), exist_ok=True)
        project.write_json(os.path.join(self.home, "dry", "curl.json"), {"stdout": text})

    def curl_per_url(self, answers):
        """Different answers per call: the curl target decides; the call is logged like the dry stub logs it."""
        real = project.run
        def run(program, args, input=None, timeout=20, check=True):
            if program == "curl":
                os.makedirs(os.path.join(self.home, "dry"), exist_ok=True)
                with open(os.path.join(self.home, "dry.log"), "a", encoding="utf-8") as handle:
                    handle.write("curl %d\n" % len(args))
                return answers.get(str(args[-1]), "")
            return real(program, args, input=input, timeout=timeout, check=check)
        return mock.patch.object(project, "run", run)

    def calls(self):
        path = os.path.join(self.home, "dry.log")
        log = read_text(path) if os.path.exists(path) else ""
        return [line for line in log.splitlines() if line.startswith(("curl", "systemctl", "tailscale"))]

    def _cli(self, args, cwd):
        old, buf = os.getcwd(), io.StringIO()
        os.chdir(cwd)
        try:
            with contextlib.redirect_stdout(buf):
                code = cli.main(list(args))
        finally:
            os.chdir(old)
        return code, buf.getvalue().strip()

    def _two(self):
        return "systemctl %d" % (2 + (1 if timer._kind(self.units) == "user" else 0))

    def _up(self):
        """The logged calls of one successful share: two sign-in checks, reload, enable, restart, is-active."""
        u = 1 if timer._kind(self.units) == "user" else 0
        return ["curl 8", "curl 8", "systemctl %d" % (1 + u)] + ["systemctl %d" % (2 + u)] * 6

    def test_without_config_it_says_how_and_exits_1(self):
        repo = self.repo()
        with self.assertRaises(cli.Stop) as caught:
            share.share()
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(str(caught.exception),
                         "Not set up yet: guides/share.md says how. Inside your Tailscale network: board share --tailscale")
        self.assertEqual(self.calls(), [])
        code, out = self._cli(["share"], repo)
        self.assertEqual((code, out), (1, str(caught.exception)))

    def test_the_local_checks_refuse_before_anything_starts(self):
        token = os.path.join(self.root, "token.txt")
        self.set_config(url="http://board.example.com/")
        with self.assertRaises(RuntimeError) as caught:
            share.share()
        self.assertIn("https://", str(caught.exception))
        self.set_config(url="https://")
        with self.assertRaises(RuntimeError) as caught:
            share.share()
        self.assertIn("host", str(caught.exception))
        self.set_config(token=os.path.join(self.root, "gone.txt"))
        os.unlink(os.path.join(self.root, "gone.txt"))
        with self.assertRaises(RuntimeError) as caught:
            share.share()
        self.assertIn("is missing", str(caught.exception))
        self.set_config(mode=0o644)
        with self.assertRaises(RuntimeError) as caught:
            share.share()
        self.assertEqual(str(caught.exception), "%s can be read by others. Run: chmod 600 %s" % (token, token))
        os.chmod(token, 0o640)
        with self.assertRaises(RuntimeError):
            share.share()
        os.chmod(token, 0o600)
        with mock.patch.object(share.shutil, "which", return_value=None), self.assertRaises(RuntimeError) as caught:
            share.share()
        self.assertIn("cloudflared", str(caught.exception))
        self.assertEqual(self.calls(), [])
        self.assertFalse(os.path.exists(os.path.join(self.units, share.WEB_SERVICE)))
        self.assertFalse(os.path.exists(os.path.join(self.units, share.TUNNEL_SERVICE)))

    def test_without_a_sign_in_it_refuses_and_stops_an_existing_tunnel(self):
        self.set_config()
        os.makedirs(self.units, exist_ok=True)
        write_text(os.path.join(self.units, share.TUNNEL_SERVICE), "# old unit\n")
        self.curl_answer("200 <html>everybody</html>")
        with ready(), self.assertRaises(RuntimeError) as caught:
            share.share()
        self.assertIn("%s does not ask for a sign-in, or does not answer. Nothing is shared." % URL,
                      str(caught.exception))
        self.assertIn("Set up Cloudflare Access first (guides/share.md)", str(caught.exception))
        self.assertEqual(self.calls(), ["curl 8", self._two(), self._two()])  # stop and disable, nothing starts
        self.assertTrue(os.path.exists(os.path.join(self.units, share.TUNNEL_SERVICE)))  # stopped, not removed
        self.assertFalse(os.path.exists(os.path.join(self.units, share.WEB_SERVICE)))
        self.assertFalse(os.path.exists(os.path.join(self.home, "tunnel.json")))
        os.unlink(os.path.join(self.home, "dry", "curl.json"))  # no answer at all counts as not protected
        with ready(), self.assertRaises(RuntimeError):
            share.share()
        self.assertEqual(len(self.calls()), 6)

    def test_the_sign_in_must_really_be_cloudflare_access(self):
        self.set_config()
        for target in ("https://example.com/elsewhere", "https://evil-cloudflareaccess.com/in",
                       "https://x.cloudflareaccess.com.evil.com/", "https://cloudflareaccess.com/"):
            self.curl_answer("302 " + target)
            with ready(), self.assertRaises(RuntimeError) as caught:
                share.share()
            self.assertIn("does not ask for a sign-in", str(caught.exception))
            self.assertFalse(os.path.exists(os.path.join(self.home, "tunnel.json")))
        self.curl_answer("302 https://acme.cloudflareaccess.com/cdn-cgi/access/login/board.example.com?k=1")
        with ready():
            self.assertEqual(share.share(), ["Shared at %s (sign-in needed)" % URL])
        self.assertTrue(os.path.exists(os.path.join(self.home, "tunnel.json")))

    def test_protected_writes_exact_units_in_order_and_never_shows_the_token(self):
        token = os.path.join(self.root, "token.txt")
        self.set_config(token=token)
        self.curl_answer("302 https://acme.cloudflareaccess.com/cdn-cgi/access/login?k=1")
        with ready():
            lines = share.share()
        self.assertEqual(lines, ["Shared at %s (sign-in needed)" % URL])
        wanted = "multi-user.target" if timer._kind(self.units) == "system" else "default.target"
        web = "\n".join([
            "# project-board %s" % VERSION,
            "[Unit]",
            "Description=Project board page on the loopback address",
            "After=network-online.target",
            "",
            "[Service]",
            "ExecStart=%s _serve 8089" % os.path.join(self.bin, "board"),
            "Restart=always",
            "RestartSec=5",
            "MemoryMax=200M",
            "TasksMax=64",
            "NoNewPrivileges=true",
            "PrivateTmp=true",
            "ProtectSystem=strict",
            "ProtectHome=read-only",
            "Environment=HOME=/home/tester PATH=%s:%s" % (self.bin, timer.BASE_PATH),
            "",
            "[Install]",
            "WantedBy=%s" % wanted,
        ]) + "\n"
        tunnel = "\n".join([
            "# project-board %s" % VERSION,
            "[Unit]",
            "Description=Project board tunnel behind the Cloudflare sign-in",
            "After=network-online.target %s" % share.WEB_SERVICE,
            "Wants=network-online.target",
            "",
            "[Service]",
            "ExecStart=/opt/cloudflared/cloudflared tunnel --no-autoupdate run --token-file %s" % token,
            "Restart=always",
            "RestartSec=5",
            "MemoryMax=200M",
            "NoNewPrivileges=true",
            "PrivateTmp=true",
            "",
            "[Install]",
            "WantedBy=%s" % wanted,
        ]) + "\n"
        self.assertEqual(read_text(os.path.join(self.units, share.WEB_SERVICE)), web)
        self.assertEqual(read_text(os.path.join(self.units, share.TUNNEL_SERVICE)), tunnel)
        self.assertEqual(project.read_json(os.path.join(self.home, "tunnel.json")), {"url": URL, "port": 8089})
        self.assertTrue(os.path.isdir(os.path.join(self.home, "site")))  # the folder is made for the unit
        one = 1 + (1 if wanted == "default.target" else 0)
        self.assertEqual(self.calls(), ["curl 8", "curl 8", "systemctl %d" % one] + ["systemctl %d" % (one + 1)] * 6)
        leaked = web + tunnel + read_text(os.path.join(self.home, "dry.log")) + "\n".join(lines)
        self.assertNotIn(TOKEN_TEXT, leaked)

    def test_a_second_call_restarts_and_takes_in_a_new_token(self):
        self.set_config()
        self.curl_answer("302 https://acme.cloudflareaccess.com/login")
        with ready():
            first = share.share()
            write_text(os.path.join(self.root, "token.txt"), "a different token in the same file\n")
            os.chmod(os.path.join(self.root, "token.txt"), 0o600)
            before = len(self.calls())
            again = share.share()
        self.assertEqual(again, first)
        self.assertEqual(self.calls()[before:], self._up())  # restart on every call, also with the same units
        self.assertEqual(project.read_json(os.path.join(self.home, "tunnel.json")), {"url": URL, "port": 8089})

    def test_a_second_call_with_a_removed_sign_in_refuses_and_stops_the_tunnel(self):
        self.set_config()
        self.curl_answer("302 https://acme.cloudflareaccess.com/login")
        with ready():
            self.assertEqual(share.share(), ["Shared at %s (sign-in needed)" % URL])
        two = self._two()
        started = len(self.calls())
        self.curl_answer("200 <html>open</html>")  # the Access application was removed
        with ready(), self.assertRaises(RuntimeError) as caught:
            share.share()
        self.assertIn("%s does not ask for a sign-in" % URL, str(caught.exception))
        self.assertEqual(self.calls()[started:], ["curl 8", two, two])  # the page itself refuses; stop and disable
        self.assertTrue(os.path.exists(os.path.join(self.units, share.TUNNEL_SERVICE)))  # stopped, not removed
        self.assertTrue(os.path.exists(os.path.join(self.units, share.WEB_SERVICE)))
        self.assertTrue(os.path.exists(os.path.join(self.home, "tunnel.json")))

    def test_a_refused_call_is_repaired_by_the_next_one(self):
        self.set_config()
        self.curl_answer("302 https://acme.cloudflareaccess.com/login")
        with ready():
            self.assertEqual(share.share(), ["Shared at %s (sign-in needed)" % URL])
            self.curl_answer("200 <html>open</html>")  # the Access application was removed
            with self.assertRaises(RuntimeError):
                share.share()
            self.curl_answer("302 https://acme.cloudflareaccess.com/login")  # the sign-in is back
            before = len(self.calls())
            lines = share.share()
        self.assertEqual(lines, ["Shared at %s (sign-in needed)" % URL])
        self.assertEqual(self.calls()[before:], self._up())  # the stopped tunnel is started again
        self.assertEqual(project.read_json(os.path.join(self.home, "tunnel.json")), {"url": URL, "port": 8089})

    def test_a_unit_that_does_not_start_is_an_error(self):
        self.set_config()
        self.curl_answer("302 https://acme.cloudflareaccess.com/login")
        os.makedirs(os.path.join(self.home, "dry"), exist_ok=True)
        project.write_json(os.path.join(self.home, "dry", "systemctl.json"), {"stdout": "inactive"})
        project.write_json(os.path.join(self.home, "tunnel.json"), {"url": URL, "port": 8089})
        u = 1 if timer._kind(self.units) == "user" else 0
        with ready(), self.assertRaises(RuntimeError) as caught:
            share.share()
        self.assertEqual(str(caught.exception), "%s did not start. Look at: journalctl%s -u %s"
                         % (share.WEB_SERVICE, " --user" if u else "", share.WEB_SERVICE))
        self.assertFalse(os.path.exists(os.path.join(self.home, "tunnel.json")))
        self.assertEqual(self.calls(), ["curl 8", "curl 8", "systemctl %d" % (1 + u)]
                         + ["systemctl %d" % (2 + u)] * 5 + ["systemctl %d" % (3 + u)])  # disable --now tunnel

    def test_off_keeps_the_state_when_a_unit_stays_active(self):
        self.set_config()
        self.curl_answer("302 https://acme.cloudflareaccess.com/login")
        with ready():
            self.assertEqual(share.share(), ["Shared at %s (sign-in needed)" % URL])
        os.makedirs(os.path.join(self.home, "dry"), exist_ok=True)
        project.write_json(os.path.join(self.home, "dry", "systemctl.json"), {"stdout": "active"})
        with ready(), self.assertRaises(RuntimeError) as caught:
            share.share(off=True)
        self.assertEqual(str(caught.exception), "%s is still running" % share.TUNNEL_SERVICE)
        self.assertTrue(os.path.exists(os.path.join(self.units, share.TUNNEL_SERVICE)))
        self.assertTrue(os.path.exists(os.path.join(self.units, share.WEB_SERVICE)))
        self.assertTrue(os.path.exists(os.path.join(self.home, "tunnel.json")))

    def test_off_leaves_a_foreign_unit_file_alone(self):
        os.makedirs(self.units, exist_ok=True)
        write_text(os.path.join(self.units, share.TUNNEL_SERVICE), "# someone elses tunnel\n[Unit]\n")
        project.write_json(os.path.join(self.home, "tunnel.json"), {"url": URL, "port": 8089})
        lines = share.share(off=True)
        self.assertEqual(lines, ["stopped sharing at %s" % URL, "left alone: %s" % share.TUNNEL_SERVICE])
        self.assertTrue(os.path.exists(os.path.join(self.units, share.TUNNEL_SERVICE)))  # a foreign file stays
        self.assertFalse(os.path.exists(os.path.join(self.home, "tunnel.json")))
        self.assertEqual(self.calls(), [])  # nothing of ours: nothing disabled, nothing asked

    def test_a_taken_lock_refuses(self):
        self.set_config()
        self.curl_answer("302 https://acme.cloudflareaccess.com/login")
        os.makedirs(self.home, exist_ok=True)
        fd = os.open(os.path.join(self.home, "share.lock"), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with ready(), self.assertRaises(RuntimeError) as caught:
                share.share()
            self.assertEqual(str(caught.exception), "another board share is running")
            self.assertEqual(self.calls(), [])  # nothing ran under the foreign lock
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        with ready():
            self.assertEqual(share.share(), ["Shared at %s (sign-in needed)" % URL])  # free again

    def test_a_data_file_without_sign_in_refuses_and_starts_nothing(self):
        self.set_config()
        answers = {URL: "302 https://acme.cloudflareaccess.com/login",
                   URL + "projects.js": "200 <html>data</html>"}
        with self.curl_per_url(answers), ready(), self.assertRaises(RuntimeError) as caught:
            share.share()
        self.assertIn("does not ask for a sign-in, or does not answer. Nothing is shared.", str(caught.exception))
        self.assertEqual(self.calls(), ["curl 8", "curl 8"])  # both addresses asked, nothing started
        self.assertFalse(os.path.exists(os.path.join(self.units, share.WEB_SERVICE)))
        self.assertFalse(os.path.exists(os.path.join(self.units, share.TUNNEL_SERVICE)))
        self.assertFalse(os.path.exists(os.path.join(self.home, "tunnel.json")))

    def test_off_stops_removes_and_then_says_nothing_to_stop(self):
        self.set_config()
        self.curl_answer("302 https://acme.cloudflareaccess.com/login")
        with ready():
            share.share()
            lines = share.share(off=True)
        self.assertEqual(lines, ["stopped sharing at %s" % URL])
        self.assertFalse(os.path.exists(os.path.join(self.units, share.WEB_SERVICE)))
        self.assertFalse(os.path.exists(os.path.join(self.units, share.TUNNEL_SERVICE)))
        self.assertFalse(os.path.exists(os.path.join(self.home, "tunnel.json")))
        u = 1 if timer._kind(self.units) == "user" else 0
        self.assertEqual(self.calls()[-5:], ["systemctl %d" % (3 + u), "systemctl %d" % (3 + u),
                                             "systemctl %d" % (2 + u), "systemctl %d" % (2 + u),
                                             "systemctl %d" % (1 + u)])  # disable both, ask twice, reload
        with ready():
            self.assertEqual(share.share(off=True), ["nothing to stop: sharing was not started here"])
        self.assertEqual(len(self.calls()), 14)

    def test_the_command_itself_shares_and_prints_the_address(self):
        repo = self.repo()
        self.set_config()
        self.curl_answer("302 https://acme.cloudflareaccess.com/login")
        fakebin = os.path.join(self.root, "fakebin")
        os.makedirs(fakebin, exist_ok=True)
        exe = os.path.join(fakebin, "cloudflared")
        write_text(exe, "#!/bin/sh\nexit 0\n")
        os.chmod(exe, 0o755)
        env = dict(os.environ, PATH=fakebin + os.pathsep + os.environ.get("PATH", ""))
        outputs = []
        for _round in range(2):
            result = subprocess.run([BOARD, "share"], cwd=repo, capture_output=True, text=True, env=env, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            outputs.append(result.stdout)
        self.assertIn("Shared at %s (sign-in needed)" % URL, outputs[0])
        self.assertEqual(outputs[1], outputs[0])  # the second call changes nothing
        self.assertTrue(os.path.exists(os.path.join(self.units, share.TUNNEL_SERVICE)))
        code, out = self._cli(["share", "--off"], repo)
        self.assertEqual((code, out), (0, "stopped sharing at %s" % URL))
        self.assertFalse(os.path.exists(os.path.join(self.units, share.TUNNEL_SERVICE)))

    def test_the_port_flag_only_goes_with_tailscale(self):
        repo = self.repo()
        usage = "Usage: board share [--tailscale [--port N]] [--off]"
        code, out = self._cli(["share", "--port", "9000"], repo)
        self.assertEqual((code, out), (2, usage))
        code, out = self._cli(["share", "--port", "x"], repo)
        self.assertEqual((code, out), (2, usage))
        code, out = self._cli(["share", "--tailscale", "--port", "x"], repo)
        self.assertEqual((code, out), (2, "--port needs a number."))
        code, out = self._cli(["share", "--bogus"], repo)
        self.assertEqual((code, out), (2, usage))
        code, out = self._cli(["share", "extra"], repo)
        self.assertEqual((code, out), (2, usage))

    def test_the_tailscale_way_is_what_it_was(self):
        os.makedirs(os.path.join(self.home, "dry"), exist_ok=True)
        project.write_json(os.path.join(self.home, "dry", "tailscale.json"),
                           {"stdout": "Available within your tailnet:\nhttps://box.example/\n"})
        lines = share.tailscale(port=8123)
        self.assertEqual(lines, ["Shared at https://box.example/"])
        self.assertEqual(project.read_json(os.path.join(self.home, "share.json")),
                         {"url": "https://box.example/", "port": 8123})
        self.assertEqual(share.tailscale(port=8123), lines)
        self.assertEqual(len([l for l in self.calls() if l == "tailscale 4"]), 1)
        self.assertEqual(share.tailscale(port=8123, off=True), ["stopped sharing on port 8123"])
        self.assertFalse(os.path.exists(os.path.join(self.home, "share.json")))
        count = len([l for l in self.calls() if l == "tailscale 3"])
        self.assertEqual(share.tailscale(port=8123, off=True), ["nothing to stop: sharing was not started here"])
        self.assertEqual(len([l for l in self.calls() if l == "tailscale 3"]), count)

    def test_where_names_the_tunnel_then_the_tailnet_then_the_file(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        store_mod.Store(found).create(settings())
        site = "file://" + os.path.join(found.site_dir, "index.html")
        code, out = self._cli(["where"], repo)
        self.assertEqual(out.splitlines(), [site])
        project.write_json(os.path.join(self.home, "share.json"), {"url": "https://box.example/", "port": 8088})
        code, out = self._cli(["where"], repo)
        self.assertEqual(out.splitlines(), ["https://box.example/", site])
        project.write_json(os.path.join(self.home, "tunnel.json"), {"url": "https://tunnel.example/", "port": 8089})
        code, out = self._cli(["where"], repo)
        self.assertEqual(out.splitlines(), ["https://tunnel.example/", site])

    def test_removing_the_last_project_ends_the_timer_and_the_sharing(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        os.makedirs(self.units, exist_ok=True)
        names = (timer.SERVICE, timer.TIMER, share.WEB_SERVICE, share.TUNNEL_SERVICE)
        for name in names:
            write_text(os.path.join(self.units, name), "# project-board %s\n[Unit]\n" % VERSION)
        project.write_json(os.path.join(self.home, "tunnel.json"), {"url": "https://tunnel.example/", "port": 8089})
        code, out = self.board("remove", cwd=repo)
        self.assertEqual(code, 0, out)
        self.assertIn("Removed", out)
        self.assertIn("removed the timer", out)
        self.assertIn("stopped sharing at https://tunnel.example/", out)
        self.assertNotIn("left alone", out)
        for name in names:
            self.assertFalse(os.path.exists(os.path.join(self.units, name)), name)
        self.assertFalse(os.path.exists(os.path.join(self.home, "tunnel.json")))
        u = 1 if timer._kind(self.units) == "user" else 0
        log = "\n".join(self.calls())
        self.assertEqual(log.count("systemctl %d" % (3 + u)), 3)  # two share disables and the timer's
        self.assertEqual(log.count("systemctl %d" % (1 + u)), 2)  # two daemon-reload
        project.register(project.find(self.repo("other")), "tester")
        project.register(project.find(repo), "tester")
        for name in names:
            write_text(os.path.join(self.units, name), "# project-board %s\n[Unit]\n" % VERSION)
        code, out = self.board("remove", found.id, cwd=repo)
        self.assertEqual(code, 0, out)
        self.assertNotIn("removed the timer", out)
        self.assertTrue(os.path.exists(os.path.join(self.units, timer.SERVICE)))

    def test_an_unreadable_registration_keeps_the_timer_and_the_sharing(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        os.makedirs(self.units, exist_ok=True)
        names = (timer.SERVICE, timer.TIMER, share.WEB_SERVICE, share.TUNNEL_SERVICE)
        for name in names:
            write_text(os.path.join(self.units, name), "# project-board %s\n[Unit]\n" % VERSION)
        project.write_json(os.path.join(self.home, "tunnel.json"), {"url": "https://tunnel.example/", "port": 8089})
        os.makedirs(os.path.join(self.home, "projects", "broken.json"))  # counts as a project, reads as none
        code, out = self.board("remove", found.id, cwd=repo)
        self.assertEqual(code, 0, out)
        self.assertIn("Removed", out)
        self.assertNotIn("removed the timer", out)
        self.assertNotIn("stopped sharing", out)
        for name in names:
            self.assertTrue(os.path.exists(os.path.join(self.units, name)), name)
        self.assertTrue(os.path.exists(os.path.join(self.home, "tunnel.json")))
        self.assertEqual(project.registered(), [])  # registered() is empty, the folder is not


class WebServerTest(BoardTest):
    def _free_port(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        return port

    def _site(self):
        site = os.path.join(self.home, "site")
        os.makedirs(os.path.join(site, "docs"), exist_ok=True)
        os.makedirs(os.path.join(site, "days"), exist_ok=True)
        write_text(os.path.join(site, "index.html"), "<html>the board</html>\n")
        write_text(os.path.join(site, "docs", "a.js"), "window.BOARD = {};\n")
        write_text(os.path.join(site, ".secret"), "hidden\n")
        outside = os.path.join(self.root, "outside.txt")
        write_text(outside, "outside\n")
        os.symlink(outside, os.path.join(site, "link.txt"))
        return site

    def _server(self, port):
        proc = subprocess.Popen([BOARD, "_serve", str(port)], cwd=self.root, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=os.environ.copy())
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and proc.poll() is None:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
                return proc
            except OSError:
                time.sleep(0.05)
        proc.terminate()
        out, err = proc.communicate(timeout=10)
        self.fail("the server did not start: %s %s" % (out.strip(), err.strip()))

    def _stop(self, proc):
        proc.terminate()
        proc.communicate(timeout=15)
        self.assertEqual(proc.returncode, 0, "SIGTERM must end the server with exit code 0")

    def _get(self, port, path, method="GET", data=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request(method, path, body=data)
            answer = conn.getresponse()
            return answer.status, answer.getheaders(), answer.read()
        finally:
            conn.close()

    def _check_headers(self, headers):
        names = dict(headers)
        self.assertEqual(names["X-Robots-Tag"], "noindex, nofollow")
        self.assertEqual(names["Referrer-Policy"], "no-referrer")
        self.assertEqual(names["X-Content-Type-Options"], "nosniff")
        self.assertEqual(names["Cache-Control"], "no-cache")

    def _bound_host(self, port):
        with open("/proc/net/tcp", "r", encoding="utf-8") as handle:
            rows = handle.read().splitlines()
        found = []
        for row in rows[1:]:
            parts = row.split()
            if len(parts) < 4:
                continue
            host, _sep, hport = parts[1].rpartition(":")
            if int(hport, 16) == port and parts[3] == "0A":
                found.append(host)
        self.assertTrue(found, "no listener on port %d" % port)
        return found[0]

    def test_the_server_serves_only_the_site_folder(self):
        port = self._free_port()
        self._site()
        proc = self._server(port)
        try:
            status, headers, body = self._get(port, "/")
            self.assertEqual((status, body.decode()), (200, "<html>the board</html>\n"))
            self._check_headers(headers)
            status, headers, body = self._get(port, "/", method="HEAD")
            self.assertEqual(status, 200)
            self.assertEqual(body, b"")
            self.assertEqual(dict(headers)["Content-Length"], str(len("<html>the board</html>\n")))
            self._check_headers(headers)
            for path in ("/missing.html", "/docs/missing.js", "/docs/", "/days/"):
                status, headers, _body = self._get(port, path)
                self.assertEqual(status, 404, path)
                self._check_headers(headers)
            status, headers, _body = self._get(port, "/docs")
            self.assertEqual(status, 301)
            self.assertEqual(dict(headers)["Location"], "/docs/")
            self._check_headers(headers)
            for path in ("/../state/x", "/%2e%2e/state/x", "/docs/../.secret", "/.secret", "/link.txt", "/.well-known/x"):
                status, _headers, _body = self._get(port, path)
                self.assertEqual(status, 404, path)
            status, headers, _body = self._get(port, "/", method="POST", data=b"nope")
            self.assertEqual(status, 405)
            self._check_headers(headers)
            self.assertEqual(self._bound_host(port), "0100007F")
            with self.assertRaises(OSError):
                socket.create_connection(("127.0.0.2", port), timeout=2).close()
            self._stop(proc)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=10)

    def test_sigterm_ends_the_server_cleanly(self):
        port = self._free_port()
        self._site()
        proc = self._server(port)
        try:
            started = time.monotonic()
            self._stop(proc)
            self.assertLess(time.monotonic() - started, 10)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=10)

    def test_a_slow_client_cannot_hold_a_thread_for_ever(self):
        self.assertEqual(web._Handler.timeout, 30)


if __name__ == "__main__":
    unittest.main()
