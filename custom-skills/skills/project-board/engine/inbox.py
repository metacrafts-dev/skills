"""The inbox: what a command leaves behind when it cannot write the record itself."""
import datetime
import json
import os
import random
import re
import stat

from . import project

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")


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
            if not chunk:
                break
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
    try:
        os.rename(path, target)
    except OSError:
        pass


def entries(project_id):
    """Every waiting request of one project as (file name, request), oldest first; nothing is removed.

    A file that cannot be read goes to bad/. The caller removes a request once it was carried out, so
    that a refresh that dies in the middle loses nothing.
    """
    project_id = _valid(project_id)
    if not os.path.lexists(os.path.join(project.paths()["inbox"], project_id)):
        return []
    folder = _folder(project_id)
    try:
        names = sorted(os.listdir(folder))
    except FileNotFoundError:
        return []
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


def reject(project_id, name, data, why):
    """A request that could not be carried out: it goes to bad/ with the reason, so that it is never lost.

    The request itself leaves the inbox: filed once, it is not tried again by every later refresh.
    """
    folder = _folder(project_id)
    bad = os.path.join(folder, "bad")
    _make(bad)
    _check(bad, "inbox folder for refused files")
    name = os.path.basename(str(name)) or "entry.json"
    target = os.path.join(bad, name)
    if os.path.lexists(target):
        target = os.path.join(bad, "%s-%08x" % (name, random.getrandbits(32)))
    entry = dict(data) if isinstance(data, dict) else {"op": None, "args": data}
    entry["why"] = str(why)
    project.write_json(target, entry)
    forget(project_id, name)
    return target


def take(project_id):
    """Every waiting request of one project, oldest first; the files go."""
    found = entries(project_id)
    for name, _data in found:
        forget(project_id, name)
    return [data for _name, data in found]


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
