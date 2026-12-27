"""One operating-system timer runs `board sync --all` every two minutes."""
import os
import shutil
import subprocess
import tempfile

from . import project

SERVICE = "project-board.service"
TIMER = "project-board.timer"


def _has_systemd():
    if os.environ.get("PROJECT_BOARD_DRY") == "1":
        return True
    return bool(shutil.which("systemctl")) and os.path.isdir("/run/systemd/system")


def _kind(units):
    """system units for root, user units for everybody else; PROJECT_BOARD_UNITS may say user."""
    if os.geteuid() != 0:
        return "user"
    parts = os.path.normpath(units).split(os.sep)
    if len(parts) >= 2 and parts[-2:] == ["systemd", "user"]:
        return "user"
    return "system"


def _read(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return None


def _write(path, text):
    """True when the file changed."""
    if _read(path) == text:
        return False
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return True


def _env_value(name, default):
    return str(os.environ.get(name) or default)


def _service(bin_dir):
    home = _env_value("HOME", os.path.expanduser("~"))
    path = _env_value("PATH", "/usr/local/bin:/usr/bin:/bin")
    board = os.path.join(bin_dir, "board")
    return (
        "[Unit]\n"
        "Description=Project board refresh\n"
        "After=network-online.target\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        "Nice=15\n"
        "IOSchedulingClass=idle\n"
        "TimeoutStartSec=10min\n"
        "Environment=HOME=%s PATH=%s\n"
        "ExecStart=%s sync --all\n" % (home, path, board)
    )


def _timer():
    return (
        "[Unit]\n"
        "Description=Project board refresh every 2 minutes\n"
        "\n"
        "[Timer]\n"
        "OnBootSec=1min\n"
        "OnUnitActiveSec=2min\n"
        "AccuracySec=15s\n"
        "Unit=%s\n"
        "\n"
        "[Install]\n"
        "WantedBy=timers.target\n" % TIMER
    )


def _systemctl(kind, args, timeout=20):
    command = (["--user"] if kind == "user" else []) + list(args)
    return project.run("systemctl", command, timeout=timeout)


def _linger_on(user):
    if os.path.exists("/var/lib/systemd/linger/" + user):
        return True
    if os.environ.get("PROJECT_BOARD_DRY") == "1":
        answer = os.path.join(project.paths()["home"], "dry", "loginctl.json")
        text = _read(answer)
        return bool(text and "yes" in text.lower())
    try:
        out = subprocess.run(["loginctl", "show-user", user, "--property=Linger"],
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "Linger=yes" in (out.stdout or "")


def _user_name():
    try:
        import pwd
        return pwd.getpwuid(os.geteuid()).pw_name
    except Exception:
        return os.environ.get("USER") or str(os.geteuid())


def _linger_note(kind):
    if kind != "user":
        return ""
    user = _user_name()
    if _linger_on(user):
        return ""
    return " (needs you: run loginctl enable-linger %s, then systemctl --user start %s)" % (user, TIMER)


def install():
    """Make or update both unit files; "none" when this machine has no systemd."""
    if not _has_systemd():
        return "none"
    paths = project.paths()
    units = paths["units"]
    kind = _kind(units)
    service_path = os.path.join(units, SERVICE)
    timer_path = os.path.join(units, TIMER)
    changed = False
    changed = _write(service_path, _service(paths["bin"])) or changed
    changed = _write(timer_path, _timer()) or changed
    note = _linger_note(kind)
    if not changed:
        return "already there: the timer" + note
    try:
        _systemctl(kind, ["daemon-reload"])
        _systemctl(kind, ["enable", "--now", TIMER])
    except Exception as exc:
        return "needs you: the timer files are made but systemctl failed: %s" % exc
    return "made the timer" + note


def state():
    """{"kind", "active", "last"}; safe when systemd is missing."""
    paths = project.paths()
    units = paths["units"]
    kind = _kind(units)
    installed = os.path.exists(os.path.join(units, TIMER))
    result = {"kind": kind if installed else None, "active": False, "last": None}
    if not _has_systemd():
        return result
    try:
        result["active"] = _systemctl(kind, ["is-active", TIMER]).strip() == "active"
    except Exception:
        return result
    if result["active"]:
        try:
            shown = _systemctl(kind, ["show", TIMER, "--property=ActiveEnterTimestamp", "--value"]).strip()
        except Exception:
            shown = ""
        if shown and any(ch.isdigit() for ch in shown) and ":" in shown and not shown.startswith("active"):
            result["last"] = shown.splitlines()[0].strip()
    return result


def remove():
    """Turn the timer off and remove the unit files."""
    if not _has_systemd():
        return "none"
    paths = project.paths()
    units = paths["units"]
    kind = _kind(units)
    if os.path.exists(os.path.join(units, TIMER)):
        try:
            _systemctl(kind, ["disable", "--now", TIMER])
        except Exception:
            pass
    removed = False
    for name in (SERVICE, TIMER):
        path = os.path.join(units, name)
        try:
            os.unlink(path)
            removed = True
        except OSError:
            pass
    if removed:
        try:
            _systemctl(kind, ["daemon-reload"])
        except Exception:
            pass
    return "removed" if removed else "none"
