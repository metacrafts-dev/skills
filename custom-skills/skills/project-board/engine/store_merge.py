"""Fetching, merging and pushing the record (guides/design.md, section 5)."""
import os

from . import merge_keys, project
from .merge_keys import MISSING, merge_item, split_question, stamp, when
from .store import REMOTE_REF, load
from .store_refs import NAMES

PUSH_REMOTE = "project-board-push"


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
    """What to lay over the other side's tree: our changes, merged key by key where both sides changed a file.
    Returns (changes, notes): the notes name what a merge left out."""
    ours = set(changed_paths(store, base, local))
    theirs = set(changed_paths(store, base, other))
    paths = sorted(ours | theirs)
    mine, other_side, before = values(store, local, paths), values(store, other, paths), values(store, base, paths)
    taken = set(store._ls_tree(local)) | set(store._ls_tree(other)) | (set(store._ls_tree(base)) if base else set())
    notes, out = [], {}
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
            split = split_question(path, before.get(path), mine[path], other_side[path], taken)
            if split:
                out[path], out[split[1]] = split[0], split[2]
            else:
                out[path] = merge_item(before.get(path), mine[path], other_side[path], notes, path)
    return out, notes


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


def push_blocked(store, sha):
    """Why this very commit must not be pushed, or None: push is read from it, the visibility from the state."""
    settings = values(store, sha, ["board.json"]).get("board.json") or {}
    flag = settings.get("push", True)
    if not isinstance(flag, bool):
        return "push is not true or false in board.json"
    if flag is False:
        return "push is off in board.json"
    may_push = getattr(project, "may_push", None)
    if callable(may_push):
        allowed, why = may_push(store.project)
        return None if allowed else (why or "the project may not be pushed")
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
            store._fetched = name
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
    changes, notes = merge_changes(store, base, local, other)
    new_tree = store._write_tree(other, changes)
    message = "board: merge the remote record"
    if notes:
        message += "\n\nLeft out, the other side was later:\n" + "\n".join("- " + note for note in notes[:20])
    commit = store._commit(new_tree, [local, other], message)
    return store._update_ref("refs/heads/" + name, commit, local)


def push(store, url, sha, ref):
    """None when the push went through, else what git said; the address lives in the environment only."""
    env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "remote.%s.url" % PUSH_REMOTE, "GIT_CONFIG_VALUE_0": url}
    try:
        result = store._git(["push", PUSH_REMOTE, "%s:%s" % (sha, ref)], env=env, timeout=60)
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
        if store.out_of_time():
            return "local only: out of time"
        return "failed: %s" % _why(str(exc))


def _exchange(store):
    if store.out_of_time():
        return "local only: out of time"
    remote = first_remote(store)
    url = remote_url(store, remote) if remote else None
    if not url:
        return "local only: there is no remote"
    why = None
    for _ in range(10):
        if store.out_of_time():
            return "local only: out of time"
        store._name = store._remote = None
        _local, remote_name = store._locate()
        names = [remote_name] if remote_name else list(NAMES)
        fetched, other, problem = fetch_record(store, remote, names)
        if store.out_of_time():
            return "local only: out of time"
        if problem:
            return "local only: " + problem
        name = store._write_name()  # whose branch it is, looked up again on every round
        ref = "refs/heads/" + name
        local = store._rev_parse(ref)
        if local and not store._is_record(local):
            return "failed: a branch %s that is not ours is in the way" % name
        target = "refs/heads/" + (fetched or remote_name or name)
        if not local and not other:
            known = store.head()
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
            continue  # the branch moved: nothing to merge yet, go round again
        sha = store._rev_parse(ref)
        if not sha:
            return "failed: the record branch %s is gone" % name
        blocked = push_blocked(store, sha)
        if blocked:
            return "local only: " + blocked
        if store._rev_parse(ref) != sha:
            continue  # the branch moved meanwhile: go round again
        text = push(store, url, sha, target)
        if store.out_of_time():
            return "local only: out of time"
        if text is None:
            return "pushed"
        why = _why(text)
        if not _refused(text):
            return "failed: " + why
    return "failed: " + (why or "the remote kept moving")