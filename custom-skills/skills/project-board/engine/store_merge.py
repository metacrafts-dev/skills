"""Fetching, merging and pushing the record (guides/design.md, section 5)."""
import os
import time

from . import project, sync_guard
from .store import LOCK_WAIT, REMOTE_REF, Locked, lock_message
from .store_merge_changes import merge_changes, union, values
from .store_refs import NAMES

PUSH_REMOTE = "project-board-push"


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


def push_target(store):
    """(address, why): THE push address of this project, the one the guard and the hash use."""
    return sync_guard.push_address(store.project)


def tip_settings(store, ref):
    """(the commit a ref points at, board.json of that very commit); the settings are None when that commit is
    not a record: no board.json, or a marker that is not 1."""
    sha = store._rev_parse(ref)
    if not sha:
        return None, None
    data = values(store, sha, ["board.json"]).get("board.json")
    if not isinstance(data, dict) or data.get("projectBoard") != 1:
        return sha, None
    return sha, data


def push_blocked(store, sha, settings=None):
    """Why this very commit must not be pushed, or None: push is read from it, the visibility from the state."""
    if settings is None:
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
        store._git(["update-ref", "--no-deref", "-d", REMOTE_REF])


def fetch_record(store, remote, names):
    """(branch, commit) of the record on the remote, (None, None) when it has none, or a problem text."""
    for name in names:
        spec = "+refs/heads/%s:%s" % (name, REMOTE_REF)
        args = ["fetch", "--no-write-fetch-head", "--no-tags", "--no-recurse-submodules", "--refmap=", remote, spec]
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


def move_ref(store, ref, new, old):
    """False when the ref moved meanwhile; a lock file in the way is waited out, then named."""
    until = time.monotonic() + LOCK_WAIT
    while True:
        done, lock = store._update_ref(ref, new, old)
        if done or lock is None:
            return done
        if time.monotonic() >= until:
            raise Locked(lock_message(*lock))
        time.sleep(0.05)


def merge_commit(store, name, local, other):
    base = merge_base(store, local, other)
    changes, notes, rows = merge_changes(store, base, local, other)
    if rows:  # what this merge left out stays in the record for a week, so that check can show it
        current = changes.get("merge-notes.json")
        if current is None:
            current = values(store, other, ["merge-notes.json"]).get("merge-notes.json")
        at = project.now()
        changes["merge-notes.json"] = union("merge-notes.json", current, {"conflicts": [dict(row, at=at) for row in rows]}, None)
    new_tree = store._write_tree(other, changes)
    message = "board: merge the remote record"
    if notes:
        message += "\n\nLeft out, the other side was later:\n" + "\n".join("- " + note for note in notes[:20])
    commit = store._commit(new_tree, [local, other], message)
    return move_ref(store, "refs/heads/" + name, commit, local)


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
    if not remote:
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
            if not known or not move_ref(store, ref, known, None):
                return "local only: there is no record yet"
            local = known
        if other and not local:
            if not move_ref(store, ref, other, None):
                return "failed: a branch %s that is not ours is in the way" % name
            return "same"
        if other and local == other:
            return "same"
        if other and is_ancestor(store, local, other):
            if move_ref(store, ref, other, local):
                return "same"
            continue
        if other and not is_ancestor(store, other, local) and not merge_commit(store, name, local, other):
            continue  # the branch moved: nothing to merge yet, go round again
        sha, settings = tip_settings(store, ref)  # tip, marker and push: read from this one commit
        if not sha:
            return "failed: the record branch %s is gone" % name
        if settings is None:
            return "failed: the record branch holds something else"
        blocked = push_blocked(store, sha, settings)
        if blocked:
            return "local only: " + blocked
        url, problem = push_target(store)  # only pushing needs the address: the remote is read without it
        if not url:
            return "local only: " + problem
        text = push(store, url, sha, target)
        if store.out_of_time():
            return "local only: out of time"
        if text is None:
            tip = store._rev_parse(ref)
            if tip == sha or (tip and is_ancestor(store, sha, tip)):
                return "pushed"
            continue  # the local tip is no longer a descendant of what was pushed: go round again
        why = _why(text)
        if not _refused(text):
            return "failed: " + why
    return "failed: " + (why or "the remote kept moving")