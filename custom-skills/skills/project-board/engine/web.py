"""The page server of `board share` and its two units: only the loopback address reaches the pages."""
import os
import signal
import urllib.parse
from functools import partial
from http.server import HTTPStatus, SimpleHTTPRequestHandler, ThreadingHTTPServer

from . import VERSION, project, timer

_SECURITY = (("X-Robots-Tag", "noindex, nofollow"), ("Referrer-Policy", "no-referrer"),
             ("X-Content-Type-Options", "nosniff"), ("Cache-Control", "no-cache"))


class _Handler(SimpleHTTPRequestHandler):
    timeout = 30  # a slow client cannot hold a thread for ever

    def log_message(self, _format, *_args):
        pass  # no request log

    def end_headers(self):
        for name, value in _SECURITY:
            self.send_header(name, value)
        super().end_headers()

    def list_directory(self, path):
        self.send_error(HTTPStatus.NOT_FOUND, "File not found")
        return None

    def do_POST(self):
        self.send_error(HTTPStatus.METHOD_NOT_ALLOWED, "Only GET and HEAD are served")

    def _refused(self):
        """A hidden name, a climb out of the site folder, or a link that leads out of it."""
        try:
            raw = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path, errors="surrogatepass")
            parts = [part for part in raw.split("/") if part]
            if any(part == ".." or part.startswith(".") for part in parts):
                return True
            root = os.path.realpath(self.directory)
            real = os.path.realpath(self.translate_path(self.path))
            if real != root and not real.startswith(root + os.sep):
                return True
            rel = os.path.relpath(real, root)
            return any(part.startswith(".") for part in rel.split(os.sep) if part != os.curdir)
        except (UnicodeError, ValueError):
            return True

    def send_head(self):
        if self._refused():
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return None
        try:
            return super().send_head()
        except (UnicodeError, ValueError):
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return None


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _wanted(kind):
    return "multi-user.target" if kind == "system" else "default.target"


def _environment(bin_dir):
    home = timer._env_value("HOME", os.path.expanduser("~"))
    return "Environment=%s %s" % (timer._quote("HOME=" + home), timer._quote("PATH=" + timer._fixed_path(bin_dir)))


def web_unit(bin_dir, port, kind):
    """The page server's unit: loopback only; the tunnel with its sign-in is the only way in."""
    return (
        "# project-board %s\n"
        "[Unit]\n"
        "Description=Project board page on the loopback address\n"
        "After=network-online.target\n"
        "\n"
        "[Service]\n"
        "ExecStart=%s _serve %d\n"
        "Restart=always\n"
        "RestartSec=5\n"
        "MemoryMax=200M\n"
        "TasksMax=64\n"
        "NoNewPrivileges=true\n"
        "PrivateTmp=true\n"
        "ProtectSystem=strict\n"
        "ProtectHome=read-only\n"
        "%s\n"
        "\n"
        "[Install]\n"
        "WantedBy=%s\n" % (VERSION, timer._quote(os.path.join(bin_dir, "board")), port,
                           _environment(bin_dir), _wanted(kind))
    )


def tunnel_unit(program, token, kind):
    """The tunnel's unit: it owns the only public door and reads the token from its file."""
    return (
        "# project-board %s\n"
        "[Unit]\n"
        "Description=Project board tunnel behind the Cloudflare sign-in\n"
        "After=network-online.target project-board-web.service\n"
        "Wants=network-online.target\n"
        "\n"
        "[Service]\n"
        "ExecStart=%s tunnel --no-autoupdate run --token-file %s\n"
        "Restart=always\n"
        "RestartSec=5\n"
        "MemoryMax=200M\n"
        "NoNewPrivileges=true\n"
        "PrivateTmp=true\n"
        "\n"
        "[Install]\n"
        "WantedBy=%s\n" % (VERSION, timer._quote(program), timer._quote(token), _wanted(kind))
    )


def _install_signals():
    """SIGTERM and SIGINT end the server; a thread (the tests) cannot install handlers."""
    def _end(_signum, _frame):
        raise SystemExit(0)
    try:
        signal.signal(signal.SIGTERM, _end)
        signal.signal(signal.SIGINT, _end)
    except ValueError:
        pass


def serve(port):
    """Serve the site folder on 127.0.0.1 only, until SIGTERM; `board _serve <port>` runs this."""
    if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
        raise ValueError("the port must be 1-65535")
    root = os.path.join(project.paths()["home"], "site")
    os.makedirs(root, exist_ok=True)
    server = _Server(("127.0.0.1", port), partial(_Handler, directory=root))
    _install_signals()
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        server.server_close()
