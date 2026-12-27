"""Blobs by object id, trees and commits: what the record needs from git, without the repository's own index."""
import json
import os
import re
import tempfile

from . import project

AUTHOR = "project-board"
EMAIL = "project-board@localhost"
ZERO = "0" * 40
OID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
MAX_BLOB = 256 * 1024


def dump(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def load(raw):
    if raw is None:
        return None
    try:
        value = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError, MemoryError):
        return None
    return value if isinstance(value, dict) else None


def _sizes(store, oids):
    """{object id: size} from cat-file --batch-check; the contents are not asked for here."""
    text = "".join(oid + "\n" for oid in oids)
    out = store._ok(["cat-file", "--batch-check"], input=text.encode("ascii"), binary=True)
    found = {}
    for line in out.split(b"\n"):
        parts = line.decode("ascii", "replace").split()
        if len(parts) == 3 and OID.fullmatch(parts[0]) and parts[2].isdigit():
            found[parts[0]] = int(parts[2])
    return found


def _note_large(store, paths):
    noted = getattr(store, "too_large", None)
    if noted is None:
        noted = store.too_large = set()
    noted.update(paths)


def ls_tree(store, commit):
    """{path: blob id} of one commit; paths come from ls-tree -z, so any byte may be in them."""
    out = store._ok(["ls-tree", "-r", "-z", commit], binary=True)
    found = {}
    for entry in out.split(b"\0"):
        meta, _, name = entry.partition(b"\t")
        parts = meta.split(b" ")
        if name and len(parts) == 3 and parts[1] == b"blob" and OID.fullmatch(parts[2].decode("ascii", "replace")):
            found[name.decode("utf-8", "replace")] = parts[2].decode("ascii")
    return found


def cat(store, spec, paths):
    """{path: bytes} for the paths that exist in the tree of spec; git is asked by object id, never by path.
    Blobs over MAX_BLOB are never read; their paths are noted on store.too_large."""
    tree = ls_tree(store, spec)
    wanted = [(path, tree[path]) for path in paths if path in tree]
    if not wanted:
        return {}
    measured = _sizes(store, sorted({oid for _path, oid in wanted}))
    absent = sorted({oid for _path, oid in wanted if oid not in measured})
    if absent:
        raise project.GitError("cat-file gave no size for %s" % absent[0])
    small = [(path, oid) for path, oid in wanted if measured[oid] <= MAX_BLOB]
    big = sorted({path for path, oid in wanted if measured[oid] > MAX_BLOB})
    if big:
        _note_large(store, big)
    if not small:
        return {}
    text = "".join(oid + "\n" for _path, oid in small)
    data = store._ok(["cat-file", "--batch"], input=text.encode("ascii"), binary=True)
    out, pos = {}, 0
    for path, oid in small:
        end = data.find(b"\n", pos)
        if end < 0:
            raise project.GitError("cat-file stopped early at %s" % oid)
        parts = data[pos:end].decode("ascii", "replace").split(" ")
        pos = end + 1
        if len(parts) != 3 or parts[0] != oid or parts[1] != "blob":
            raise project.GitError("cat-file gave no blob for %s" % oid)
        size = int(parts[2])
        out[path] = data[pos:pos + size]
        pos += size + 1
    return out


def snapshot(store, commit):
    """Every JSON object of one commit."""
    if not commit:
        return {}
    tree = ls_tree(store, commit)
    blobs = cat(store, commit, list(tree))
    out = {}
    for path in tree:
        value = load(blobs.get(path))
        if value is not None:
            out[path] = value
    return out


def write_tree(store, base, changes):
    """The tree of base with changes laid over it; the index is a file of our own, never the repository's."""
    with tempfile.TemporaryDirectory(prefix="project-board-index-") as folder:
        env = {"GIT_INDEX_FILE": os.path.join(folder, "index")}
        if base:
            store._ok(["read-tree", base], env=env)
        lines = []
        for path, value in changes.items():
            name = path.encode("utf-8")
            if value is None:
                lines.append(b"0 " + ZERO.encode() + b"\t" + name + b"\0")
            else:
                lines.append(b"100644 %s\t%s\0" % (store._hash(dump(value)).encode(), name))
        if lines:
            store._ok(["update-index", "-z", "--add", "--index-info"], input=b"".join(lines), env=env, binary=True)
        return store._ok(["write-tree"], env=env)


def commit(store, tree, parents, message, trailers=""):
    args = ["commit-tree", tree]
    for parent in parents:
        args += ["-p", parent]
    env = {"GIT_AUTHOR_NAME": AUTHOR, "GIT_AUTHOR_EMAIL": EMAIL,
           "GIT_COMMITTER_NAME": AUTHOR, "GIT_COMMITTER_EMAIL": EMAIL}
    text = "%s\n\n%sSigned-off-by: %s <%s>\n" % (str(message).strip(), trailers, AUTHOR, EMAIL)
    return store._ok(args, input=text.encode("utf-8"), env=env, binary=True).decode().strip()