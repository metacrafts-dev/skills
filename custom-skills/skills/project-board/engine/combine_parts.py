"""Parts of a project: states, steps, bugs, conflicts and links (guides/design.md, sections 5 and 6). Pure."""

import re

try:
    from engine import combine_architecture as A, combine_base as B, safe
except ImportError:  # the engine started from inside its own folder
    import combine_architecture as A, combine_base as B, safe

# the helpers every rule uses; other modules reach them through this one, as P.when, P.number and so on
when, newest, newest_first, age, fresh, latest = B.when, B.newest, B.newest_first, B.age, B.fresh, B.latest
cut, base, number, seq, listing, whole, OLD, run_head, blob_url = B.cut, B.base, B.number, B.seq, B.listing, B.whole, B.OLD, B.run_head, B.blob_url

PLAN = re.compile(r"^([^:]+):(.+)@([0-9a-fA-F]{4,40})$")
STANDALONE = r"(^|[/t-])%d([-_]|$)"
NAMED = r"#%d\b|\b%d\b"
ACTIVE = ("tested", "in review", "building", "merged")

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

def steps_of(part, ctx):
    """The steps of a part as the page shows them: the first open one is the one going on now."""
    out, going = [], True
    for step in listing(part.get("steps")):
        state = "done" if step.get("done") else "now" if going else "next"
        going = going and state == "done"
        out.append({"name": step.get("name"), "state": state, "counted": A.step_counts(step, ctx)})
    return out

def state_of(part, ctx):
    """(state, note, evidence, at) by the rules of section 6: the first rule that fits wins."""
    prs = part_prs(part, ctx)
    opened = [p for p in prs if str(p.get("state") or "").lower() == "open"]
    merged = [p for p in prs if str(p.get("state") or "").lower() == "merged" or p.get("mergedAt")]
    branches = on_branch(part, ctx, ctx["git_branches"], "name")
    trees = on_branch(part, ctx, ctx["worktrees"], "branch")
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
    test_runs = []
    for row in ctx["runs"]:
        if row.get("ok") is not True:
            continue
        head = run_head(row.get("commit"), ctx)
        if head is not None and (head in branches or head in trees):
            test_runs.append(row)
    run = latest(test_runs)
    if run:
        head = run_head(run.get("commit"), ctx)
        name = head.get("name") or head.get("branch")
        return "tested", None, "a test run passed on the head commit of branch %s" % name, run.get("at")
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

def cycles(parts):
    """The groups of parts that wait for each other, directly or through others; each group sorted, [] when there is none."""
    ids = {p.get("id") for p in parts if p.get("id")}
    edges = {p.get("id"): [str(a) for a in seq(p.get("after")) if str(a) in ids] for p in parts if p.get("id")}
    count, index, low, stack, on, out = 0, {}, {}, [], set(), []
    for start in sorted(edges):
        if start in index:
            continue
        work = [(start, 0)]
        while work:
            pid, position = work[-1]
            if position == 0:
                index[pid] = low[pid] = count
                count += 1
                stack.append(pid)
                on.add(pid)
            deeper = False
            for i in range(position, len(edges[pid])):
                other = edges[pid][i]
                if other not in index:
                    work[-1] = (pid, i + 1)
                    work.append((other, 0))
                    deeper = True
                    break
                if other in on:
                    low[pid] = min(low[pid], index[other])
            if deeper:
                continue
            if low[pid] == index[pid]:
                group = []
                while True:
                    member = stack.pop()
                    on.discard(member)
                    group.append(member)
                    if member == pid:
                        break
                if len(group) > 1 or pid in edges[pid]:
                    out.append(sorted(group))
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[pid])
    return out


def ticket_link(n, ctx):
    """{label, url} of a ticket number; None when there is no number."""
    if not n:
        return None
    issue, pr = ctx["issues"].get(n), ctx["pr_numbers"].get(n)
    known = issue or pr
    label = "#%d" % n + (" " + cut(known.get("title"), 60) if known and known.get("title") else "")
    url = safe.no_login(known.get("url")) if known and known.get("url") else None
    if not url and ctx["repo"]:
        url = "%s/%s/%d" % (ctx["repo"], "pull" if pr else "issues", n)
    return {"label": label, "url": url}

def ref_link(text, ctx):
    """'#12' or '<ref>:<path>@<blob>' (also as a dict) -> {label, url}; None for anything else."""
    if isinstance(text, dict):
        if text.get("label") or text.get("url"):
            return {"label": text.get("label"), "url": safe.no_login(text.get("url"))}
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
    return {"label": base(plan[1]), "url": blob_url(ctx["repo"], plan[0], plan[1]) if ctx["repo"] else None}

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
            # the plan names the first digits of the blob it was confirmed with; the facts carry the whole blob
            if (str(doc.get("ref") or "") == ref and str(doc.get("path") or "") == path
                    and doc.get("blob") and not str(doc.get("blob")).lower().startswith(blob.lower())):
                return "the plan %s is not the one that was confirmed" % base(path)
    return None

def links_of(part, ctx):
    """The links of a part: its plan, its tickets and its pull requests."""
    out = [link for link in [ref_link(part.get("plan"), ctx)] if link]
    out += [ticket_link(n, ctx) for n in part_numbers(part)]
    for pr in part_prs(part, ctx):
        n = number(pr.get("number"))
        if n and n not in part_numbers(part):
            url = safe.no_login(pr.get("url")) if pr.get("url") else ("%s/pull/%d" % (ctx["repo"], n) if ctx["repo"] else None)
            out.append({"label": "pull request #%d" % n, "url": url})
    return out

def part_row(part, ctx):
    """One row of page-data.md `parts`, with the time of its evidence for the snapshot."""
    state, note, evidence, at = state_of(part, ctx)
    live = part.get("live")
    if live in ("on", "off"):
        word = "live" if live == "on" else "live, switched off"
        note = "%s, %s" % (note, word) if isinstance(note, str) and note.startswith("in version ") else word
    branches, prs, issues = on_branch(part, ctx, ctx["git_branches"], "name"), part_prs(part, ctx), part_issues(part, ctx)
    trees = on_branch(part, ctx, ctx["worktrees"], "branch")
    steps = listing(part.get("steps"))
    moved = newest(*([b.get("at") for b in branches] + [t.get("movedAt") for t in on_branch(part, ctx, ctx["worktrees"], "branch")]
                    + [s.get("done") for s in steps] + [part.get("at"), at]
                    + [i.get(k) for i in issues for k in ("updatedAt", "closedAt")]
                    + [p.get(k) for p in prs for k in ("updatedAt", "mergedAt")]))
    matched_runs = []
    for row in ctx["runs"]:
        head = run_head(row.get("commit"), ctx)
        if head is not None and (head in branches or head in trees):
            matched_runs.append(row)
    run = latest(matched_runs)
    return {
        "id": part.get("id"), "name": part.get("name") or part.get("id"), "lane": part.get("lane"),
        "after": [str(a) for a in seq(part.get("after")) if str(a) in ctx["part_ids"]],
        "goal": part.get("goal"), "state": state, "stateNote": note,
        "steps": steps_of(part, ctx), "bug": bug_of(part, ctx), "conflict": conflict_of(part, state, ctx),
        "evidence": evidence, "moved": moved,
        "tests": None if not run else "passed" if run.get("ok") is True else "failed" if run.get("ok") is False else "unknown",
        "links": links_of(part, ctx), "evidenceAt": at,
    }
