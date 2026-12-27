"""One operating-system timer runs `board sync --all` every two minutes."""
import os
import re
import shutil
import subprocess
import tempfile

from . import VERSION, project, vtuple

SERVICE = "project-board.service"
TIMER = "project-board.timer"
BASE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
TOOLS = ("git", "gh", "tailscale")
SUFFIX = " sync --all"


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


def _quote(value):
    """A value for a unit file: as it is, or in double quotes when it is empty or has spaces, quotes or backslashes."""
    text = str(value)
    if text and not any(ch.isspace() for ch in text) and '"' not in text and "\\" not in text:
        return text
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _fixed_path(bin_dir):
    """The PATH of the unit: the bin folder, the usual system folders, and where git, gh and tailscale really are.

    It never depends on the PATH of the tool that ran setup, so no tool rewrites what another tool wrote.
    """
    base = BASE_PATH.split(":")
    extra = set()
    for tool in TOOLS:
        found = shutil.which(tool)
        if not found:
            continue
        folder = os.path.dirname(os.path.realpath(found))
        if folder not in base and folder != bin_dir:
            extra.add(folder)
    return ":".join([bin_dir] + base + sorted(extra))


def _service(bin_dir):
    home = _env_value("HOME", os.path.expanduser("~"))
    board = os.path.join(bin_dir, "board")
    return (
        "# project-board %s\n"
        "[Unit]\n"
        "Description=Project board refresh\n"
        "After=network-online.target\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        "KillMode=control-group\n"
        "Nice=15\n"
        "IOSchedulingClass=idle\n"
        "TimeoutStartSec=10min\n"
        "MemoryMax=1G\n"
        "TasksMax=64\n"
        "Environment=%s %s\n"
        "ExecStart=%s%s\n" % (VERSION, _quote("HOME=" + home), _quote("PATH=" + _fixed_path(bin_dir)), _quote(board), SUFFIX)
    )


def _exec_target(text):
    """The program an ExecStart line starts; None when there is no such line or it is not ours."""
    match = re.search(r"^ExecStart=(.*)$", text, re.M)
    value = match.group(1).strip() if match else ""
    if not value.endswith(SUFFIX):
        return None
    target = value[:-len(SUFFIX)].strip()
    if len(target) >= 2 and target[0] == target[-1] == '"':
        target = target[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return target


def _current(path, board):
    """Is the unit file there, made by this version or a newer one, and does it start the board we would start?"""
    text = _read(path)
    if text is None:
        return False
    found = re.search(r"^# project-board (\S+)", text, re.M)
    if not found or vtuple(found.group(1)) < vtuple(VERSION):
        return False
    return _exec_target(text) == board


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
        "WantedBy=timers.target\n" % SERVICE
    )


def _systemctl(kind, args, timeout=20, check=True):
    command = (["--user"] if kind == "user" else []) + list(args)
    return project.run("systemctl", command, timeout=timeout, check=check)


def _running_ok(kind):
    try:
        active = _systemctl(kind, ["is-active", TIMER], timeout=10, check=False).strip().lower()
        enabled = _systemctl(kind, ["is-enabled", TIMER], timeout=10, check=False).strip().lower()
    except Exception:
        return False
    if active == "" and enabled == "" and os.environ.get("PROJECT_BOARD_DRY") == "1":
        return True
    return active == "active" and enabled in ("enabled", "active")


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
    if not _current(service_path, os.path.join(paths["bin"], "board")):
        changed = _write(service_path, _service(paths["bin"])) or changed
    if _read(timer_path) != _timer():
        changed = _write(timer_path, _timer()) or changed
    note = _linger_note(kind)
    from . import setup_extra
    setup_extra.repair_link(paths)
    if not changed:
        if _running_ok(kind):
            return "already there: the timer" + note
        try:
            _systemctl(kind, ["daemon-reload"], check=False)
            _systemctl(kind, ["enable", "--now", TIMER])
        except Exception as exc:
            return "needs you: the timer is not running and systemctl failed: %s" % exc
        if not _running_ok(kind):
            return "needs you: the timer is enabled but not active" + note
        return "repaired the timer" + note
    try:
        _systemctl(kind, ["daemon-reload"])
        _systemctl(kind, ["enable", "--now", TIMER])
    except Exception as exc:
        return "needs you: the timer files are made but systemctl failed: %s" % exc
    if not _running_ok(kind):
        try:
            _systemctl(kind, ["enable", "--now", TIMER])
        except Exception as exc:
            return "needs you: the timer is made but not active: %s" % exc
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
