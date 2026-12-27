"""The record of a project: one branch, read and changed without touching the working folder."""
import os
import random
import re
import subprocess
import time

from . import project
from . import store_refs as refs
from . import store_tree as tree
from .store_refs import NAMES, REMOTE_REF
from .store_tree import AUTHOR, EMAIL, ZERO, dump, load

CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class Blocked(project.GitError):
    """The record branch must not be written now; the message says why."""


class _Reader:
    """What a change may read: the record of the commit it builds on."""

    def __init__(self, record):
        self._record = record

    def __call__(self, path):
        return self._record.get(path)

    def all(self, prefix=""):
        return {path: value for path, value in self._record.items() if path.startswith(prefix)}


def record_path(path):
    text = str(path)
    parts = text.split("/")
    if any(part in ("", ".", "..") for part in parts) or "\\" in text or CONTROL.search(text):
        raise ValueError("not a path in the record: %r" % (path,))
    return "/".join(parts)


def _env(extra=None):
    """Nothing inherited may point git somewhere else, and git must not take optional locks."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"
    if extra:
        env.update({str(key): str(value) for key, value in extra.items()})
    return env


class Store:
    def __init__(self, found):
        self.project = found
        self._name = None
        self._remote = None
        self._fetched = None
        self._records = {}
        self.blocked = None
        self._deadline = None

    def _cwd(self):
        mine = self.project
        return mine.repo if mine.repo and os.path.isdir(mine.repo) else mine.common

    def out_of_time(self):
        return self._deadline is not None and time.monotonic() >= self._deadline

    def _git(self, args, input=None, env=None, timeout=20, binary=False):
        """project.git answers text only; the record needs bytes, exit codes and stderr as well."""
        limit = timeout
        if self._deadline is not None:
            left = self._deadline - time.monotonic()
            if left <= 0:
                raise project.GitError("git %s: out of time" % (args[0] if args else "?"))
            limit = max(0.05, min(float(timeout), left))
        command = ["git", "-C", self._cwd()] + list(project.GIT_SAFE) + [str(arg) for arg in args]
        kwargs = {"capture_output": True, "timeout": limit, "env": _env(env)}
        if not binary:
            kwargs.update(text=True, encoding="utf-8", errors="replace")
        if input is None:
            kwargs["stdin"] = subprocess.DEVNULL
        elif binary:
            kwargs["input"] = input if isinstance(input, bytes) else str(input).encode("utf-8")
        else:
            kwargs["input"] = input.decode("utf-8") if isinstance(input, bytes) else str(input)
        try:
            return subprocess.run(command, **kwargs)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise project.GitError("git %s: %s" % (args[0], exc))

    def _ok(self, args, **kwargs):
        result = self._git(args, **kwargs)
        if result.returncode != 0:
            stderr = result.stderr
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", "replace")
            raise project.GitError(stderr, result.returncode)
        return result.stdout if isinstance(result.stdout, bytes) else result.stdout.rstrip("\n")

    def _rev_parse(self, ref):
        result = self._git(["rev-parse", "--verify", "--quiet", ref + "^{commit}"])
        return result.stdout.strip() if result.returncode == 0 else None

    def _is_record(self, spec):
        """Is the commit behind spec (a sha or a ref) a record? Its own board.json has to say so."""
        sha = spec if tree.OID.fullmatch(str(spec)) else self._rev_parse(spec)
        if not sha:
            return False
        if sha not in self._records:
            data = load(self._cat(sha, ["board.json"]).get("board.json"))
            self._records[sha] = isinstance(data, dict) and data.get("projectBoard") == 1
        return self._records[sha]

    def _ours(self, ref):
        sha = self._rev_parse(ref)
        return bool(sha and self._is_record(sha))

    def _locate(self):
        if self._name is None:
            self._name, self._remote = refs.find(self)
        return self._name, self._remote

    def _write_name(self):
        return refs.write_name(self)

    def branch(self):
        """The local branch of the record, or the one it will be adopted on; None when there is no record."""
        local, _remote = self._locate()
        if local:
            return local
        return self._write_name() if self.head() else None

    def new_name(self):
        return self._write_name()

    def head(self):
        """The commit of the record: our local branch, else the record of the remote."""
        local, remote = self._locate()
        candidates = ["refs/heads/" + local] if local else []
        if remote:
            candidates += refs.remote_refs(self, remote)
        candidates.append(REMOTE_REF)
        for ref in candidates:
            sha = self._rev_parse(ref)
            if sha and self._is_record(sha):
                return sha
        return None

    def _ls_tree(self, commit):
        return tree.ls_tree(self, commit)

    def _cat(self, spec, paths):
        return tree.cat(self, spec, paths)

    def _snapshot(self, commit):
        return tree.snapshot(self, commit)

    def read(self, path):
        commit = self.head()
        return load(self._cat(commit, [path]).get(path)) if commit else None

    def all(self, prefix=""):
        record = self._snapshot(self.head())
        return {path: value for path, value in record.items() if path.startswith(prefix)}

    def log(self, limit=20):
        commit = self.head()
        if not commit:
            return []
        out = self._ok(["log", "--format=%cI%x00%s", "-n", int(limit), commit])
        rows = []
        for line in out.splitlines():
            at, _, subject = line.partition("\0")
            rows.append({"at": at, "subject": subject})
        return rows

    def at(self, time):
        commit = self.head()
        if not commit:
            return None
        return self._ok(["rev-list", "-1", "--before=%s" % time, commit]).strip() or None

    def committed_at(self, path):
        """When the newest commit that touched one path of the record was written; None when there is none."""
        commit = self.head()
        if not commit:
            return None
        try:
            out = self._ok(["log", "-1", "--format=%cI", commit, "--", record_path(path)])
        except project.GitError:
            return None
        return out.strip() or None

    def filed(self, entry_id):
        """Does one of the last 300 commits of the record branch carry the trailer "Request: <id>"?"""
        commit = self.head()
        text = str(entry_id or "")
        if not commit or not text or "\n" in text or "\r" in text:
            return False
        out = self._ok(["log", "-n", "300", "--format=%B%x00", commit], binary=True)
        line = ("Request: " + text).encode("utf-8")
        return any(line == row.strip() for message in out.split(b"\0") for row in message.split(b"\n"))

    def _hash(self, raw):
        return self._ok(["hash-object", "-w", "--stdin"], input=raw, binary=True).decode().strip()

    def _write_tree(self, base, changes):
        return tree.write_tree(self, base, changes)

    def _commit(self, tree_id, parents, message, trailers=""):
        return tree.commit(self, tree_id, parents, message, trailers)

    def _update_ref(self, ref, new, old):
        if ref.startswith("refs/heads/"):
            why = refs.blocked(self, ref)
            if why:
                raise Blocked(why)
        result = self._git(["update-ref", "-m", "project-board", ref, new, old or ZERO])
        return result.returncode == 0

    def change(self, fn, message, trailers=""):
        name = None
        for _ in range(200):
            name = self._write_name()  # whose branch it is, looked up again on every try
            ref = "refs/heads/" + name
            old = self._rev_parse(ref)
            if old and not self._is_record(old):
                raise project.GitError("a branch %s that is not ours is in the way" % name)
            base = old or self.head()
            record = self._snapshot(base)
            changes, result = fn(_Reader(record))
            changes = {record_path(path): value for path, value in (changes or {}).items()}
            if all(record.get(path) == value for path, value in changes.items()):
                return result
            new_tree = self._write_tree(base, changes)
            commit = self._commit(new_tree, [base] if base else [], message, trailers)
            if self._update_ref(ref, commit, old):
                self._name = name
                return result
            self._name = None
            time.sleep(random.uniform(0.002, 0.03))
        raise project.GitError("the record branch %s kept moving" % name)

    def create(self, settings):
        name = self.branch()
        if name:
            if not self._rev_parse("refs/heads/" + name):
                self._update_ref("refs/heads/" + name, self.head(), None)
            return name
        name = self._write_name()
        data = dict(settings or {})
        data["projectBoard"] = 1
        self.change(lambda read: ({"board.json": data}, None), "board: first record")
        return name

    def exchange(self, timeout=None):
        """Fetch, merge and push the record; timeout is how many seconds this may take."""
        from . import store_merge  # reads names of this module, so it cannot be imported above
        if timeout is not None and timeout <= 0:
            return "local only: out of time"
        old = self._deadline
        self._deadline = time.monotonic() + timeout if timeout is not None else None
        try:
            return store_merge.exchange(self)
        finally:
            self._deadline = old
            self._name = self._remote = self._fetched = None  # look for the branch again

    def writable(self):
        """False when the record cannot be written here; self.blocked says why a branch must not be written."""
        common = self.project.common
        self.blocked = None
        if not common:
            return False
        if not (os.access(os.path.join(common, "objects"), os.W_OK | os.X_OK) and os.access(common, os.W_OK | os.X_OK)):
            return False
        try:
            name = self._write_name()
        except project.GitError:
            return False
        self.blocked = refs.blocked(self, "refs/heads/" + name)
        return self.blocked is None