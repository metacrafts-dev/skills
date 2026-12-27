"""Limits and checks for files and regular expressions configured in the record."""
import os
import re
import stat

from . import project as _project

MAX_PATTERN = 300
LINE_CUT = 2000
TAIL = 256 * 1024


def denied_message(pattern):
    return "not allowed on this computer: %s. Run: board allow '%s'" % (pattern, pattern)


def _group_prefix_end(pattern, start):
    """The index after a group prefix such as (?:, (?=, (?<= or (?P<name>."""
    j = start + 1
    if j >= len(pattern) or pattern[j] != "?": return j
    j += 1
    if j < len(pattern) and pattern[j] in ":=!":
        return j + 1
    if j < len(pattern) and pattern[j] == "<":
        j += 1
        if j < len(pattern) and pattern[j] in "=!": return j + 1
        name = pattern.find(">", j)
        return name + 1 if name >= 0 else j
    if j < len(pattern) and pattern[j] == "P":
        name = pattern.find(">", j)
        return name + 1 if name >= 0 else j
    return j


def pattern_ok(pattern):
    """No pattern over 300 characters and no repetition of a repeated group such as (a+)+."""
    if not isinstance(pattern, str) or len(pattern) > MAX_PATTERN:
        return False
    stack, i = [], 0
    while i < len(pattern):
        char = pattern[i]
        if char == "\\":
            i += 2
            if stack: stack[-1]["atom"] = True
            continue
        if char == "[":
            j = i + 1
            if j < len(pattern) and pattern[j] in "^!": j += 1
            if j < len(pattern) and pattern[j] == "]": j += 1
            while j < len(pattern) and pattern[j] != "]":
                if pattern[j] == "\\": j += 1
                j += 1
            i = j + 1
            if stack: stack[-1]["atom"] = True
            continue
        if char == "(":
            stack.append({"quant": False, "atom": False})
            i = _group_prefix_end(pattern, i)
            continue
        if char == ")":
            if not stack:
                return False
            group = stack.pop()
            if group["quant"] and i + 1 < len(pattern) and pattern[i + 1] in "*+?{":
                return False
            if stack:
                stack[-1]["atom"] = True
                if group["quant"]: stack[-1]["quant"] = True
            i += 1
            continue
        if char in "*+?{":
            if stack and stack[-1]["atom"]:
                stack[-1]["quant"] = True
            if char == "{":
                close = pattern.find("}", i + 1)
                if close >= 0: i = close + 1
                else: i += 1
            else:
                i += 1
            continue
        if stack: stack[-1]["atom"] = True
        i += 1
    return True


def compile_pattern(pattern):
    if not pattern_ok(pattern):
        return None
    try:
        return re.compile(pattern)
    except re.error:
        return None


def inside(path, root):
    if not root:
        return False
    try:
        real_root = os.path.realpath(root)
        real_path = os.path.realpath(path)
    except OSError:
        return False
    return real_path == real_root or real_path.startswith(real_root + os.sep)


def allowed_path(project, path, pattern):
    """The real path when reading is allowed, else raise the board message."""
    real = os.path.realpath(path)
    root = getattr(project, "repo", "") or ""
    ok = inside(real, root)
    if not ok:
        check = getattr(_project, "allowed", None)
        ok = bool(check(project, real)) if callable(check) else False
    if not ok:
        raise RuntimeError(denied_message(pattern))
    return real


def tail_bytes(path):
    """The last 256 KB of a regular file, or None for anything else."""
    try:
        info = os.stat(path)
        if not stat.S_ISREG(info.st_mode):
            return None
        size = info.st_size
        with open(path, "rb") as handle:
            if size > TAIL:
                handle.seek(size - TAIL)
            return handle.read(TAIL)
    except OSError:
        return None


def cut_lines(text):
    return "\n".join(line[:LINE_CUT] for line in str(text or "").split("\n"))
