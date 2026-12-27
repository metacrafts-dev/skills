"""Which tool started the board: looked up in the parent processes (guides/design.md, section 5)."""
import os
import re

NAMES = ("claude", "codex", "opencode", "agy", "minimax-code", "cmd", "zcode", "cursor")
_PATTERNS = [(n, re.compile(r"(?<![a-z0-9_.])" + re.escape(n) + r"(?![a-z0-9_])")) for n in NAMES]


def _read(path, mode="r"):
    try:
        with open(path, mode) as handle:
            return handle.read()
    except OSError:
        return None


def in_parents():
    """The name of the tool among the parent processes; None when there is none."""
    pid, seen = os.getppid(), set()
    while pid and pid > 1 and pid not in seen:
        seen.add(pid)
        comm = _read("/proc/%d/comm" % pid)
        cmdline = _read("/proc/%d/cmdline" % pid, "rb")
        status = _read("/proc/%d/status" % pid)
        if comm is None or cmdline is None or status is None:
            break
        comm = comm.strip().lower()
        cmdline = cmdline.replace(b"\0", b" ").decode("utf-8", "replace").lower()
        text = comm + " " + cmdline
        for name, pattern in _PATTERNS:
            if comm == name or pattern.search(text):
                return name
        match = re.search(r"^PPid:\s+(\d+)", status, re.MULTILINE)
        pid = int(match.group(1)) if match else 0
    return None
