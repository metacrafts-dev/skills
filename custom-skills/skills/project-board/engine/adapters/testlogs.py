"""Test log facts: newest log files matched by a glob, parsed with regular expressions."""
import datetime
import glob as globmod
import os
import re
import time

from .. import filecap, mdtext

NAME = "testlogs"
EVERY = 120
TAIL = 256 * 1024
LIMIT = 50


def _config(settings):
    if not isinstance(settings, dict):
        return {}
    if "glob" in settings:
        return settings
    for holder in (settings, settings.get("board")):
        if not isinstance(holder, dict):
            continue
        adapters = holder.get("adapters")
        if isinstance(adapters, dict) and isinstance(adapters.get(NAME), dict):
            return adapters[NAME]
        if isinstance(holder.get(NAME), dict):
            return holder[NAME]
        if "glob" in holder:
            return holder
    return settings


def _pattern(cfg, key):
    value = cfg.get(key)
    if isinstance(value, str) and value:
        return filecap.compile_pattern(value)
    return None


def detect(project, settings):
    cfg = _config(settings)
    pattern = cfg.get("glob")
    return isinstance(pattern, str) and bool(pattern.strip()) and len(pattern) <= filecap.MAX_PATTERN


def _iso(seconds):
    return datetime.datetime.fromtimestamp(float(seconds)).astimezone().replace(microsecond=0).isoformat()


def _scan(text, pass_re, fail_re, commit_re):
    """One walk over the lines with the clock in hand: the patterns have 2 s per file."""
    started = time.monotonic()
    ok, commit = None, None
    for line in text.split("\n"):
        if time.monotonic() - started > filecap.PATTERN_SECONDS:
            raise RuntimeError(filecap.TOO_SLOW)
        if fail_re is not None and fail_re.search(line):
            ok = False
        elif ok is None and pass_re is not None and pass_re.search(line):
            ok = True
        if commit_re is not None:
            found = commit_re.search(line)
            if found:
                value = found.group(1) if found.lastindex else found.group(0)
                commit = value.strip() if isinstance(value, str) else value
    return ok, commit


def _name(regex, path, repo):
    if not regex:
        return os.path.basename(path)
    candidates = []
    try:
        rel = os.path.relpath(path, repo)
        if not rel.startswith(".." + os.sep) and rel != "..":
            candidates.append(rel.replace(os.sep, "/"))
    except ValueError:
        pass
    candidates.extend([path, os.path.basename(path)])
    for candidate in candidates:
        found = regex.search(candidate)
        if found:
            value = found.group(1) if found.lastindex else found.group(0)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return os.path.basename(path)


def collect(project, settings, before):
    cfg = _config(settings)
    pattern = cfg.get("glob")
    if not isinstance(pattern, str) or not pattern.strip() or len(pattern) > filecap.MAX_PATTERN:
        return {"runs": []}
    deny = mdtext.settings_deny(settings)
    full = pattern if os.path.isabs(pattern) else os.path.join(project.repo, pattern)
    files = []
    for path in globmod.glob(full, recursive=True):
        try:
            raw = filecap.open_read(project, path, deny)
        except filecap.Denied:
            raise RuntimeError(filecap.denied_message(pattern))
        if raw is None:
            continue
        try:
            info = os.stat(path)
        except OSError:
            continue
        files.append((info.st_mtime, os.path.abspath(path), raw))
    files.sort(key=lambda item: (item[0], item[1]), reverse=True)
    pass_re, fail_re = _pattern(cfg, "pass"), _pattern(cfg, "fail")
    commit_re, name_re = _pattern(cfg, "commit"), _pattern(cfg, "name")
    runs = []
    for mtime, path, raw in files[:LIMIT]:
        text = raw.decode("utf-8", "replace")
        if text is None:
            continue
        text = filecap.cut_lines(text)
        ok, commit = _scan(text, pass_re, fail_re, commit_re)
        runs.append({"name": _name(name_re, path, project.repo or ""), "at": _iso(mtime), "ok": ok,
                     "commit": commit, "path": path, "_mtime": mtime})
    runs.sort(key=lambda row: (row["_mtime"], row["path"]), reverse=True)
    out = [{key: value for key, value in row.items() if key != "_mtime"} for row in runs[:LIMIT]]
    return {"runs": out}
