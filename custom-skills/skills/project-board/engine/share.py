"""Share the site folder through tailscale serve; off ends only what was started."""
import os
import re
import socket

from . import project

_URL = re.compile(r"https?://[^\s\"']+")


def _state_path():
    return os.path.join(project.paths()["home"], "share.json")


def _site():
    return os.path.join(project.paths()["home"], "site")


def _busy(port):
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        return False
    try:
        sock.bind(("", port))
        return False
    except OSError:
        return True
    finally:
        sock.close()


def _address(text, port):
    found = _URL.search(str(text or ""))
    if found:
        return found.group(0).rstrip(".,)")
    return "http://localhost:%d/" % port


def _stop(port):
    try:
        project.run("tailscale", ["serve", "--http=%d" % port, "off"], timeout=30)
    except Exception:
        pass


def share(port=8088, off=False):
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
    if not isinstance(port, int) or not (1 <= port <= 65535):
        raise ValueError("the port must be 1-65535")
    if old.get("port") == port and old.get("path") == _site():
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
    project.write_json(path, {"port": port, "path": _site(), "url": url, "at": project.now()})
    return ["Shared at %s" % url]
