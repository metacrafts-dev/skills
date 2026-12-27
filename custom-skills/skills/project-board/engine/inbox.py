"""The inbox: what a command leaves behind when it cannot write the record itself."""
import datetime
import json
import os
import random
import re
import stat
import time

from . import project

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")
BAD_DAYS = 30


class InboxError(RuntimeError):
    """The inbox folder is not one we may use."""


def _make(path):
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        return
    info = os.lstat(path)
    if stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) != 0o700:
        os.chmod(path, 0o700)


def _check(path, what):
    """A folder we may use: ours, no wider than 0700, and not a link."""
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise InboxError("the %s %s cannot be read: %s" % (what, path, exc))
    if stat.S_ISLNK(info.st_mode):
        raise InboxError("the %s %s is a link" % (what, path))
    if not stat.S_ISDIR(info.st_mode):
        raise InboxError("the %s %s is not a folder" % (what, path))
    if info.st_uid != os.geteuid():
        raise InboxError("the %s %s belongs to uid %d, not to uid %d" % (what, path, info.st_uid, os.geteuid()))
    mode = stat.S_IMODE(info.st_mode)
    if mode & 0o077:
        raise InboxError("the %s %s has mode %04o, wider than 0700" % (what, path, mode))
    return path


def _valid(project_id):
    """design.md names a project where the command passes an id, so both are taken."""
    if not isinstance(project_id, str):
        project_id = getattr(project_id, "id", None)
    if not isinstance(project_id, str) or not NAME.match(project_id):
        raise InboxError("not a project id: %r" % (project_id,))
    return project_id


def _folder(project_id, create=False):
    project_id = _valid(project_id)
    root = project.paths()["inbox"]
    if create:
        _make(root)
    _check(root, "inbox")
    path = os.path.join(root, project_id)
    if create:
        _make(path)
    return _check(path, "inbox folder")


def put(project_id, repo, op, args, by):
    """Leave one request; repo is the repository it belongs to, also for a project nobody registered."""
    folder = _folder(project_id, create=True)
    stamp = datetime.datetime.now().strftime("%Y%m%dT%H%M%S%f")
    name = "%s-%08x.json" % (stamp, random.getrandbits(32))
    data = {"op": op, "args": args, "by": by, "at": project.now(), "repo": repo}
    project.write_json(os.path.join(folder, name), data)
    return name


def _read(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
            return None
        chunks = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk: break
            chunks.append(chunk)
        raw = b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("op"), str) or not data["op"]:
        return None
    return data


def _bad(folder, path):
    bad = os.path.join(folder, "bad")
    _make(bad)
    _check(bad, "inbox folder for unreadable files")
    name = os.path.basename(path)
    target = os.path.join(bad, name)
    if os.path.lexists(target):
        target = os.path.join(bad, "%s-%08x" % (name, random.getrandbits(32)))
    try: os.rename(path, target)
    except OSError: pass


def _entry(project_id, name, data):
    """A request with its id (its file name) and the project it belongs to."""
    entry = dict(data) if isinstance(data, dict) else {"op": None, "args": data}
    entry["id"] = name
    entry["project"] = project_id
    return entry


def entries(project_id):
    """Every waiting request of one project, oldest first; nothing is removed.

    A file that cannot be read goes to bad/. A request stays until it was carried out (finish) or could not
    be (reject), so that a refresh that dies in the middle loses nothing.
    """
    project_id = _valid(project_id)
    if not os.path.lexists(os.path.join(project.paths()["inbox"], project_id)):
        return []
    folder = _folder(project_id)
    try: names = sorted(os.listdir(folder))
    except FileNotFoundError: return []
    found = []
    for name in names:
        if not name.endswith(".json") or name.startswith("."):
            continue
        path = os.path.join(folder, name)
        data = _read(path)
        if data is None:
            _bad(folder, path)
            continue
        found.append((name, data))
    return found


def forget(project_id, name):
    """A request that was carried out."""
    try:
        os.unlink(os.path.join(_folder(project_id), os.path.basename(str(name))))
    except (OSError, InboxError):
        pass


def finish(entry):
    """A request that was carried out: its file goes, and only then."""
    if isinstance(entry, dict):
        forget(entry.get("project"), entry.get("id"))


def reject(entry, why=None, data=None, legacy=None):
    """A request that could not be carried out: it goes to bad/ with the reason, so that it is never lost.

    The request itself leaves the inbox: filed once, it is not tried again by every later refresh.
    """
    if legacy is not None:  # reject(project_id, name, request, why): the form sync used before
        entry, why = _entry(entry, str(why), data), legacy
    if not isinstance(entry, dict):
        return None
    folder = _folder(entry.get("project"))
    bad = os.path.join(folder, "bad")
    _make(bad)
    _check(bad, "inbox folder for refused files")
    name = os.path.basename(str(entry.get("id") or "")) or "entry.json"
    target = os.path.join(bad, name)
    if os.path.lexists(target):
        target = os.path.join(bad, "%s-%08x" % (name, random.getrandbits(32)))
    refused = dict(entry, why=str(why))
    project.write_json(target, refused)
    forget(entry.get("project"), name)
    return target


def prune(project_id):
    """Refused requests older than 30 days go; nothing newer and nothing that waits is touched."""
    project_id = _valid(project_id)
    bad = os.path.join(_folder(project_id), "bad")
    cutoff = time.time() - BAD_DAYS * 86400
    try:
        names = os.listdir(bad)
    except (OSError, InboxError):
        return 0
    gone = 0
    for name in names:
        path = os.path.join(bad, name)
        try:
            if os.stat(path).st_mtime < cutoff:
                os.unlink(path)
                gone += 1
        except OSError:
            continue
    return gone


def quarantined(project_id):
    """Every request of one project that could not be carried out, with the reason; oldest first."""
    project_id = _valid(project_id)
    if not os.path.lexists(os.path.join(project.paths()["inbox"], project_id)):
        return []
    bad = os.path.join(_folder(project_id), "bad")
    try:
        names = sorted(os.listdir(bad))
    except OSError:
        return []
    found = []
    for name in names:
        if name.startswith("."):
            continue
        data = _read(os.path.join(bad, name))
        if data is None:
            continue
        entry = _entry(project_id, name, data)
        entry["why"] = data.get("why") if isinstance(data.get("why"), str) else "refused"
        found.append(entry)
    return found


def retry(project_id, name):
    """Put one refused request back into the inbox; False when there is no such request. Nothing is ever lost:
    the request is written back first and only then taken out of bad/."""
    project_id = _valid(project_id)
    folder = _folder(project_id)
    wanted = os.path.basename(str(name or ""))
    if not wanted or wanted in (".", "..") or os.path.lexists(os.path.join(folder, wanted)):
        return False
    bad = os.path.join(folder, "bad")
    try:
        names = sorted(os.listdir(bad))
    except OSError:
        return False
    source = next((candidate for candidate in names if candidate == wanted or candidate.startswith(wanted + "-")), None)
    data = _read(os.path.join(bad, source)) if source else None
    if data is None:
        return False
    for key in ("why", "id", "project"):
        data.pop(key, None)
    target = wanted if wanted.endswith(".json") else wanted + ".json"
    if os.path.lexists(os.path.join(folder, target)):
        target = "%s-%08x.json" % (target[:-5], random.getrandbits(32))
    project.write_json(os.path.join(folder, target), data)
    try: os.unlink(os.path.join(bad, source))
    except OSError: return False
    return True


def take(project_id):
    """Every waiting request of one project as entries with an id (the file name), oldest first.

    The files stay until finish or reject, so that a refresh that dies in the middle loses nothing.
    """
    return [_entry(project_id, name, data) for name, data in entries(project_id)]


def _waits(folder):
    try:
        names = os.listdir(folder)
    except OSError:
        return False
    return any(name.endswith(".json") and not name.startswith(".") for name in names)


def ids():
    """Every project folder that waits, registered or not; a folder that is not ours is left out."""
    root = project.paths()["inbox"]
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    found = []
    for name in names:
        if not NAME.match(name):
            continue
        path = os.path.join(root, name)
        try:
            _check(path, "inbox folder")
        except InboxError:
            continue
        if _waits(path):
            found.append(name)
    return found
