"""Fetching, merging and pushing the record (guides/design.md, section 5)."""
import datetime
import os

from . import project
from .store import REMOTE_REF, load

PUSH_REMOTE = "project-board-push"
MISSING = object()


def when(text):
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=datetime.timezone.utc)


def stamp(item):
    """The newest of at, asked and answer.at of a record; None when it carries none."""
    if not isinstance(item, dict):
        return None
    answer = item.get("answer")
    texts = [item.get("at"), item.get("asked"), answer.get("at") if isinstance(answer, dict) else None]
    moments = [moment for moment in map(when, texts) if moment]
    return max(moments) if moments else None


def theirs_later(ours, theirs):
    mine, other = stamp(ours), stamp(theirs)
    return bool(other and (mine is None or other > mine))


def _changed(base, side):
    return {key: side.get(key, MISSING) for key in set(base) | set(side)
            if base.get(key, MISSING) != side.get(key, MISSING)}


def merge_item(base, ours, theirs):
    """Field by field: our change, then theirs; a field both changed goes to the later record."""
    if not isinstance(ours, dict) or not isinstance(theirs, dict):
        return theirs if theirs_later(ours, theirs) else ours
    base = base if isinstance(base, dict) else {}
    mine, other, out = _changed(base, ours), _changed(base, theirs), dict(base)
    for key, value in mine.items():
        if value is MISSING:
            out.pop(key, None)
        else:
            out[key] = value
    for key, value in other.items():
        if key in mine and mine[key] != value and not theirs_later(ours, theirs):
            value = mine[key]
        if value is MISSING:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def values(store, spec, paths):
    found = store._cat(spec, paths) if spec else {}
    out = {}
    for path, raw in found.items():
        value = load(raw)
        if value is not None:
            out[path] = value
    return out


def changed_paths(store, base, side):
    if not base:
        base = store._ok(["hash-object", "-t", "tree", "--stdin"], input=b"", binary=True).decode().strip()
    out = store._ok(["diff-tree", "-r", "--no-renames", "--name-only", "-z", base, side], binary=True)
    return [name.decode("utf-8") for name in out.split(b"\0") if name]


def merge_changes(store, base, local, other):
    """What to lay over the other side's tree: our changes, merged where both sides changed a file."""
    ours = set(changed_paths(store, base, local))
    theirs = set(changed_paths(store, base, other))
    paths = sorted(ours | theirs)
    mine, other_side, before = values(store, local, paths), values(store, other, paths), values(store, base, paths)
    out = {}
    for path in paths:
        if path not in ours:
            continue
        if path not in theirs:
            out[path] = mine.get(path)
        elif path == "board.json" and not base:
            continue
        elif path not in other_side:
            out[path] = mine.get(path)
        elif path not in mine:
            continue
        else:
            out[path] = merge_item(before.get(path), mine[path], other_side[path])
    return out


def first_remote(store):
    names = store._ok(["remote"]).split()
    if not names:
        return None
    return "origin" if "origin" in names else sorted(names)[0]


def remote_url(store, remote):
    for key in ("remote.%s.pushurl" % remote, "remote.%s.url" % remote):
        result = store._git(["config", "--get", key])
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip().splitlines()[0]
    return None


def push_blocked(store):
    """Why this project must not be pushed, or None."""
    settings = store.read("board.json") or {}
    if settings.get("push", True) is False:
        return "push is off in board.json"
    record = project.read_json(os.path.join(project.paths()["home"], "projects", store.project.id + ".json"), None)
    public = record.get("public") if isinstance(record, dict) else None
    if public is True:
        return "the project is public"
    if public is not False:
        return "the visibility of the project is unknown"
    return None


def forget(store):
    if store._rev_parse(REMOTE_REF):
        store._git(["update-ref", "-d", REMOTE_REF])


def fetch_record(store, remote, names):
    """(branch, commit) of the record on the remote, (None, None) when it has none, or a problem text."""
    for name in names:
        spec = "+refs/heads/%s:%s" % (name, REMOTE_REF)
        args = ["fetch", "--no-write-fetch-head", "--no-tags", "--refmap=", remote, spec]
        try:
            result = store._git(args, timeout=60)
        except project.GitError as exc:
            return None, None, "the remote cannot be reached: %s" % exc
        if result.returncode != 0:
            text = result.stderr or ""
            if "couldn't find remote ref" in text:
                forget(store)
                continue
            return None, None, "the remote cannot be reached: %s" % _why(text)
        sha = store._rev_parse(REMOTE_REF)
        if sha and store._is_record(sha):
            return name, sha, None
        if sha:
            forget(store)
    return None, None, None


def is_ancestor(store, older, newer):
    return store._git(["merge-base", "--is-ancestor", older, newer]).returncode == 0


def merge_base(store, local, other):
    """The commit both sides start from; None when the two records have none in common."""
    result = store._git(["merge-base", local, other])
    if result.returncode == 0:
        return result.stdout.strip() or None
    if result.returncode == 1:
        return None
    raise project.GitError(result.stderr, result.returncode)


def merge_commit(store, name, local, other):
    base = merge_base(store, local, other)
    tree = store._write_tree(other, merge_changes(store, base, local, other))
    commit = store._commit(tree, [local, other], "board: merge the remote record")
    return store._update_ref("refs/heads/" + name, commit, local)


def push(store, url, ref):
    """None when the push went through, else what git said; the address lives in the environment only."""
    env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "remote.%s.url" % PUSH_REMOTE, "GIT_CONFIG_VALUE_0": url}
    try:
        result = store._git(["push", PUSH_REMOTE, "%s:%s" % (ref, ref)], env=env, timeout=60)
    except project.GitError as exc:
        return str(exc)
    if result.returncode == 0:
        return None
    return (result.stderr or "").replace(url, "<remote>") or "push failed"


def _why(text):
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    for line in lines:
        if any(word in line.lower() for word in ("rejected", "error", "fatal", "denied", "unable")):
            return line
    return lines[0] if lines else ""


def _refused(text):
    """Did the remote refuse because it moved on? Then fetching again and merging again can still work."""
    lowered = (text or "").lower()
    words = ("rejected", "non-fast-forward", "fetch first", "stale info", "cannot lock ref",
             "unable to lock", "already exists", "failed to push")
    return any(word in lowered for word in words)


def exchange(store):
    """What happened: "pushed", "same", "local only: <why>" or "failed: <why>"."""
    try:
        return _exchange(store)
    except project.GitError as exc:
        return "failed: %s" % _why(str(exc))


def _exchange(store):
    remote = first_remote(store)
    url = remote_url(store, remote) if remote else None
    if not url:
        return "local only: there is no remote"
    branch = store.branch()
    names = [branch] if branch else (["project-board"] if store._exists("board") else ["board", "project-board"])
    why = None
    for _ in range(10):
        fetched, other, problem = fetch_record(store, remote, names)
        if problem:
            return "local only: " + problem
        name = fetched or branch
        ref = "refs/heads/" + name if name else None
        local = store._rev_parse(ref) if ref else None
        if not local and not other:
            known = store.head() if name else None
            if not known or not store._update_ref(ref, known, None):
                return "local only: there is no record yet"
            local = known
        if other and not local:
            if not store._update_ref(ref, other, None):
                return "failed: a branch %s that is not ours is in the way" % name
            return "same"
        if other and local == other:
            return "same"
        if other and is_ancestor(store, local, other):
            store._update_ref(ref, other, local)
            return "same"
        if other and not is_ancestor(store, other, local) and not merge_commit(store, name, local, other):
            continue  # the remote is behind us: nothing to merge, only to push
        blocked = push_blocked(store)
        if blocked:
            return "local only: " + blocked
        text = push(store, url, ref)
        if text is None:
            return "pushed"
        why = _why(text)
        if not _refused(text):
            return "failed: " + why
    return "failed: " + (why or "the remote kept moving")
