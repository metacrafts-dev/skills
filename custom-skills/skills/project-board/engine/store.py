"""The record of a project: one branch, read and changed without touching the working folder."""
import json
import os
import random
import subprocess
import tempfile
import time

from . import project

AUTHOR = "project-board"
EMAIL = "project-board@localhost"
REMOTE_REF = "refs/project-board/remote"
ZERO = "0" * 40


def _env(extra=None):
    """Nothing inherited may point git somewhere else, and git must not take optional locks."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"
    if extra:
        env.update({str(key): str(value) for key, value in extra.items()})
    return env


def dump(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def load(raw):
    if raw is None:
        return None
    try:
        value = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return value if isinstance(value, dict) else None


def record_path(path):
    text = str(path)
    parts = text.split("/")
    if any(part in ("", ".", "..") for part in parts) or "\\" in text or "\0" in text:
        raise ValueError("not a path in the record: %r" % (path,))
    return "/".join(parts)


class Store:
    def __init__(self, found):
        self.project = found
        self._name = None

    def _cwd(self):
        mine = self.project
        return mine.repo if mine.repo and os.path.isdir(mine.repo) else mine.common

    def _git(self, args, input=None, env=None, timeout=20, binary=False):
        """project.git answers text only; the record needs bytes, exit codes and stderr as well."""
        command = ["git", "-C", self._cwd(), "-c", "gc.auto=0", "-c", "maintenance.auto=false"]
        command += [str(arg) for arg in args]
        kwargs = {"capture_output": True, "timeout": timeout, "env": _env(env)}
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

    def _named_refs(self, name):
        listed = self._ok(["for-each-ref", "--format=%(refname)", "refs/remotes"])
        return ["refs/heads/" + name] + sorted(ref for ref in listed.split() if ref.endswith("/" + name))

    def _exists(self, name):
        return any(self._rev_parse(ref) for ref in self._named_refs(name))

    def _is_record(self, spec):
        data = load(self._cat(spec, ["board.json"]).get("board.json"))
        return isinstance(data, dict) and data.get("projectBoard") == 1

    def _find_branch(self):
        for name in ("board", "project-board"):
            for ref in self._named_refs(name):
                sha = self._rev_parse(ref)
                if sha and self._is_record(sha):
                    return name
        sha = self._rev_parse(REMOTE_REF)
        if sha and self._is_record(sha):
            return "project-board" if self._exists("board") else "board"
        return None

    def branch(self):
        """The branch of the record; looked up again until there is one, then kept."""
        if self._name is None:
            self._name = self._find_branch()
        return self._name

    def new_name(self):
        """board, unless somebody else's branch of that name is in the way."""
        return "project-board" if self._exists("board") else "board"

    def _free_name(self):
        name = self.new_name()
        sha = self._rev_parse("refs/heads/" + name)
        if sha and not self._is_record(sha):
            raise project.GitError("a branch %s that is not ours is in the way" % name)
        return name

    def head(self):
        name = self.branch()
        if not name:
            return None
        local = self._rev_parse("refs/heads/" + name)
        if local:
            return local
        for ref in [REMOTE_REF] + self._named_refs(name)[1:]:
            sha = self._rev_parse(ref)
            if sha and self._is_record(sha):
                return sha
        return None

    def _ls_tree(self, commit):
        out = self._ok(["ls-tree", "-r", "-z", commit], binary=True)
        paths = []
        for entry in out.split(b"\0"):
            meta, _, name = entry.partition(b"\t")
            if name and meta.split(b" ")[1] == b"blob":
                paths.append(name.decode("utf-8"))
        return paths

    def _cat(self, spec, paths):
        if not paths:
            return {}
        text = "\n".join("%s:%s" % (spec, path) for path in paths) + "\n"
        data = self._ok(["cat-file", "--batch"], input=text.encode("utf-8"), binary=True)
        out, pos = {}, 0
        for path in paths:
            end = data.find(b"\n", pos)
            if end < 0:
                raise project.GitError("cat-file stopped early at %s" % path)
            parts = data[pos:end].decode("utf-8", "replace").split(" ")
            pos = end + 1
            if len(parts) != 3 or parts[1] != "blob":
                continue
            size = int(parts[2])
            out[path] = data[pos:pos + size]
            pos += size + 1
        return out

    def _snapshot(self, commit):
        if not commit:
            return {}
        paths = self._ls_tree(commit)
        blobs = self._cat(commit, paths)
        out = {}
        for path in paths:
            value = load(blobs.get(path))
            if value is not None:
                out[path] = value
        return out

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

    def _hash(self, raw):
        return self._ok(["hash-object", "-w", "--stdin"], input=raw, binary=True).decode().strip()

    def _write_tree(self, base, changes):
        """The tree of base with changes laid over it; the index is a file of our own, never the repository's."""
        with tempfile.TemporaryDirectory(prefix="project-board-index-") as folder:
            env = {"GIT_INDEX_FILE": os.path.join(folder, "index")}
            if base:
                self._ok(["read-tree", base], env=env)
            lines = []
            for path, value in changes.items():
                name = path.encode("utf-8")
                if value is None:
                    lines.append(b"0 " + ZERO.encode() + b"\t" + name + b"\0")
                else:
                    lines.append(b"100644 %s\t%s\0" % (self._hash(dump(value)).encode(), name))
            if lines:
                self._ok(["update-index", "-z", "--add", "--index-info"], input=b"".join(lines), env=env, binary=True)
            return self._ok(["write-tree"], env=env)

    def _commit(self, tree, parents, message):
        args = ["commit-tree", tree]
        for parent in parents:
            args += ["-p", parent]
        env = {"GIT_AUTHOR_NAME": AUTHOR, "GIT_AUTHOR_EMAIL": EMAIL,
               "GIT_COMMITTER_NAME": AUTHOR, "GIT_COMMITTER_EMAIL": EMAIL}
        text = "%s\n\nSigned-off-by: %s <%s>\n" % (str(message).strip(), AUTHOR, EMAIL)
        return self._ok(args, input=text.encode("utf-8"), env=env, binary=True).decode().strip()

    def _update_ref(self, ref, new, old):
        result = self._git(["update-ref", "-m", "project-board", ref, new, old or ZERO])
        return result.returncode == 0

    def change(self, fn, message):
        name = self.branch() or self._free_name()
        ref = "refs/heads/" + name
        for _ in range(200):
            old = self._rev_parse(ref)
            base = old or self.head()
            record = self._snapshot(base)
            changes, result = fn(record.get)
            changes = {record_path(path): value for path, value in (changes or {}).items()}
            if all(record.get(path) == value for path, value in changes.items()):
                return result
            tree = self._write_tree(base, changes)
            commit = self._commit(tree, [base] if base else [], message)
            if self._update_ref(ref, commit, old):
                self._name = name
                return result
            time.sleep(random.uniform(0.002, 0.03))
        raise project.GitError("the record branch %s kept moving" % name)

    def create(self, settings):
        name = self.branch()
        if name:
            if not self._rev_parse("refs/heads/" + name):
                self._update_ref("refs/heads/" + name, self.head(), None)
            return name
        name = self._free_name()
        data = dict(settings or {})
        data["projectBoard"] = 1
        self.change(lambda read: ({"board.json": data}, None), "board: first record")
        return name

    def exchange(self):
        from . import store_merge  # reads names of this module, so it cannot be imported above
        try:
            return store_merge.exchange(self)
        finally:
            self._name = None  # the record may have arrived from the remote: look for the branch again

    def writable(self):
        common = self.project.common
        if not common:
            return False
        return os.access(os.path.join(common, "objects"), os.W_OK | os.X_OK) and os.access(common, os.W_OK | os.X_OK)
