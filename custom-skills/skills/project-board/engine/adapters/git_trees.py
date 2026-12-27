"""Worktree facts of the git adapter: one status call per worktree, commit times from the caller."""
import datetime, os, subprocess
from concurrent.futures import ThreadPoolExecutor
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


def _facts(project, entry, all_paths, commit_times, status_args, unsafe):
    path = entry["path"]
    changed = []
    if os.path.isdir(path) and not unsafe:
        args = list(status_args) + ["--no-optional-locks", "-C", path, "status", "--porcelain=v1", "-z", "-uall", "--", "."]
        args.extend(_nested_excludes(path, all_paths))
        try:
            changed = _parse_status(pj.git(project, *args, timeout=5, check=False))
        except (pj.GitError, subprocess.TimeoutExpired, OSError):
            changed = []
    moments = []
    stamp = commit_times.get(entry["sha"]) if entry["sha"] else None
    if stamp is not None:
        moments.append(float(stamp))
    for rel in changed[:200]:
        try:
            moments.append(os.lstat(os.path.join(path, rel)).st_mtime)
        except OSError:
            pass
    return {"path": path, "branch": entry["branch"], "sha": entry["sha"],
            "movedAt": _iso(max(moments)) if moments else None, "dirty": None if unsafe else bool(changed)}


def worktrees(project, commit_times=None):
    commit_times = commit_times or {}
    found = entries(project)
    all_paths = [entry["path"] for entry in found]
    from .. import gitrun
    safe, status_args = gitrun.filter_config(project)
    with ThreadPoolExecutor(max_workers=max(1, min(8, len(found)))) as pool:
        futures = [pool.submit(_facts, project, entry, all_paths, commit_times, status_args, not safe) for entry in found]
        out = []
        for future in futures:
            try:
                out.append(future.result())
            except Exception:
                out.append({"path": "", "branch": None, "sha": None, "movedAt": None, "dirty": None})
    return out
