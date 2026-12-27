"""GitHub facts through gh GraphQL: repository, issues and pull requests."""
import datetime
import re
import urllib.parse

from .. import ghapi
from .. import project as pj

NAME, EVERY = "github", 300
_ISSUE_CONN = ("issues", "openIssues", "open_issues")
_CLOSED_ISSUES = ("closedIssues", "closed", "closed_issues", "recentlyClosed")
_OPEN_PRS = ("openPrs", "openPullRequests", "openPRs", "open_pull_requests")
_MERGED_PRS = ("mergedPrs", "mergedPullRequests", "mergedPRs", "merged", "merged_pull_requests")

def _remote(project):
    """Owner and name of the GitHub repository the remote points at; None when it points somewhere else."""
    names = pj.git(project, "remote", check=False).split()
    if not names: return None
    remote = "origin" if "origin" in names else names[0]
    # the address as it is written down: `git remote get-url` would give the one it is rewritten to
    lines = pj.git(project, "config", "--get", "remote.%s.url" % remote, check=False).strip().splitlines()
    if not lines: return None
    url = lines[0].strip()
    if "://" in url:
        parts = urllib.parse.urlsplit(url); host, path = (parts.hostname or "").lower(), parts.path.lstrip("/")
    elif ":" in url:
        left, path = url.split(":", 1); host = left.rsplit("@", 1)[-1].lower()
    else: return None
    if host != "github.com": return None
    path = path.strip("/")
    if path.endswith(".git"): path = path[:-4]
    bits = [part for part in path.split("/") if part]
    return {"owner": bits[0], "name": bits[1]} if len(bits) >= 2 else None

def detect(project, settings): return bool(_remote(project))

def _nodes(value):
    if isinstance(value, dict):
        if "nodes" in value: value = value["nodes"]
        elif "edges" in value: value = [edge.get("node") for edge in value["edges"] if isinstance(edge, dict)]
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []

def _conn(repo, *names): return next((_nodes(repo[name]) for name in names if name in repo and repo[name] is not None), [])

def _labels(node):
    raw = node.get("labels")
    if isinstance(raw, dict): raw = _nodes(raw) if "nodes" in raw or "edges" in raw else []
    out = []
    for item in raw or []:
        item = item.get("name") if isinstance(item, dict) else item
        if item: out.append(str(item))
    return out

def _blocked_nodes(raw):
    items = _nodes(raw) if isinstance(raw, dict) else raw if isinstance(raw, list) else []
    out = []
    for item in items:
        if isinstance(item, dict):
            state, n = str(item.get("state") or "").lower(), ghapi.number(item.get("number"))
            if n and (not state or state == "open"): out.append(n)
        else:
            n = ghapi.number(item)
            if n: out.append(n)
    return out

def _body_blocked(body):
    out = []
    for line in str(body or "").splitlines():
        if re.match(r"^\s*(?:[-*]\s*)?blocked\s+by\b", line, re.I): out.extend(int(x) for x in re.findall(r"#(\d+)", line))
    return out

def _dedup(values):
    out = []
    for value in values:
        if value not in out: out.append(value)
    return out

def _issue(node, repo_url, states):
    n = ghapi.number(node.get("number"))
    if not n: return None
    body = node.get("body") if node.get("body") is not None else node.get("excerpt") or ""
    excerpt = str(body)[:2000]
    reason_read = node.get("stateReason") or node.get("reason")
    parent_raw = node.get("parent")
    parent = ghapi.number(parent_raw.get("number")) if isinstance(parent_raw, dict) else ghapi.number(parent_raw)
    blocked = _blocked_nodes(node.get("blockedBy")) + _body_blocked(excerpt)
    blocked = [x for x in _dedup(blocked) if states.get(x, "open") != "closed"]
    return {"number": n, "title": str(node.get("title") or ""), "state": str(node.get("state") or "open").lower(),
            "reason": str(reason_read).lower() if reason_read else None, "labels": _labels(node),
            "createdAt": node.get("createdAt"), "updatedAt": node.get("updatedAt"), "closedAt": node.get("closedAt"),
            "parent": parent, "blockedBy": blocked, "excerpt": excerpt,
            "url": node.get("url") or "%s/issues/%d" % (repo_url, n)}

def _pr(node, repo_url):
    n = ghapi.number(node.get("number"))
    if not n: return None
    raw_state, merged_at = str(node.get("state") or "open").lower(), node.get("mergedAt")
    state = "merged" if merged_at or raw_state == "merged" else raw_state
    draft = node.get("isDraft") if node.get("isDraft") is not None else node.get("draft")
    branch = node.get("headRefName") or node.get("branch")
    if not branch and isinstance(node.get("headRef"), dict): branch = node["headRef"].get("name")
    merge = node.get("mergeSha")
    if not merge:
        commit = node.get("mergeCommit")
        merge = commit.get("oid") if isinstance(commit, dict) else commit
    refs = node.get("closingIssuesReferences")
    ref_nodes = refs if isinstance(refs, list) else _nodes(refs) if isinstance(refs, dict) else []
    closes = [ghapi.number(item.get("number") if isinstance(item, dict) else item) for item in ref_nodes]
    if not closes and isinstance(node.get("closes"), list): closes = [ghapi.number(item) for item in node.get("closes")]
    closes = [x for x in closes if x]
    if not closes:
        body = str(node.get("body") or "")
        closes = [int(x) for x in re.findall(r"(?i)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", body)]
    return {"number": n, "title": str(node.get("title") or ""), "state": state, "draft": bool(draft),
            "branch": branch, "closes": _dedup(closes), "createdAt": node.get("createdAt"),
            "updatedAt": node.get("updatedAt"), "mergedAt": merged_at, "mergeSha": merge or None,
            "url": node.get("url") or "%s/pull/%d" % (repo_url, n)}

def _part_numbers(settings):
    """The ticket numbers the record's parts name; the refresh hands them over, nothing is read from git here."""
    numbers = []
    for part in (settings.get("parts") if isinstance(settings, dict) else None) or []:
        if not isinstance(part, dict): continue
        values = list(part.get("tickets") or []) + [s.get("ticket") for s in part.get("steps") or [] if isinstance(s, dict)]
        for value in values:
            n = ghapi.number(value)
            if n and n not in numbers: numbers.append(n)
    return numbers

def _repo_of(payload):
    data = payload.get("data") if isinstance(payload, dict) else None
    return data.get("repository") if isinstance(data, dict) else payload.get("repository") if isinstance(payload, dict) else None

def collect(project, settings, before):
    """The facts, or a short reason why there are none: gh not logged in, rate limit, not found."""
    remote = _remote(project)
    if not remote: raise RuntimeError("remote is not github.com")
    try:
        return _collect(project, settings, remote)
    except pj.RunError as exc:
        raise RuntimeError(ghapi.short(exc.line)) from None
    except RuntimeError as exc:
        raise RuntimeError(ghapi.short(str(exc))) from None

def _collect(project, settings, remote):
    owner, name = remote["owner"], remote["name"]
    notes, flags = [], {"parent": True, "blockedBy": True}
    part_numbers = _part_numbers(settings)
    payload = ghapi.run_query(project, ghapi.first_query, {"owner": owner, "name": name}, flags, notes)
    repo = _repo_of(payload)
    if not isinstance(repo, dict): raise RuntimeError("gh graphql returned no repository")
    open_nodes = list(_conn(repo, *_ISSUE_CONN))
    issues_conn = next((repo[name] for name in _ISSUE_CONN if isinstance(repo.get(name), dict)), {})
    page = issues_conn.get("pageInfo") if isinstance(issues_conn, dict) else None
    cursor = page.get("endCursor") if isinstance(page, dict) else None
    seen_cursors, pages = set(), 0
    while isinstance(page, dict) and page.get("hasNextPage") and len(open_nodes) < 300 and pages < 20:
        if not cursor or cursor in seen_cursors: break
        seen_cursors.add(cursor); pages += 1
        extra = ghapi.run_query(project, ghapi.issues_page_query, {"owner": owner, "name": name, "after": cursor}, flags, notes)
        repo2 = _repo_of(extra)
        conn = next((repo2[name] for name in _ISSUE_CONN if isinstance(repo2, dict) and isinstance(repo2.get(name), dict)), {})
        open_nodes.extend(_nodes(conn))
        page = conn.get("pageInfo") if isinstance(conn, dict) else None
        cursor = page.get("endCursor") if isinstance(page, dict) else None
    open_nodes = open_nodes[:300]
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=30)
    raw_issues, states = {}, {}
    for node in open_nodes:
        n = ghapi.number(node.get("number"))
        if n and n not in raw_issues: raw_issues[n] = node; states[n] = str(node.get("state") or "open").lower()
    for node in _conn(repo, *_CLOSED_ISSUES):
        n = ghapi.number(node.get("number"))
        if not n: continue
        states.setdefault(n, str(node.get("state") or "closed").lower())
        if n in raw_issues: continue
        moment = ghapi.when(node.get("closedAt") or node.get("updatedAt"))
        if n in part_numbers or moment is None or moment >= cutoff: raw_issues[n] = node
    open_pr_nodes = _conn(repo, *_OPEN_PRS)
    merged_pr_nodes = _conn(repo, *_MERGED_PRS)
    all_prs = _conn(repo, "pullRequests", "pull_requests")
    if not open_pr_nodes:
        open_pr_nodes = [p for p in all_prs if str(p.get("state") or "OPEN").upper() == "OPEN" and not p.get("mergedAt")]
    if not merged_pr_nodes:
        merged_pr_nodes = [p for p in all_prs if str(p.get("state") or "").upper() == "MERGED" or p.get("mergedAt")]
    pr_numbers = {n for n in (ghapi.number(node.get("number")) for node in open_pr_nodes + merged_pr_nodes) if n}
    missing = [n for n in part_numbers if n not in raw_issues and n not in pr_numbers]
    part_pr_nodes = []
    if missing:
        second = ghapi.run_query(project, lambda f: ghapi.missing_query(missing, f),
                                  {"owner": owner, "name": name}, flags, notes, allow_missing=True)
        repo3 = _repo_of(second)
        if isinstance(repo3, dict):
            for key, value in repo3.items():
                values = _nodes(value) if isinstance(value, dict) and ("nodes" in value or "edges" in value) else [value] if isinstance(value, dict) else []
                for node in values:
                    n = ghapi.number(node.get("number")) if isinstance(node, dict) else None
                    if not n: continue
                    is_pr = key.startswith("p") or any(name in node for name in ("headRefName", "mergeCommit", "isDraft", "mergedAt"))
                    if is_pr: part_pr_nodes.append(node)
                    elif n not in raw_issues:
                        raw_issues[n] = node; states[n] = str(node.get("state") or "open").lower()
    repo_url = repo.get("url") or "https://github.com/%s/%s" % (owner, name)
    issues = [entry for entry in (_issue(node, repo_url, states) for node in raw_issues.values()) if entry]
    prs, seen_pr = [], set()
    for node in open_pr_nodes:
        pr = _pr(node, repo_url)
        if pr and pr["number"] not in seen_pr: prs.append(pr); seen_pr.add(pr["number"])
    for node in merged_pr_nodes:
        pr = _pr(node, repo_url)
        if not pr or pr["number"] in seen_pr: continue
        moment = ghapi.when(pr.get("mergedAt") or node.get("updatedAt"))
        if moment is not None and moment < cutoff: continue
        if pr["state"] == "merged": prs.append(pr); seen_pr.add(pr["number"])
    for node in part_pr_nodes:
        pr = _pr(node, repo_url)
        if pr and pr["number"] not in seen_pr: prs.append(pr); seen_pr.add(pr["number"])
    visibility = repo.get("visibility")
    if isinstance(repo.get("private"), bool): private = repo["private"]
    elif visibility is not None: private = str(visibility).lower() != "public"
    else: private = None
    facts = {"repo": repo.get("nameWithOwner") or "%s/%s" % (owner, name), "private": private,
             "url": repo_url, "issues": issues, "prs": prs}
    if notes: facts["note"] = "; ".join(notes)
    return facts
