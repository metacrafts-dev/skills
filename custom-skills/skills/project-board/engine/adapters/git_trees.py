"""Worktree facts of the git adapter: one status call per worktree, commit times from the caller."""
import datetime, os, subprocess
from concurrent.futures import ThreadPoolExecutor
from .. import gitrun
from .. import project as pj


def _iso(seconds):
    return datetime.datetime.fromtimestamp(float(seconds)).astimezone().replace(microsecond=0).isoformat()


def entries(project):
    out = pj.git(project, "worktree", "list", "--porcelain")
    found, current = [], None
    for line in out.splitlines():
        if line.startswith("worktree "):
            if current:
                found.append(current)
            current = {"path": line[9:].strip(), "branch": None, "sha": None, "bare": False}
        elif current is None:
            continue
        elif line.startswith("HEAD "):
            sha = line[5:].strip()
            current["sha"] = None if not sha or set(sha) <= {"0"} else sha
        elif line.startswith("branch "):
            ref = line[7:].strip()
            current["branch"] = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
        elif line.strip() == "bare":
            current["bare"] = True
    if current:
        found.append(current)
    return [item for item in found if not item["bare"]]


def _git_dirs(project):
    """{worktree path: its private git dir} read from the common folder, without subprocesses;
    the main working folder falls back to the common dir. config.worktree lives in the private git dir."""
    common = os.path.abspath(project.common or "")
    root = os.path.join(common, "worktrees")
    out = {}
    try:
        names = os.listdir(root)
    except OSError:
        names = []
    for name in names:
        marker = os.path.join(root, name, "gitdir")
        try:
            with open(marker, "r", encoding="utf-8") as handle:
                target = handle.read().strip()
        except OSError:
            continue
        if target.endswith("/.git"):
            target = target[:-len("/.git")]
        elif target.endswith(".git"):
            target = target[:-len(".git")]
        out[os.path.normpath(target)] = os.path.join(root, name)
    return out


def _nested_excludes(path, all_paths):
    base = os.path.normpath(os.path.abspath(path))
    out = []
    for other in all_paths:
        target = os.path.normpath(os.path.abspath(other))
        if target != base and target.startswith(base + os.sep):
            out.append(":(exclude,literal)" + os.path.relpath(target, base).replace(os.sep, "/"))
    return out


def _parse_status(text):
    tokens, changed, index = text.split("\0"), [], 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if not token or len(token) < 3:
            continue
        status, rel = token[:2], token[3:]
        if rel:
            changed.append(rel)
        if "R" in status or "C" in status:
            index += 1
    return changed


def _facts(project, entry, all_paths, commit_times, repo_args, git_dir):
    """(row, note): the status of one working folder with its own filter settings; a failed question
    about them or a failed status leaves dirty None and gives a note, never a clean state."""
    path = entry["path"]
    note = None
    safe_ok, args = repo_args
    if git_dir and os.path.isfile(os.path.join(git_dir, "config.worktree")):
        safe_ok, args = gitrun.worktree_config(path)
    changed = None
    if os.path.isdir(path) and safe_ok:
        status = ["--no-optional-locks", "-C", path, "status", "--porcelain=v1", "-z", "-uall", "--", "."]
        status.extend(_nested_excludes(path, all_paths))
        try:
            result = gitrun.run_git(project.repo or project.common, args + status, timeout=5)
            changed = _parse_status(result.stdout) if result.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired):
            changed = None
        if changed is None:
            note = "the working state is not known, status failed: %s" % path
    moments = []
    stamp = commit_times.get(entry["sha"]) if entry["sha"] else None
    if stamp is not None:
        moments.append(float(stamp))
    for rel in (changed or [])[:200]:
        try:
            moments.append(os.lstat(os.path.join(path, rel)).st_mtime)
        except OSError:
            pass
    row = {"path": path, "branch": entry["branch"], "sha": entry["sha"],
           "movedAt": _iso(max(moments)) if moments else None,
           "dirty": None if (not safe_ok or changed is None) else bool(changed)}
    return row, note


def worktrees_with_notes(project, commit_times=None):
    """(rows, notes): every working folder with its working state, and what could not be read."""
    commit_times = commit_times or {}
    found = entries(project)
    all_paths = [entry["path"] for entry in found]
    git_dirs = _git_dirs(project)
    repo_args = gitrun.filter_config(project)
    out, notes = [], []
    with ThreadPoolExecutor(max_workers=max(1, min(8, len(found)))) as pool:
        futures = [pool.submit(_facts, project, entry, all_paths, commit_times, repo_args,
                               git_dirs.get(os.path.normpath(entry["path"]), project.common))
                   for entry in found]
        for future in futures:
            try:
                row, note = future.result()
            except Exception:
                row, note = {"path": "", "branch": None, "sha": None, "movedAt": None, "dirty": None}, None
            out.append(row)
            if note:
                notes.append(note)
    return out, notes


def worktrees(project, commit_times=None):
    return worktrees_with_notes(project, commit_times)[0]
