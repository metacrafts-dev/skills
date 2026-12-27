"""Git facts: branches, worktrees, tags and recent activity."""
import datetime, hashlib, os, re, subprocess, time
from .. import project as pj, safe

NAME, EVERY, FETCH_EVERY = "git", 120, 300
_PREFIX = "refs/project-board/heads/"


def _iso(seconds):
    return datetime.datetime.fromtimestamp(float(seconds)).astimezone().replace(microsecond=0).isoformat()


def _int(text, default=0):
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return default


def _count(text):
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return None


def _clean(text):
    text = safe.no_login(" ".join(str(text or "").split()))
    cleaned, _hits = safe.clean(text)
    return (cleaned if isinstance(cleaned, str) else text)[:240]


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
    return (_count(parts[1]), _count(parts[0])) if len(parts) >= 2 else (None, None)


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
            ahead = _count(pair[0]) if len(pair) > 0 else None
            behind = _count(pair[1]) if len(pair) > 1 else None
            rows.append({"name": parts[0], "sha": parts[1], "at": _iso(_int(parts[2])), "ahead": ahead, "behind": behind,
                         "_ts": _int(parts[2])})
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
    return _count(out)


def _remote_digest(remote):
    text = "\n".join("%s %s" % (name, remote[name]["sha"]) for name in sorted(remote))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _unpushed_cache(project):
    return os.path.join(project.state_dir, ".git-unpushed.json")


def _branches(project, main, main_exists, modern, rows=None):
    remote = _remote_rows(project)
    digest = _remote_digest(remote)
    cache = pj.read_json(_unpushed_cache(project), None)
    if not isinstance(cache, dict) or cache.get("remote") != digest or cache.get("v") != 2:
        cache = {"v": 2, "remote": digest, "counts": {}}
    counts = cache.get("counts") if isinstance(cache.get("counts"), dict) else {}
    if rows is None:
        rows = _local_rows(project, main, main_exists, modern)
    seen, dirty = set(), False
    for row in rows:
        seen.add(row["name"])
        row["remote"] = row["name"] in remote
        sha = row["sha"]
        if sha in counts and isinstance(counts.get(sha), int) and not isinstance(counts.get(sha), bool):
            row["unpushed"] = counts[sha]
        else:
            value = _unpushed(project, sha)
            row["unpushed"] = value
            if isinstance(value, int) and not isinstance(value, bool):
                counts[sha] = value
                dirty = True
        row.pop("_ts", None)
    for name, info in remote.items():
        if name in seen:
            continue
        ahead, behind = _left_right(project, main, info["sha"]) if main_exists else (0, 0)
        rows.append({"name": name, "sha": info["sha"], "at": _iso(info["ts"]), "ahead": ahead, "behind": behind,
                     "remote": True, "unpushed": 0})
    if dirty:
        try:
            os.makedirs(project.state_dir, mode=0o700, exist_ok=True)
            pj.write_json(_unpushed_cache(project), {"v": 2, "remote": digest, "counts": counts})
        except OSError:
            pass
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
    return _count(pj.git(project, "rev-list", "--count", *args, check=False))


from . import git_trees


def _worktrees(project, commit_times=None):
    return git_trees.worktrees(project, commit_times)


def collect(project, settings, before):
    note = _fetch(project)
    raw_main = _main_ref(project, settings)
    main = resolve_ref(project, raw_main)
    main_exists = _ref_exists(project, main)
    main_sha = pj.git(project, "rev-parse", "--verify", "--quiet", main, check=False) if main_exists else None
    modern = _modern(project)
    local = _local_rows(project, main, main_exists, modern)
    commit_times = {row["sha"]: row.get("_ts") for row in local if row.get("_ts") is not None}
    branches = _branches(project, main, main_exists, modern, local)
    commits = _rev_count(project, "--all", "--since=24.hours")
    merges = _rev_count(project, "--all", "--merges", "--since=24.hours")
    unknown = any(row.get(key) is None for row in branches for key in ("unpushed", "ahead", "behind"))
    unknown = unknown or commits is None or merges is None
    facts = {
        "mainRef": raw_main, "mainSha": main_sha or None,
        "branches": branches,
        "worktrees": _worktrees(project, commit_times), "tags": _tags(project),
        "commits24h": commits, "merges24h": merges,
    }
    notes = [item for item in (note, "some counts are not known" if unknown else None) if item]
    if notes:
        facts["note"] = "; ".join(notes)
    return facts
