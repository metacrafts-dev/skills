"""Limits, checks and safe folder handles for files configured in the record."""
import errno
import os
import re
import stat
from . import project as _project, safe

MAX_PATTERN = 300
LINE_CUT = 2000
TAIL = 256 * 1024
PATTERN_SECONDS = 2.0
TOO_SLOW = "the pattern is too slow"
_DIR = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
_FILE = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
_BOUND = {}


class Denied(RuntimeError):
    """A path the record does not allow this computer to read."""


class SiteError(RuntimeError):
    """A site folder is a symbolic link or otherwise not a safe folder."""

def denied_message(pattern):
    return "not allowed on this computer: %s. Run: board allow '%s'" % (pattern, pattern)

def _group_prefix_end(pattern, start):
    """The index after a group prefix such as (?:, (?=, (?<= or (?P<name>."""
    j = start + 1
    if j >= len(pattern) or pattern[j] != "?": return j
    j += 1
    if j < len(pattern) and pattern[j] in ":=!": return j + 1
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
    if not isinstance(pattern, str) or len(pattern) > MAX_PATTERN: return False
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
            stack.append({"quant": False, "atom": False}); i = _group_prefix_end(pattern, i); continue
        if char == ")":
            if not stack: return False
            group = stack.pop()
            if group["quant"] and i + 1 < len(pattern) and pattern[i + 1] in "*+?{": return False
            if stack:
                stack[-1]["atom"] = True
                if group["quant"]: stack[-1]["quant"] = True
            i += 1; continue
        if char in "*+?{":
            if stack and stack[-1]["atom"]: stack[-1]["quant"] = True
            if char == "{":
                close = pattern.find("}", i + 1)
                i = close + 1 if close >= 0 else i + 1
            else: i += 1
            continue
        if stack: stack[-1]["atom"] = True
        i += 1
    return True

def compile_pattern(pattern):
    if not pattern_ok(pattern): return None
    try: return re.compile(pattern)
    except re.error: return None

def inside(path, root):
    if not root: return False
    try:
        real_root, real_path = os.path.realpath(root), os.path.realpath(path)
    except OSError: return False
    return real_path == real_root or real_path.startswith(real_root + os.sep)

def _parts(text):
    return [part for part in str(text).replace("\\", "/").split("/") if part not in ("", ".")]

def _denied(project, texts, deny):
    root = getattr(project, "repo", "") or ""
    for text in texts:
        if safe.denied(text, deny) or any(safe.denied(part, deny) for part in _parts(text)): return True
        if root:
            try: rel = os.path.relpath(text, root)
            except ValueError: rel = None
            if isinstance(rel, str) and rel != ".." and not rel.startswith(".." + os.sep):
                if safe.denied(rel.replace(os.sep, "/"), deny): return True
    return False

def _allowed(project, path):
    if inside(path, getattr(project, "repo", "") or ""): return True
    check = getattr(_project, "allowed", None)
    try: return bool(check(project, path)) if callable(check) else False
    except OSError: return False

def _walk_open(path):
    parts = _parts(os.path.abspath(path))
    if not parts: raise OSError(errno.EISDIR, "not a file")
    fd = os.open(os.sep, _DIR)
    try:
        for part in parts[:-1]:
            nxt = os.open(part, _DIR, dir_fd=fd); os.close(fd); fd = nxt
        last = os.open(parts[-1], _FILE, dir_fd=fd); os.close(fd)
        return last
    except BaseException:
        try: os.close(fd)
        except OSError: pass
        raise

def open_read(project, path, deny=None):
    """The last 256 KB of one regular file opened without following a link; Denied when not allowed."""
    if not isinstance(path, str) or not path or "\0" in path: raise Denied(denied_message(str(path)))
    raw = os.path.abspath(path)
    try: resolved = os.path.realpath(raw)
    except OSError: resolved = raw
    if _denied(project, [str(path), raw, resolved], deny) or not _allowed(project, resolved):
        raise Denied(denied_message(path))
    try: fd = _walk_open(raw)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR): raise Denied(denied_message(path))
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode): return None
        opened = raw
        try:
            target = os.readlink("/proc/self/fd/%d" % fd)
            if target and not target.endswith(" (deleted)"): opened = target
        except OSError: pass
        if _denied(project, [raw, opened], deny) or not _allowed(project, opened):
            raise Denied(denied_message(path))
        if info.st_size > TAIL: os.lseek(fd, info.st_size - TAIL, os.SEEK_SET)
        chunks, total = [], 0
        while total < TAIL:
            chunk = os.read(fd, min(65536, TAIL - total))
            if not chunk: break
            chunks.append(chunk); total += len(chunk)
        return b"".join(chunks)
    finally: os.close(fd)

def cut_lines(text):
    return "\n".join(line[:LINE_CUT] for line in str(text or "").split("\n"))

def child_dir(parent_fd, name, create=False, label=None):
    """Open one subfolder below an opened folder, never following a symbolic link."""
    label = label or name
    if not isinstance(name, str) or not name or "/" in name or name in (".", ".."):
        raise SiteError("%s is not a safe folder" % label)
    try: return os.open(name, _DIR, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno == errno.ENOENT and create:
            try: os.mkdir(name, 0o755, dir_fd=parent_fd)
            except FileExistsError: pass
            except OSError as mk: raise SiteError("%s could not be made: %s" % (label, mk.strerror))
            try: return os.open(name, _DIR, dir_fd=parent_fd)
            except OSError: pass
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            try:
                if stat.S_ISLNK(os.stat(name, dir_fd=parent_fd, follow_symlinks=False).st_mode):
                    raise SiteError("%s is a symbolic link" % label)
            except OSError: pass
            raise SiteError("%s is not a safe folder" % label)
        raise

def open_site(site, create=True):
    if create and not os.path.exists(site): os.makedirs(site, mode=0o755, exist_ok=True)
    try: return os.open(site, _DIR)
    except OSError:
        try:
            if stat.S_ISLNK(os.stat(site, follow_symlinks=False).st_mode):
                raise SiteError("the site folder is a symbolic link")
        except OSError: pass
        raise SiteError("the site folder is not a safe folder")

def open_abs_dir(path, create=True):
    fd = os.open(os.sep, _DIR)
    try:
        for part in [p for p in os.path.abspath(path).split(os.sep) if p]:
            nxt = child_dir(fd, part, create, part); os.close(fd); fd = nxt
        return fd
    except BaseException:
        try: os.close(fd)
        except OSError: pass
        raise

def read_in(fd, name):
    try: handle = os.open(name, _FILE, dir_fd=fd)
    except OSError: return None
    try:
        if not stat.S_ISREG(os.fstat(handle).st_mode): return None
        chunks = []
        while True:
            piece = os.read(handle, 65536)
            if not piece: break
            chunks.append(piece)
        return b"".join(chunks)
    except OSError: return None
    finally: os.close(handle)

def regular_in(fd, name):
    try: handle = os.open(name, _FILE, dir_fd=fd)
    except OSError: return False
    try: return stat.S_ISREG(os.fstat(handle).st_mode)
    finally: os.close(handle)

def unlink_in(fd, name):
    try: os.unlink(name, dir_fd=fd); return True
    except OSError: return False

def write_in_folder(fd, name, content):
    """Write through a temp name and rename inside the same opened folder; True when it changed."""
    if not isinstance(name, str) or not name or "/" in name or name in (".", ".."):
        raise SiteError("%s is not a safe file name" % name)
    data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
    if read_in(fd, name) == data: return False
    tmp = ".tmp-%d-%s" % (os.getpid(), os.urandom(6).hex())
    handle = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644, dir_fd=fd)
    try:
        view = memoryview(data)
        while view:
            written = os.write(handle, view); view = view[written:]
        os.fchmod(handle, 0o644)
    except BaseException:
        os.close(handle); unlink_in(fd, tmp); raise
    os.close(handle)
    try: os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
    except BaseException:
        unlink_in(fd, tmp); raise
    return True

def bind_folder(path, fd):
    key = os.path.abspath(path); _BOUND[key] = fd; return key

def unbind_folder(key):
    _BOUND.pop(key, None)

def _write_path(path, data):
    key, name = os.path.abspath(os.path.dirname(path)), os.path.basename(path)
    fd = _BOUND.get(key)
    if fd is not None: return write_in_folder(fd, name, data)
    opened = open_abs_dir(key, True)
    try: return write_in_folder(opened, name, data)
    finally: os.close(opened)

def write_text(path, text):
    return _write_path(path, text)

def write_bytes(path, data):
    return _write_path(path, data)

def remove_dir(parent_fd, name):
    if not name or "/" in name or name in (".", ".."): return False
    try: fd = os.open(name, _DIR, dir_fd=parent_fd)
    except OSError: return False
    try:
        try: names = os.listdir(fd)
        except OSError: names = []
        for child in names:
            try: info = os.stat(child, dir_fd=fd, follow_symlinks=False)
            except OSError: continue
            if stat.S_ISDIR(info.st_mode): remove_dir(fd, child)
            else: unlink_in(fd, child)
    finally: os.close(fd)
    try: os.rmdir(name, dir_fd=parent_fd); return True
    except OSError: return False
