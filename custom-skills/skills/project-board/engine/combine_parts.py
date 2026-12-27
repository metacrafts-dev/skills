"""Parts of a project: states, steps, bugs, conflicts and links (guides/design.md, sections 5 and 6). Pure."""

import re
from datetime import datetime, timedelta, timezone

TICKET = re.compile(r"^#?(\d+)$")
PLAN = re.compile(r"^([^:]+):(.+)@([0-9a-fA-F]{4,40})$")
STANDALONE = r"(^|[/t-])%d([-_]|$)"
NAMED = r"#%d\b|\b%d\b"
ACTIVE = ("tested", "in review", "building", "merged")
OLD = datetime.min.replace(tzinfo=timezone.utc)

def when(text):
    """ISO text -> a datetime that can be compared; anything unreadable -> None."""
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)

def newest(*texts):
    """The newest of several ISO texts, as it was written; None when there is none."""
    best, best_at = None, None
    for text in texts:
        moment = when(text)
        if moment and (best_at is None or moment > best_at):
            best, best_at = text, moment
    return best

def newest_first(rows, key="at"):
    """Rows newest first; rows without a time stay last, in their own order."""
    return sorted(rows, key=lambda row: -(when(row.get(key)) or OLD).timestamp())

def age(text, now):
    """Minutes since a time; None when the time or now is unknown."""
    moment = when(text)
    return (now - moment).total_seconds() / 60 if moment and now else None

def fresh(text, now, minutes):
    """Is this time within the last minutes, or still to come? A time nobody knows is not."""
    minutes_ago = age(text, now)
    return minutes_ago is not None and minutes_ago <= minutes

def latest(items, key="at"):
    """The item with the newest time; None when no item has one."""
    at = newest(*[item.get(key) for item in items])
    return next((item for item in items if item.get(key) == at), None) if at else None

def cut(text, limit=90):
    """Plain text on one line, cut at a limit on a word boundary."""
    flat = " ".join(str(text if text is not None else "").split())
    if len(flat) <= limit:
        return flat
    return (flat[:limit - 1].rsplit(" ", 1)[0].rstrip(",;:.") or flat[:limit - 1]) + "…"

def base(path):
    """The file name of a path."""
    return str(path or "").rsplit("/", 1)[-1]

def number(value):
    """12, "12" and "#12" -> 12; anything else -> None."""
    if isinstance(value, bool) or value is None:
        return None
    found = TICKET.match(str(value).strip())
    return int(found.group(1)) if found and int(found.group(1)) > 0 else None

def seq(value):
    """A list out of whatever the record or the facts hold."""
    return list(value) if isinstance(value, (list, tuple)) else []

def listing(value):
    """The dicts of a list; anything else -> nothing."""
    return [item for item in seq(value) if isinstance(item, dict)]

def whole(value):
    """A count out of whatever the facts hold."""
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else 0

def part_numbers(part):
    """The ticket numbers of a part: its tickets and the tickets of its steps."""
    found = []
    for value in seq(part.get("tickets")) + [step.get("ticket") for step in listing(part.get("steps"))]:
        n = number(value)
        if n and n not in found:
            found.append(n)
    return found

def claims(parts, prs):
    """Who owns what: {ticket number: part id}, {branch name: part id} and the clashes between parts."""
    tickets, branches, clashes = {}, {}, []
    for part in parts:
        pid = part.get("id")
        for n in part_numbers(part):
            if n not in tickets:
                tickets[n] = pid
            elif tickets[n] != pid:
                clashes.append((n, tickets[n], pid))
        for name in seq(part.get("branches")):
            branches.setdefault(str(name), pid)
    for pr in prs:
        head = str(pr.get("branch") or "")
        owner = next((tickets[n] for n in map(number, seq(pr.get("closes"))) if n in tickets), None)
        if head and owner:
            branches.setdefault(head, owner)
    return tickets, branches, clashes

def branch_part(name, ctx):
    """The part a branch belongs to: a branch of the record first, then a ticket number standing alone."""
    name = str(name or "")
    if name in ctx["branches"]:
        return ctx["branches"][name]
    for n, pid in ctx["tickets"].items():
        if re.search(STANDALONE % n, name):
            return pid
    return None

def part_prs(part, ctx):
    """The pull requests of a part: on one of its branches, or closing one of its tickets."""
    pid, mine = part.get("id"), set(part_numbers(part))
    return [pr for pr in ctx["prs"]
            if ({n for n in map(number, seq(pr.get("closes"))) if n} & mine)
            or (pid and branch_part(pr.get("branch"), ctx) == pid)]

def on_branch(part, ctx, items, key):
    """The items (branches, worktrees) whose branch belongs to a part."""
    pid = part.get("id")
    return [item for item in items if pid and branch_part(item.get(key), ctx) == pid]

def part_issues(part, ctx):
    """The issues that are the tickets of a part."""
    mine = set(part_numbers(part))
    return [i for i in ctx["issues"].values() if number(i.get("number")) in mine]

def closed_as_completed(n, ctx):
    """Is ticket n an issue closed as completed? A ticket nobody knows, or a pull request, is not."""
    issue = ctx["issues"].get(n)
    return bool(issue) and str(issue.get("state") or "").lower() == "closed" and str(issue.get("reason") or "").lower() == "completed"

def finished(part, ctx):
    """Rule 2 without the pull requests: every ticket closed as completed, or every step done."""
    nums, steps = part_numbers(part), listing(part.get("steps"))
    if nums and all(closed_as_completed(n, ctx) for n in nums):
        return True
    return bool(steps) and all(step.get("done") for step in steps)

def steps_of(part):
    """The steps of a part as the page shows them: the first open one is the one going on now."""
    out, going = [], True
    for step in listing(part.get("steps")):
        state = "done" if step.get("done") else "now" if going else "next"
        going = going and state == "done"
        out.append({"name": step.get("name"), "state": state})
    return out

def state_of(part, ctx):
    """(state, note, evidence, at) by the rules of section 6: the first rule that fits wins."""
    prs = part_prs(part, ctx)
    opened = [p for p in prs if str(p.get("state") or "").lower() == "open"]
    merged = [p for p in prs if str(p.get("state") or "").lower() == "merged" or p.get("mergedAt")]
    branches = on_branch(part, ctx, ctx["git_branches"], "name")
    steps = listing(part.get("steps"))
    written = str(part.get("state") or "idea")
    if finished(part, ctx) and not opened:
        at = newest(*([p.get("mergedAt") for p in merged] + [i.get("closedAt") for i in part_issues(part, ctx)]
                     + [s.get("done") for s in steps]))
        tag = min([t for t in ctx["tags"] if at and when(t.get("at")) and when(t["at"]) >= when(at)],
                  key=lambda t: (when(t["at"]), str(t.get("name"))), default=None)
        if tag:
            return "released", "in version %s" % tag.get("name"), "tag %s contains the merge" % tag.get("name"), tag.get("at")
        why = "every step is done" if steps and all(s.get("done") for s in steps) else "every ticket is closed as completed"
        return "completed", None, why, at
    heads = {str(b.get("sha")): b for b in branches if b.get("sha")}
    run = latest([r for r in ctx["runs"] if r.get("ok") is True and str(r.get("commit")) in heads])
    if run:
        head = heads[str(run.get("commit"))]
        return "tested", None, "a test run passed on the head commit of branch %s" % head.get("name"), run.get("at")
    ready = latest([p for p in opened if not p.get("draft")], "updatedAt")
    if ready:
        return "in review", None, "pull request #%s is open for review" % ready.get("number"), ready.get("updatedAt")
    draft = latest([p for p in opened if p.get("draft")], "updatedAt")
    if draft:
        return "building", None, "pull request #%s is a draft" % draft.get("number"), draft.get("updatedAt")
    ahead = latest([b for b in branches if whole(b.get("ahead")) > 0])
    if ahead:
        return "building", None, "branch %s is ahead by %d commits" % (ahead.get("name"), whole(ahead.get("ahead"))), ahead.get("at")
    dirty = latest([t for t in on_branch(part, ctx, ctx["worktrees"], "branch")
                    if t.get("dirty") and fresh(t.get("movedAt"), ctx["now"], 14 * 24 * 60)], "movedAt")
    if dirty:
        return "building", None, "a worktree with changes moved within 14 days", dirty.get("movedAt")
    if merged and not finished(part, ctx):
        pr = latest(merged, "mergedAt")
        return "merged", "partly merged", "pull request #%s is merged and work is left" % pr.get("number"), pr.get("mergedAt")
    return written, None, "the record says %s" % written, part.get("at")

def ticket_link(n, ctx):
    """{label, url} of a ticket number; None when there is no number."""
    if not n:
        return None
    issue, pr = ctx["issues"].get(n), ctx["pr_numbers"].get(n)
    known = issue or pr
    label = "#%d" % n + (" " + cut(known.get("title"), 60) if known and known.get("title") else "")
    url = known.get("url") if known else None
    if not url and ctx["repo"]:
        url = "%s/%s/%d" % (ctx["repo"], "pull" if pr else "issues", n)
    return {"label": label, "url": url}

def ref_link(text, ctx):
    """'#12' or '<ref>:<path>@<blob>' (also as a dict) -> {label, url}; None for anything else."""
    if isinstance(text, dict):
        if text.get("label") or text.get("url"):
            return {"label": text.get("label"), "url": text.get("url")}
        n, plan = number(text.get("number") or text.get("ticket")), None
        if not n and text.get("ref") and text.get("path"):
            plan = (str(text["ref"]), str(text["path"]))
    else:
        n, found = number(text), PLAN.match(str(text or ""))
        plan = found.groups()[:2] if found else None
    if n:
        return ticket_link(n, ctx)
    if not plan:
        return None
    return {"label": base(plan[1]), "url": "%s/blob/%s/%s" % (ctx["repo"], plan[0], plan[1]) if ctx["repo"] else None}

def bug_of(part, ctx):
    """The bug of a part: the one in the record, else an open issue labelled bug that names one of its tickets."""
    noted = part.get("bug")
    if isinstance(noted, dict) and noted.get("what"):
        link = ticket_link(number(noted.get("ticket")), ctx) or {}
        return {"what": noted.get("what"), "since": noted.get("since"), "label": link.get("label"), "url": link.get("url")}
    mine = part_numbers(part)
    hits = []
    for issue in ctx["issues"].values():
        labels = [str(label).lower() for label in seq(issue.get("labels"))]
        excerpt = str(issue.get("excerpt") or "")
        if (str(issue.get("state") or "").lower() == "open" and any("bug" in label for label in labels)
                and (number(issue.get("parent")) in mine or any(re.search(NAMED % (n, n), excerpt) for n in mine))):
            hits.append(issue)
    issue = latest(hits, "createdAt")
    if not issue:
        return None
    link = ticket_link(number(issue.get("number")), ctx) or {}
    return {"what": issue.get("title"), "since": issue.get("createdAt"), "label": link.get("label"), "url": link.get("url")}

def conflict_of(part, state, ctx):
    """Where the record and the facts disagree about a part (section 6)."""
    written = str(part.get("state") or "")
    if written in ("idea", "researched", "planned") and state in ACTIVE:
        return "the record says %s, the script finds %s" % (written, state)
    if state == "merged":
        for n in part_numbers(part):
            for ticket in (ctx["issues"].get(n), ctx["pr_numbers"].get(n)):
                if ticket and str(ticket.get("state") or "").lower() == "open":
                    return "merged, but ticket #%d is still open" % n
    plan = PLAN.match(str(part.get("plan") or ""))
    if plan:
        ref, path, blob = plan.groups()
        for doc in ctx["docs"]:
            if (str(doc.get("ref") or "") == ref and str(doc.get("path") or "") == path
                    and doc.get("blob") and str(doc.get("blob")) != blob):
                return "the plan %s is not the one that was confirmed" % base(path)
    return None

def links_of(part, ctx):
    """The links of a part: its plan, its tickets and its pull requests."""
    out = [link for link in [ref_link(part.get("plan"), ctx)] if link]
    out += [ticket_link(n, ctx) for n in part_numbers(part)]
    for pr in part_prs(part, ctx):
        n = number(pr.get("number"))
        if n and n not in part_numbers(part):
            url = pr.get("url") or ("%s/pull/%d" % (ctx["repo"], n) if ctx["repo"] else None)
            out.append({"label": "pull request #%d" % n, "url": url})
    return out

def part_row(part, ctx):
    """One row of page-data.md `parts`, with the time of its evidence for the snapshot."""
    state, note, evidence, at = state_of(part, ctx)
    branches, prs, issues = on_branch(part, ctx, ctx["git_branches"], "name"), part_prs(part, ctx), part_issues(part, ctx)
    steps = listing(part.get("steps"))
    moved = newest(*([b.get("at") for b in branches] + [t.get("movedAt") for t in on_branch(part, ctx, ctx["worktrees"], "branch")]
                    + [s.get("done") for s in steps] + [part.get("at"), at]
                    + [i.get(k) for i in issues for k in ("updatedAt", "closedAt")]
                    + [p.get(k) for p in prs for k in ("updatedAt", "mergedAt")]))
    heads = {str(b.get("sha")) for b in branches if b.get("sha")}
    run = latest([r for r in ctx["runs"] if str(r.get("commit")) in heads])
    return {
        "id": part.get("id"), "name": part.get("name") or part.get("id"), "lane": part.get("lane"),
        "after": [str(a) for a in seq(part.get("after")) if str(a) in ctx["part_ids"]],
        "goal": part.get("goal"), "state": state, "stateNote": note,
        "steps": steps_of(part), "bug": bug_of(part, ctx), "conflict": conflict_of(part, state, ctx),
        "evidence": evidence, "moved": moved,
        "tests": None if not run else "passed" if run.get("ok") is True else "failed" if run.get("ok") is False else "unknown",
        "links": links_of(part, ctx), "evidenceAt": at,
    }
