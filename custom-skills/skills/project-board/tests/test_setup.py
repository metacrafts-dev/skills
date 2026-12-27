"""Tests for engine.setup, timer, share and fetchlib."""
import hashlib, json, os, socket, subprocess
from unittest import mock
from tests.base import BOARD, BoardTest, SKILL_ROOT, fake
from engine import VERSION, fetchlib, project, share, store as store_mod, sync, timer
from engine import setup

def read_text(path):
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()

def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)

def fake_sync(found, by=None, force=False):
    write_text(os.path.join(found.site_dir, "data", "meta.js"),
               "window.BOARD = window.BOARD || {};\nwindow.BOARD.meta = {};\n")
    return {"ok": True, "at": project.now()}

class SetupTest(BoardTest):
    def _installed(self):
        parent = os.path.join(self.home, "engine")
        names = sorted(n for n in os.listdir(parent)
                       if os.path.isdir(os.path.join(parent, n)) and n.startswith(VERSION + "-"))
        self.assertTrue(names)
        return os.path.join(parent, names[-1])

    def test_setup_makes_branch_defaults_link_timer_engine_and_note(self):
        repo = self.repo()
        write_text(os.path.join(repo, "AGENTS.md"), "# Agents\n")
        found = project.find(repo)
        with mock.patch.object(sync, "sync", side_effect=fake_sync):
            lines = setup.run(repo)
        for line in lines:
            self.assertTrue(line.startswith(("made", "already there", "needs you")), line)
        joined = "\n".join(lines)
        self.assertIn("made the board branch", joined)
        self.assertIn("made the project registration", joined)
        self.assertIn("made the board link", joined)
        self.assertIn("made the timer", joined)
        self.assertIn("made the first refresh", joined)
        self.assertIn("needs you: add this note to AGENTS.md", joined)
        self.assertIn("board ask", joined)
        branch = store_mod.Store(found)
        self.assertEqual(branch.branch(), "board")
        board = branch.read("board.json")
        self.assertEqual(board["mainRef"], "main")
        self.assertEqual(board["lanes"], [{"id": "core", "name": "Core", "serial": True}])
        self.assertEqual(board["limits"], {"recordBehindMinutes": 60, "questionHours": 24, "silentMinutes": 20})
        self.assertTrue(os.path.isfile(os.path.join(self.home, "projects", found.id + ".json")))
        link = os.path.join(self.bin, "board")
        installed = self._installed()
        self.assertTrue(os.path.islink(link))
        self.assertEqual(os.path.realpath(link), os.path.realpath(os.path.join(installed, "board")))
        self.assertTrue(os.path.isfile(os.path.join(installed, "board")))
        service = read_text(os.path.join(self.units, timer.SERVICE))
        timer_text = read_text(os.path.join(self.units, timer.TIMER))
        for piece in ("Type=oneshot", "Nice=15", "IOSchedulingClass=idle", "TimeoutStartSec=10min",
                      "Environment=HOME=", "ExecStart=%s sync --all" % os.path.join(self.bin, "board")):
            self.assertIn(piece, service)
        for piece in ("OnBootSec=1min", "OnUnitActiveSec=2min", "AccuracySec=15s"):
            self.assertIn(piece, timer_text)
        info = project.read_json(os.path.join(self.home, "engine.json"), {})
        self.assertEqual(info["version"], VERSION)
        self.assertEqual(os.path.realpath(info["path"]), os.path.realpath(installed))
        self.assertIn(info["timer"], ("system", "user"))
        log = read_text(os.path.join(self.home, "dry.log"))
        self.assertEqual(log.count("systemctl 3"), 1)
        note = read_text(os.path.join(SKILL_ROOT, "forms", "note.md")).strip()
        write_text(os.path.join(repo, "AGENTS.md"), "# Agents\n\n" + note + "\n")
        write_text(os.path.join(repo, "CLAUDE.md"), "# Claude\n")
        with mock.patch.object(sync, "sync", side_effect=fake_sync):
            second = setup.run(repo)
        self.assertIn("needs you: add this note to CLAUDE.md", "\n".join(second))
        self.assertIn("already there: the page", "\n".join(second))
        write_text(os.path.join(repo, "CLAUDE.md"), "# Claude\n\n" + note + "\n")
        with mock.patch.object(sync, "sync", side_effect=fake_sync):
            third = setup.run(repo)
        self.assertIn("already there: the note in CLAUDE.md", "\n".join(third))
        self.assertEqual(read_text(os.path.join(self.home, "dry.log")).count("systemctl 3"), 1)

    def test_note_says_merged_and_an_older_wording_still_counts_as_there(self):
        note = read_text(os.path.join(SKILL_ROOT, "forms", "note.md"))
        self.assertIn("- A step of a named part is merged (built is not enough), or a part breaks or is fixed:", note)
        self.assertNotIn("is finished", note)
        repo = self.repo()
        old = ("# Agents\n\n## Project board\nThe owner reads a live board. Save to it with `board`.\n"
               "- You need the owner to decide or do something: `board ask` (prints the form). One question each.\n"
               "- A step of a named part is finished, or a part breaks or is fixed: `board done <part> <step>`.\n\n## Other\n")
        write_text(os.path.join(repo, "AGENTS.md"), old)
        with mock.patch.object(sync, "sync", side_effect=fake_sync):
            lines = setup.run(repo)
        self.assertIn("already there: the note in AGENTS.md", "\n".join(lines))
        self.assertNotIn("needs you: add this note", "\n".join(lines))
        write_text(os.path.join(repo, "AGENTS.md"), "# Agents\n\n## Project board\nEvery round: board help, then do what it lists.\n")
        with mock.patch.object(sync, "sync", side_effect=fake_sync):
            lines = setup.run(repo)
        self.assertIn("already there: the note in AGENTS.md", "\n".join(lines))
        write_text(os.path.join(repo, "AGENTS.md"), "# Agents\n\n## Project board\nRead the page before you start.\n")
        with mock.patch.object(sync, "sync", side_effect=fake_sync):
            lines = setup.run(repo)
        self.assertIn("needs you: add this note to AGENTS.md", "\n".join(lines))
        write_text(os.path.join(repo, "AGENTS.md"), "# Agents\n")
        with mock.patch.object(sync, "sync", side_effect=fake_sync):
            lines = setup.run(repo)
        self.assertIn("needs you: add this note to AGENTS.md", "\n".join(lines))

    def test_setup_by_five_processes_at_once(self):
        repo = self.repo()
        procs = [subprocess.Popen([BOARD, "setup"], cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, env=os.environ.copy()) for _ in range(5)]
        outputs = []
        for proc in procs:
            out, err = proc.communicate(timeout=70)
            self.assertEqual(proc.returncode, 0, err)
            outputs.append(out)
        joined = "\n".join(outputs)
        self.assertEqual(joined.count("made the board branch"), 1)
        self.assertEqual(joined.count("already there: the board branch"), 4)
        self.assertEqual(joined.count("made the project registration"), 1)
        self.assertEqual(joined.count("made the board link"), 1)
        self.assertEqual(joined.count("made the timer"), 1)
        heads = self._git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()
        self.assertEqual(len([h for h in heads if h in ("board", "project-board")]), 1)
        folder = os.path.join(self.home, "projects")
        self.assertEqual(len([n for n in os.listdir(folder) if n.endswith(".json")]), 1)
        self.assertTrue(os.path.islink(os.path.join(self.bin, "board")))
        self.assertEqual(sorted(os.listdir(self.units)), sorted([timer.SERVICE, timer.TIMER]))
        log = read_text(os.path.join(self.home, "dry.log"))
        self.assertEqual(log.count("systemctl 3"), 1)

    def test_setup_in_second_worktree_says_already_there(self):
        repo = self.repo()
        tree = self.worktree(repo, "feature")
        with mock.patch.object(sync, "sync", side_effect=fake_sync):
            setup.run(repo)
            lines = setup.run(tree)
        joined = "\n".join(lines)
        for text in ("already there: the board branch", "already there: the project registration",
                     "already there: the board link", "already there: the timer", "already there: the page"):
            self.assertIn(text, joined)
        self.assertNotIn("made the board branch", joined)

    def test_older_skill_copy_does_not_move_link_missing_target_does(self):
        repo = self.repo()
        found = project.find(repo)
        os.makedirs(self.bin, exist_ok=True)
        link = os.path.join(self.bin, "board")
        os.symlink(os.path.join(SKILL_ROOT, "board"), link)
        older = os.path.join(self.root, "older-skill")
        write_text(os.path.join(older, "engine", "__init__.py"), 'VERSION = "0.0.1"\n')
        write_text(os.path.join(older, "board"), "#!/usr/bin/env python3\n")
        with mock.patch.object(setup, "__file__", os.path.join(older, "engine", "setup.py")):
            line = setup._link(found)
        self.assertEqual(line, "already there: the board link")
        self.assertEqual(os.path.realpath(link), os.path.realpath(os.path.join(SKILL_ROOT, "board")))
        os.unlink(link)
        os.symlink(os.path.join(self.root, "gone", "board"), link)
        line = setup._link(found)
        self.assertIn("made the board link", line)
        installed = os.path.realpath(os.path.join(self._installed(), "board"))
        self.assertEqual(os.path.realpath(link), installed)

    def test_timer_units_text_linger_remove_and_no_systemd(self):
        first = timer.install()
        self.assertTrue(first.startswith("made the timer"), first)
        service = read_text(os.path.join(self.units, timer.SERVICE))
        clock = read_text(os.path.join(self.units, timer.TIMER))
        self.assertIn("ExecStart=%s sync --all" % os.path.join(self.bin, "board"), service)
        self.assertIn("Nice=15", service)
        self.assertIn("OnBootSec=1min", clock)
        self.assertIn("OnUnitActiveSec=2min", clock)
        self.assertIn("AccuracySec=15s", clock)
        before = read_text(os.path.join(self.home, "dry.log"))
        self.assertEqual(timer.install(), "already there: the timer")
        after = read_text(os.path.join(self.home, "dry.log"))
        self.assertEqual(after.count("systemctl 3"), before.count("systemctl 3"))
        with mock.patch.object(timer.os, "geteuid", return_value=1000):
            line = timer.install()
        self.assertTrue(line.startswith("already there: the timer"), line)
        self.assertIn("needs you", line)
        self.assertIn("loginctl enable-linger", line)
        with mock.patch.object(timer, "_has_systemd", return_value=False):
            self.assertEqual(timer.install(), "none")
            self.assertEqual(timer.remove(), "none")
            self.assertFalse(timer.state()["active"])
        self.assertEqual(timer.remove(), "removed")
        self.assertFalse(os.path.exists(os.path.join(self.units, timer.SERVICE)))
        self.assertFalse(os.path.exists(os.path.join(self.units, timer.TIMER)))

    def test_tailscale_share_refuses_used_port_and_off_ends_only_started(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen(1)
        try:
            with self.assertRaises(RuntimeError):
                share.tailscale(port=port)
        finally:
            listener.close()
        os.makedirs(os.path.join(self.home, "dry"), exist_ok=True)
        project.write_json(os.path.join(self.home, "dry", "tailscale.json"),
                           {"stdout": "Available within your tailnet:\nhttps://box.example/\n"})
        lines = share.tailscale(port=port)
        self.assertIn("https://box.example/", "\n".join(lines))
        log = read_text(os.path.join(self.home, "dry.log"))
        self.assertEqual(len([l for l in log.splitlines() if l == "tailscale 4"]), 1)
        self.assertEqual(share.tailscale(port=port), lines)
        self.assertEqual(len([l for l in read_text(os.path.join(self.home, "dry.log")).splitlines()
                              if l == "tailscale 4"]), 1)
        stopped = share.tailscale(port=port, off=True)
        self.assertIn("stopped", "\n".join(stopped))
        log = read_text(os.path.join(self.home, "dry.log"))
        self.assertFalse(os.path.exists(os.path.join(self.home, "share.json")))
        count = log.count("tailscale 3")
        share.tailscale(port=port, off=True)
        self.assertEqual(read_text(os.path.join(self.home, "dry.log")).count("tailscale 3"), count)

    def test_fetchlib_mermaid_checks_sha256(self):
        repo = self.repo()
        found = project.find(repo)
        data = b"fake mermaid bytes"
        good = hashlib.sha256(data).hexdigest()
        with mock.patch.object(fetchlib, "SHA256", good), mock.patch.object(fetchlib, "_download", return_value=data):
            self.assertTrue(fetchlib.mermaid(found))
        self.assertEqual(read_text(os.path.join(found.state_dir, "mermaid.min.js")), data.decode())
        self.assertEqual(read_text(os.path.join(found.site_dir, "lib", "mermaid.min.js")), data.decode())
        other = project.find(self.repo())
        with mock.patch.object(fetchlib, "SHA256", "0" * 64), mock.patch.object(fetchlib, "_download", return_value=b"bad"):
            self.assertFalse(fetchlib.mermaid(other))
        self.assertFalse(os.path.exists(os.path.join(other.site_dir, "lib", "mermaid.min.js")))

    def test_sandbox_setup_leaves_inbox_request(self):
        repo = self.repo()
        found = project.find(repo)
        with mock.patch.object(store_mod.Store, "writable", return_value=False):
            lines = setup.run(repo)
        for line in lines:
            self.assertTrue(line.startswith(("made", "already there", "needs you")), line)
        folder = os.path.join(self.inbox, found.id)
        names = [n for n in os.listdir(folder) if n.endswith(".json")]
        self.assertEqual(len(names), 1)
        entry = project.read_json(os.path.join(folder, names[0]), {})
        self.assertEqual(entry["op"], "setup")
        self.assertEqual(entry["args"]["repo"], found.repo)
        heads = self._git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()
        self.assertNotIn("board", heads)
