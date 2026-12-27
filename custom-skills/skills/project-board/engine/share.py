"""Share the site folder: one permanent address behind a Cloudflare sign-in, or plain inside the tailnet."""
import contextlib
import fcntl
import os
import re
import shutil
import socket
import stat
from urllib.parse import urlsplit

from . import project, timer, web

WEB_SERVICE = "project-board-web.service"
TUNNEL_SERVICE = "project-board-tunnel.service"
DEFAULT_PORT = 8089
_OURS = "# project-board "
_URL = re.compile(r"https?://[^\s\"']+")
HOW = "Not set up yet: guides/share.md says how. Inside your Tailscale network: board share --tailscale"
OPEN = "%s does not ask for a sign-in, or does not answer. Nothing is shared. Set up Cloudflare Access first (guides/share.md)."
NOT_STARTED = "%s did not start. Look at: journalctl%s -u %s"


def _state_path():
    return os.path.join(project.paths()["home"], "share.json")


def _tunnel_path():
    return os.path.join(project.paths()["home"], "tunnel.json")


def _site():
    return os.path.join(project.paths()["home"], "site")


def _busy(port):
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        return False
    try:
        sock.bind(("", port)); return False
    except OSError:
        return True
    finally:
        sock.close()


def _address(text, port):
    found = _URL.search(str(text or ""))
    if found:
        return found.group(0).rstrip(".,)")
    return "http://localhost:%d/" % port


def _kind():
    """The unit kind of the timer: the sharing lives in the same folder and the same kind."""
    return timer._kind(project.paths()["units"])


def _unit_path(name):
    return os.path.join(project.paths()["units"], name)


@contextlib.contextmanager
def _lock():
    """One share call at a time; the state home holds share.lock (the flock the engine uses for the setup)."""
    path = os.path.join(project.paths()["home"], "share.lock")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError: raise RuntimeError("another board share is running")
        yield
    finally:
        os.close(fd)


# The tunnel way: one address of the owner's own, behind Cloudflare Access.


def _config():
    """share.json next to ring.json: {url, tokenFile, port?}; None when it does not say enough."""
    data = project.read_json(os.path.join(project.paths()["config"], "share.json"), None)
    if not isinstance(data, dict):
        return None
    url, token = data.get("url"), data.get("tokenFile")
    if not (isinstance(url, str) and url.strip() and isinstance(token, str) and token.strip()):
        return None
    port = data.get("port")
    if port is None:
        port = DEFAULT_PORT
    elif isinstance(port, str) and port.strip().isdigit():
        port = int(port)
    if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
        raise RuntimeError("the port in share.json must be a number from 1 to 65535")
    return {"url": url.strip(), "tokenFile": os.path.expanduser(token.strip()), "port": port}


def _checked(cfg):
    """The local checks; returns the cloudflared program. The token itself is never read."""
    parts = urlsplit(cfg["url"])
    if parts.scheme != "https" or not parts.hostname:
        raise RuntimeError("the address must start with https:// and name a host")
    token = cfg["tokenFile"]
    if not os.path.isfile(token):
        raise RuntimeError("%s is missing. Put the tunnel token into that file (guides/share.md)." % token)
    if stat.S_IMODE(os.stat(token).st_mode) & 0o077:
        raise RuntimeError("%s can be read by others. Run: chmod 600 %s" % (token, token))
    program = shutil.which("cloudflared")
    if not program:
        raise RuntimeError("cloudflared was not found on this computer (guides/share.md).")
    return program


def _protected(url):
    """The page and a data file must both ask for the sign-in: it can cover only the front page."""
    base = url[:-1] if url.endswith("/") else url
    return _behind_sign_in(url) and _behind_sign_in(base + "/projects.js")


def _behind_sign_in(address):
    """Only a 302 to a host under cloudflareaccess.com proves the sign-in; no answer counts as no."""
    args = ["-sS", "-o", "/dev/null", "-w", "%{http_code} %{redirect_url}", "--max-time", "15", address]
    try: out = project.run("curl", args, timeout=20)
    except Exception: return False
    code, _sep, target = str(out or "").strip().partition(" ")
    if code != "302": return False
    host = urlsplit(target.strip()).hostname or ""
    return host.lower().endswith(".cloudflareaccess.com")


def _stop_tunnel(kind):
    """A tunnel that is already there stops before the refusal: no door stays open."""
    if not os.path.exists(_unit_path(TUNNEL_SERVICE)):
        return
    for args in (["stop", TUNNEL_SERVICE], ["disable", TUNNEL_SERVICE]):
        try:
            timer._systemctl(kind, args, check=False)
        except Exception:
            pass


def _says(kind, name):
    """What is-active answers, lower case; only a silent dry stub answers with nothing."""
    try: return timer._systemctl(kind, ["is-active", name], timeout=10, check=False).strip().lower()
    except Exception: return ""


def _comes_up(kind, name):
    """The unit says active; a silent dry stub counts as started, the way timer._running_ok reads it."""
    answer = _says(kind, name)
    return answer == "active" or (answer == "" and os.environ.get("PROJECT_BOARD_DRY") == "1")


def _went_down(kind, name):
    """The unit no longer says active; a silent dry stub counts as stopped."""
    answer = _says(kind, name)
    if answer == "":
        return os.environ.get("PROJECT_BOARD_DRY") == "1"
    return answer not in ("active", "activating")


def _give_up(kind):
    """The units did not come up: only the tunnel is disabled and the address is forgotten."""
    try: timer._systemctl(kind, ["disable", "--now", TUNNEL_SERVICE], check=False)
    except Exception: pass
    try: os.unlink(_tunnel_path())
    except OSError: pass


def share(off=False):
    """Put the site folder on its own address behind the Cloudflare sign-in; every call repairs it all."""
    if off:
        with _lock():
            return _off()
    with _lock():
        cfg = _config()
        if cfg is None:
            _not_set_up()
        kind = _kind()
        program = _checked(cfg)
        url, port = cfg["url"], cfg["port"]
        if not _protected(url):
            _stop_tunnel(kind)
            raise RuntimeError(OPEN % url)
        os.makedirs(_site(), exist_ok=True)  # the unit sees the home read-only; the folder must be there
        timer._write(_unit_path(WEB_SERVICE), web.web_unit(project.paths()["bin"], port, kind))
        timer._write(_unit_path(TUNNEL_SERVICE), web.tunnel_unit(program, cfg["tokenFile"], kind))
        timer._systemctl(kind, ["daemon-reload"])
        for name in (WEB_SERVICE, TUNNEL_SERVICE):
            timer._systemctl(kind, ["enable", name])
        for name in (WEB_SERVICE, TUNNEL_SERVICE):
            timer._systemctl(kind, ["restart", name])  # restart also starts, and takes in a new token
        for name in (WEB_SERVICE, TUNNEL_SERVICE):
            if not _comes_up(kind, name):
                _give_up(kind)
                raise RuntimeError(NOT_STARTED % (name, " --user" if kind == "user" else "", name))
        project.write_json(_tunnel_path(), {"url": url, "port": port})
        return ["Shared at %s (sign-in needed)" % url]


def _off():
    kind = _kind()
    here = _tunnel_path()
    data = project.read_json(here, None)
    ours, foreign = [], []
    for name in (TUNNEL_SERVICE, WEB_SERVICE):
        text = timer._read(_unit_path(name))
        if text is None:
            continue
        (ours if text.split("\n", 1)[0].startswith(_OURS) else foreign).append(name)
    if not ours and not foreign and data is None:
        return ["nothing to stop: sharing was not started here"]
    for name in ours:
        try: timer._systemctl(kind, ["disable", "--now", name], check=False)
        except Exception: pass
    still = [name for name in ours if not _went_down(kind, name)]
    if still:
        raise RuntimeError("%s is still running" % still[0])  # the files and the address stay
    removed = False
    for name in ours:
        try: os.unlink(_unit_path(name)); removed = True
        except OSError: pass
    if removed:
        try: timer._systemctl(kind, ["daemon-reload"], check=False)
        except Exception: pass
    try: os.unlink(here)
    except OSError: pass
    if not ours and data is None:
        lines = ["nothing to stop: sharing was not started here"]
    else:
        url = data.get("url") if isinstance(data, dict) and isinstance(data.get("url"), str) else None
        if not url:
            cfg = _config()
            url = cfg["url"] if cfg else "the tunnel"
        lines = ["stopped sharing at %s" % url]
    lines.extend("left alone: %s" % name for name in foreign)
    return lines


def teardown():
    """Everything the board started for sharing goes; used when the last project is removed."""
    with _lock():
        lines = list(_off())
    old = project.read_json(_state_path(), None)
    if isinstance(old, dict) and old.get("port"):
        lines.extend(tailscale(int(old["port"]), off=True))
    return lines


def _not_set_up():
    from . import cli
    raise cli.Stop(HOW, 1)


# The tailnet way: what `board share` did before `--tailscale` was added.


def _stop(port):
    try: project.run("tailscale", ["serve", "--http=%d" % port, "off"], timeout=30)
    except Exception: pass


def tailscale(port=8088, off=False):
    """Start tailscale serve on port; return the lines to print."""
    path = _state_path()
    old = project.read_json(path, None)
    old = old if isinstance(old, dict) else {}
    if off:
        if not old.get("port"):
            return ["nothing to stop: sharing was not started here"]
        started = int(old["port"])
        _stop(started)
        try:
            os.unlink(path)
        except OSError:
            pass
        return ["stopped sharing on port %d" % started]
    if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
        raise ValueError("the port must be 1-65535")
    if old.get("port") == port:
        return ["Shared at %s" % (old.get("url") or _address("", port))]
    if _busy(port):
        raise RuntimeError("port %d is already in use" % port)
    if old.get("port") and old.get("port") != port:
        _stop(int(old["port"]))
    try:
        out = project.run("tailscale", ["serve", "--bg", "--http=%d" % port, _site()], timeout=30)
    except Exception as exc:
        raise RuntimeError("tailscale failed: %s" % exc)
    url = _address(out, port)
    project.write_json(path, {"url": url, "port": port})
    return ["Shared at %s" % url]
