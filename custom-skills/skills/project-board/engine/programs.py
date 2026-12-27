"""The few external programs the board starts, with secrets hidden from errors."""
import os, subprocess

from . import dry, safe
from .gitrun import kwargs as _kwargs

_PROGRAMS = ("systemctl", "tailscale", "curl", "gh")


def _first_line(text):
    """The first line that is not empty; a line that looks like a secret is not shown."""
    for line in str(text or "").splitlines():
        if line.strip():
            return "[hidden: looks like a secret]" if safe.looks_secret(line) else line.strip()[:300]
    return ""


def run(program, args, input=None, timeout=20, check=True):
    """Start one of the few programs the board uses. A failing program raises RunError unless check is False."""
    from . import project
    if program not in _PROGRAMS: raise ValueError("program not allowed: %s" % program)
    arguments = [str(arg) for arg in args]
    if os.environ.get("PROJECT_BOARD_DRY") == "1":
        text, code, stderr = dry.answer(project._ensure_home(), program, arguments, input)
        if check and code: raise project.RunError(program, code, _first_line(stderr))
        return text
    try:
        result = subprocess.run([program] + arguments, **_kwargs(timeout, input))
    except (OSError, subprocess.TimeoutExpired) as exc:
        if check: raise project.RunError(program, None, _first_line(str(exc)))
        return ""
    if check and result.returncode != 0:
        raise project.RunError(program, result.returncode, _first_line(result.stderr))
    return result.stdout or ""
