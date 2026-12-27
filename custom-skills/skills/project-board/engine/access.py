"""Machine-local allowances: files outside the repository and permission to push."""
import fnmatch, os, stat


def _p():
    from . import project
    return project


def remote_url(project):
    """The address of the remote the board uses, as it is written down; None when there is none."""
    names = _p().git(project, "remote", check=False).split()
    if not names:
        return None
    remote = "origin" if "origin" in names else sorted(names)[0]
    lines = _p().git(project, "config", "--get", "remote.%s.url" % remote, check=False).strip().splitlines()
    return lines[0].strip() if lines else None


def roots(project):
    """At most five root commit ids of the repository, as saved with the registration."""
    out = _p().git(project, "rev-list", "--max-parents=0", "--all", check=False, timeout=10)
    return [line.strip() for line in out.split() if line.strip()][:5]


def identity(project):
    """(ok, common, roots) checked from the saved repository path itself, without writing anything."""
    repo = project.repo
    if not repo or not os.path.isdir(repo):
        return False, None, []
    try:
        result = _p()._run_git(repo, ["rev-parse", "--git-common-dir"], timeout=10)
    except OSError:
        return False, None, []
    if result.returncode != 0 or not (result.stdout or "").strip():
        return False, None, []
    raw = result.stdout.strip().splitlines()[0].strip()
    common = os.path.realpath(raw if os.path.isabs(raw) else os.path.join(repo, raw))
    if not project.common or common != os.path.realpath(project.common):
        return False, common, []
    return True, common, roots(project)


def _allow_file():
    return os.path.join(_p().paths()["config"], "allow.json")


def _allow_entry(project_id):
    data = _p().read_json(_allow_file(), None)
    if not isinstance(data, dict):
        return {}
    entry = data.get(project_id)
    return entry if isinstance(entry, dict) else {}


def _patterns(project):
    files = _allow_entry(project.id).get("files")
    return [p for p in files if isinstance(p, str) and os.path.isabs(p)] if isinstance(files, list) else []


def _real_pattern(pattern):
    """A folder pattern with its static (wildcard-free) part resolved through symlinks."""
    text = os.path.normpath(pattern)
    parts = text.split(os.sep)
    cut = len(parts)
    for index, part in enumerate(parts):
        if any(ch in part for ch in "*?["):
            cut = index
            break
    head = os.sep.join(parts[:cut]) or os.sep
    tail = parts[cut:]
    base = os.path.realpath(head)
    return os.path.join(base, *tail) if tail else base


def _inside_repo(project, real):
    for base in (project.repo, project.common):
        if not base:
            continue
        root = os.path.realpath(base)
        if real == root or real.startswith(root + os.sep):
            return True
    return False


def _regular(path):
    try:
        info = os.stat(path)
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode)


def allowed(project, path):
    """May an adapter read this file? Files outside the repository need an allowance from allow.json."""
    if not isinstance(path, str) or not path or "\0" in path:
        return False
    try:
        real = os.path.realpath(path)
    except OSError:
        return False
    if _inside_repo(project, real):
        return _regular(real)
    if not _regular(real):
        return False
    for pattern in _patterns(project):
        if fnmatch.fnmatchcase(real, os.path.normpath(pattern)):
            return True
        if fnmatch.fnmatchcase(real, _real_pattern(pattern)):
            return True
        if not any(ch in pattern for ch in "*?["):
            base = os.path.realpath(os.path.normpath(pattern))
            if real == base or real.startswith(base + os.sep):
                return True
    return False


def allows_pattern(project, pattern):
    """Is a folder pattern (a glob) covered by an allowance of this project?"""
    if not isinstance(pattern, str) or not os.path.isabs(pattern):
        return False
    text = os.path.normpath(pattern)
    text_real = _real_pattern(pattern)
    for allowed_pattern in _patterns(project):
        allowed_norm = os.path.normpath(allowed_pattern)
        allowed_real = _real_pattern(allowed_pattern)
        if fnmatch.fnmatchcase(text, allowed_norm) or fnmatch.fnmatchcase(allowed_pattern, text):
            return True
        if fnmatch.fnmatchcase(text_real, allowed_real) or fnmatch.fnmatchcase(allowed_real, text_real):
            return True
        if not any(ch in allowed_pattern for ch in "*?["):
            base = os.path.realpath(allowed_norm.rstrip(os.sep))
            if text == base or text.startswith(base + os.sep) or text_real == base or text_real.startswith(base + os.sep):
                return True
    return False


def allow(project, pattern=None):
    """Save an allowance for this project: a folder pattern for files outside the repository, or push (pattern None)."""
    pid = project.id if hasattr(project, "id") else str(project)
    path = _allow_file()
    data = _p().read_json(path, None)
    data = dict(data) if isinstance(data, dict) else {}
    entry = data.get(pid)
    entry = dict(entry) if isinstance(entry, dict) else {}
    if pattern is None:
        entry["push"] = True
        data[pid] = entry
        _p().write_json(path, data)
        return ["Allowed: pushing for project %s." % pid]
    if not isinstance(pattern, str) or not pattern.strip() or not os.path.isabs(pattern):
        raise ValueError("An allowance is an absolute folder pattern, for example /home/me/notes/*")
    if ".." in pattern.split("/"):
        raise ValueError("An allowance cannot contain ..")
    normalized = os.path.normpath(pattern)
    files = entry.get("files") if isinstance(entry.get("files"), list) else []
    if normalized not in files:
        files.append(normalized)
    entry["files"] = files
    data[pid] = entry
    _p().write_json(path, data)
    return ["Allowed: %s for project %s." % (normalized, pid)]


def may_push(project):
    """(True, "") only when the project is known private, or an allowance names it under push."""
    record_path = os.path.join(project.home or _p().paths()["home"], "projects", project.id + ".json")
    record = _p().read_json(record_path, None)
    public = record.get("public") if isinstance(record, dict) else None
    if public is True:
        return False, "the project is public"
    if public is False:
        return True, ""
    if _allow_entry(project.id).get("push") is True:
        return True, ""
    return False, "it is unknown whether this project is public"


