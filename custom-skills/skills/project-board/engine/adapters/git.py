"""Git facts: branches, worktrees, tags and recent activity."""
import datetime, os, re, subprocess, time
from concurrent.futures import ThreadPoolExecutor
from .. import project as pj

NAME, EVERY, FETCH_EVERY = "git", 120, 300
_PREFIX = "refs/project-board/heads/"


def _iso(seconds):
    return datetime.datetime.fromtimestamp(float(seconds)).astimezone().replace(microsecond=0).isoformat()


def _int(text, default=0):
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return default


def _clean(text):
    text = " ".join(str(text or "").split())
    return re.sub(r"://[^/@\s]+@", "://", text)[:240]


def detect(project, settings):
    return bool(project.common and pj.git(project, "rev-parse", "--git-dir", check=False))


def _stamp_path(project):
    return os.path.join(project.state_dir, ".git-fetch-at")


def _fetch_due(project):
    try:
        with open(_stamp_path(project), "r", encoding="utf-8") as handle:
            last = float(handle.read().strip())
    except (OSError, ValueError):
        return True
    return time.time() - last >= FETCH_EVERY


def _mark_fetch(project):
    try:
        os.makedirs(project.state_dir, mode=0o700, exist_ok=True)
        with open(_stamp_path(project), "w", encoding="utf-8") as handle:
            handle.write(str(time.time()))
    except OSError:
        pass


def _fetch(project):
    names = pj.git(project, "remote", check=False).split()
    if not names or not _fetch_due(project):
        return None
    remote = "origin" if "origin" in names else names[0]
    note = None
    try:
        pj.git(project, "fetch", "--no-write-fetch-head", "--no-tags", "--refmap=", "--prune",
                    remote, "+refs/heads/*:refs/project-board/heads/*", timeout=20)
    except (pj.GitError, subprocess.TimeoutExpired, OSError) as exc:
        note = "fetch failed: " + (_clean(exc) or "unknown error")
    _mark_fetch(project)
    return note


def _ref_exists(project, ref):
    return bool(pj.git(project, "rev-parse", "--verify", "--quiet", ref, check=False))


def resolve_ref(project, ref):
    """origin/<name> reads refs/project-board/heads/<name> when that exists."""
    if not isinstance(ref, str) or not ref:
        return ref
    if ref.startswith("origin/"):
        candidate = _PREFIX + ref[len("origin/"):]
        if _ref_exists(project, candidate):
            return candidate
    return ref


def resolve_read_refs(project, refs):
    out = []
    for entry in refs or []:
        if isinstance(entry, dict):
            copy = dict(entry)
            if "ref" in copy:
                copy["ref"] = resolve_ref(project, copy["ref"])
            out.append(copy)
        else:
            out.append(resolve_ref(project, entry))
    return out


def _main_ref(project, settings):
    if isinstance(settings, dict):
        for holder in (settings, settings.get("board")):
            raw = holder.get("mainRef") if isinstance(holder, dict) else None
            if isinstance(raw, str) and raw.strip():
                return raw.strip()
    for candidate in ("origin/main", "main", "origin/master", "master", "origin/dev", "dev", "origin/develop", "develop"):
        if _ref_exists(project, resolve_ref(project, candidate)):
            return candidate
    return "main"


def _modern(project):
    match = re.search(r"(\d+)\.(\d+)", pj.git(project, "--version", check=False))
    return bool(match and (int(match.group(1)), int(match.group(2))) >= (2, 41))


def _left_right(project, main, sha):
    parts = pj.git(project, "rev-list", "--left-right", "--count", main + "..." + sha, check=False).split()
    return (_int(parts[1]), _int(parts[0])) if len(parts) >= 2 else (0, 0)


def _local_rows(project, main, main_exists, modern):
    if modern and main_exists:
        fmt = "%(refname:short)%09%(objectname)%09%(committerdate:unix)%09%(ahead-behind:" + main + ")"
        out = pj.git(project, "for-each-ref", "--format=" + fmt, "refs/heads", check=False)
        rows = []
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) < 4:
                continue
            pair = parts[3].split()
            ahead = _int(pair[0]) if len(pair) > 0 else 0
            behind = _int(pair[1]) if len(pair) > 1 else 0
            rows.append({"name": parts[0], "sha": parts[1], "at": _iso(_int(parts[2])), "ahead": ahead, "behind": behind})
        return rows
    fmt = "%(refname:short)%09%(objectname)%09%(committerdate:unix)"
    out = pj.git(project, "for-each-ref", "--format=" + fmt, "refs/heads", check=False)
    rows = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        rows.append({"name": parts[0], "sha": parts[1], "at": _iso(_int(parts[2])), "ahead": 0, "behind": 0,
                     "_ts": _int(parts[2])})
    rows.sort(key=lambda row: row["_ts"], reverse=True)
    for row in rows[:60]:
        row["ahead"], row["behind"] = _left_right(project, main, row["sha"]) if main_exists else (0, 0)
    for row in rows:
        row.pop("_ts", None)
    return rows


def _remote_rows(project):
    fmt = "%(refname)%09%(objectname)%09%(committerdate:unix)"
    out = pj.git(project, "for-each-ref", "--format=" + fmt, _PREFIX.rstrip("/"), check=False)
    rows = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[0].startswith(_PREFIX):
            rows[parts[0][len(_PREFIX):]] = {"sha": parts[1], "ts": _int(parts[2])}
    return rows


def _unpushed(project, sha):
    out = pj.git(project, "rev-list", "--count", sha, "--not", "--glob=refs/project-board/heads/*", check=False)
    return _int(out, 0)


def _branches(project, main, main_exists, modern):
    remote = _remote_rows(project)
    rows = _local_rows(project, main, main_exists, modern)
    seen = set()
    for row in rows:
        seen.add(row["name"])
        row["remote"] = row["name"] in remote
        row["unpushed"] = _unpushed(project, row["sha"])
    for name, info in remote.items():
        if name in seen:
            continue
        ahead, behind = _left_right(project, main, info["sha"]) if main_exists else (0, 0)
        rows.append({"name": name, "sha": info["sha"], "at": _iso(info["ts"]), "ahead": ahead, "behind": behind,
                     "remote": True, "unpushed": 0})
    rows.sort(key=lambda row: row["name"])
    return rows


def _tags(project):
    fmt = "%(refname:short)%09%(objectname)%09%(*objectname)%09%(creatordate:unix)"
    out = pj.git(project, "for-each-ref", "--format=" + fmt, "refs/tags", check=False)
    rows = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 4:
            rows.append({"name": parts[0], "sha": parts[2] or parts[1], "at": _iso(_int(parts[3]))})
    return rows


def _rev_count(project, *args):
    return _int(pj.git(project, "rev-list", "--count", *args, check=False), 0)


def _worktree_entries(project):
    out = pj.git(project, "worktree", "list", "--porcelain")
    entries, current = [], None
    for line in out.splitlines():
        if line.startswith("worktree "):
            if current:
                entries.append(current)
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
        entries.append(current)
    return [entry for entry in entries if not entry["bare"]]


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


def _worktree_facts(project, entry, all_paths):
    path = entry["path"]
    changed = []
    if os.path.isdir(path):
        args = ["--no-optional-locks", "-C", path, "status", "--porcelain=v1", "-z", "-uall", "--", "."]
        args.extend(_nested_excludes(path, all_paths))
        try:
            changed = _parse_status(pj.git(project, *args, timeout=5, check=False))
        except (pj.GitError, subprocess.TimeoutExpired, OSError):
            changed = []
    times = []
    if entry["sha"]:
        stamp = pj.git(project, "-C", path, "show", "-s", "--format=%ct", entry["sha"], check=False, timeout=5)
        if stamp.strip():
            times.append(float(_int(stamp, 0)))
    for rel in changed[:200]:
        try:
            times.append(os.lstat(os.path.join(path, rel)).st_mtime)
        except OSError:
            pass
    return {"path": path, "branch": entry["branch"], "sha": entry["sha"],
            "movedAt": _iso(max(times)) if times else None, "dirty": bool(changed)}


def _worktrees(project):
    entries = _worktree_entries(project)
    all_paths = [entry["path"] for entry in entries]
    with ThreadPoolExecutor(max_workers=max(1, min(8, len(entries)))) as pool:
        futures = [pool.submit(_worktree_facts, project, entry, all_paths) for entry in entries]
        out = []
        for future in futures:
            try:
                out.append(future.result())
            except Exception:
                out.append({"path": "", "branch": None, "sha": None, "movedAt": None, "dirty": False})
    return out


def collect(project, settings, before):
    note = _fetch(project)
    raw_main = _main_ref(project, settings)
    main = resolve_ref(project, raw_main)
    main_exists = _ref_exists(project, main)
    main_sha = pj.git(project, "rev-parse", "--verify", "--quiet", main, check=False) if main_exists else None
    facts = {
        "mainRef": raw_main, "mainSha": main_sha or None,
        "branches": _branches(project, main, main_exists, _modern(project)),
        "worktrees": _worktrees(project), "tags": _tags(project),
        "commits24h": _rev_count(project, "--all", "--since=24.hours"),
        "merges24h": _rev_count(project, "--all", "--merges", "--since=24.hours"),
    }
    if note:
        facts["note"] = note
    return facts
