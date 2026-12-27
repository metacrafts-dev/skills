"""Which refs may hold the record, and whether the record branch may be written now (guides/design.md, section 4)."""
from . import project

NAMES = ("board", "project-board")
REMOTE_REF = "refs/project-board/remote"


def remote_refs(store, name):
    """refs/remotes/<remote>/<name> by exact full name: origin/feature/board is not a record branch."""
    listed = store._ok(["for-each-ref", "--format=%(refname)", "refs/remotes"])
    out = []
    for ref in sorted(listed.split()):
        parts = ref.split("/")
        if len(parts) == 4 and parts[0] == "refs" and parts[1] == "remotes" and parts[3] == name:
            out.append(ref)
    return out


def find(store):
    """(the local branch whose own commit is a record, the name our record has on the remote)."""
    local = remote = None
    for name in NAMES:
        if store._ours("refs/heads/" + name):
            local = name
            break
    for name in NAMES:
        refs = remote_refs(store, name)
        if store._fetched == name:
            refs.append(REMOTE_REF)
        if any(store._ours(ref) for ref in refs):
            remote = name
            break
    return local, remote


def write_name(store):
    """The local branch to write: ours when there is one, else a name that is free or ours, our remote name first."""
    local, remote = find(store)
    if local:
        return local
    for name in ([remote] if remote else []) + list(NAMES):
        if not in_the_way(store, name):
            return name
    raise project.GitError("branches %s that are not ours are in the way" % " and ".join(NAMES))


def in_the_way(store, name):
    """A local branch of that name that is not ours, or a branch of that exact name on a remote that is not ours."""
    sha = store._rev_parse("refs/heads/" + name)
    if sha:
        return not store._is_record(sha)
    return any(not store._ours(ref) for ref in remote_refs(store, name))


def blocked(store, ref):
    """Why this ref must not be written now, or None: it is a link to another branch, or a working folder has it open."""
    name = ref.rsplit("/", 1)[-1]
    if store._git(["symbolic-ref", "-q", ref]).returncode == 0:
        return "the branch %s is a link to another branch. Write that branch instead." % name
    result = store._git(["worktree", "list", "--porcelain"])
    if result.returncode == 0:
        for line in (result.stdout or "").splitlines():
            if line.strip() == "branch " + ref:
                return "the branch %s is open in a working folder. Switch that folder to another branch." % name
    return None