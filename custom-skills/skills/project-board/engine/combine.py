"""The record and the facts of a project as the data of its pages (guides/page-data.md). Pure."""

try:
    from engine import combine_architecture as G, combine_changes as C, combine_parts as P, combine_rows as R, safe
except ImportError:  # the engine started from inside its own folder
    import combine_architecture as G, combine_changes as C, combine_parts as P, combine_rows as R, safe

def context(parts, facts, settings, now):
    """Everything the rules need to know, read once."""
    git, github, docs = R.fact(facts, "git"), R.fact(facts, "github"), R.fact(facts, "docs")
    prs = P.listing(github.get("prs"))
    tickets, branches, clashes = P.claims(parts, prs)
    rows = P.listing(docs.get("docs"))
    raw_reg = next((facts.get(key) for key in ("_registeredAt", "registeredAt", "_addedAt", "addedAt", "_registration")
                    if facts.get(key) not in (None, "")), None)
    if isinstance(raw_reg, dict):
        raw_reg = raw_reg.get("addedAt") or raw_reg.get("at") or raw_reg.get("registeredAt")
    registered = raw_reg if isinstance(raw_reg, str) and P.when(raw_reg) else None
    return {
        "registeredAt": registered,
        "now": P.when(now), "now_text": now, "limits": R.limits_of(settings),
        "repo": safe.no_login(github.get("url")) if isinstance(github.get("url"), str) else None,
        "git": git, "git_branches": P.listing(git.get("branches")), "worktrees": P.listing(git.get("worktrees")),
        "issues": {n: i for i in P.listing(github.get("issues")) for n in [P.number(i.get("number"))] if n},
        "prs": prs, "pr_numbers": {n: p for p in prs for n in [P.number(p.get("number"))] if n},
        "tags": P.listing(git.get("tags")), "agents": P.listing(R.fact(facts, "agents").get("agents")),
        "runs": P.listing(R.fact(facts, "testlogs").get("runs")), "docs": rows, "hidden": P.listing(docs.get("hidden")),
        "docs_by": {(str(d.get("ref") or ""), str(d.get("path") or "")): d for d in rows},
        "tickets": tickets, "branches": branches, "clashes": clashes,
        "parts": {p.get("id"): p for p in parts}, "part_ids": {p.get("id") for p in parts},
    }

def record_time(record):
    """The newest time written anywhere in the record."""
    times = [item.get("at") for item in R.group(record, "notes") + R.group(record, "terms") + R.group(record, "guesses")]
    times += [item.get("done") for item in R.group(record, "notes")]
    times += [t for item in R.group(record, "decisions") for t in (item.get("asked"), item.get("doneAt"), R.answer_of(item).get("at"))]
    for part in R.group(record, "parts"):
        bug = part.get("bug")
        times += [part.get("at"), bug.get("since") if isinstance(bug, dict) else None] + [s.get("done") for s in P.listing(part.get("steps"))]
    return P.newest(*times)

def build(record, facts, sources, before, now):
    """(page, changes, snapshot) for one project; missing or odd input gives empty lists, never an error."""
    record = record if isinstance(record, dict) else {}
    facts = facts if isinstance(facts, dict) else {}
    sources = sources if isinstance(sources, dict) else {}
    settings = record.get("board.json")
    settings = settings if isinstance(settings, dict) else {}
    parts, decisions = R.group(record, "parts"), R.group(record, "decisions")
    ctx = context(parts, facts, settings, now)
    ctx["questions"] = {d.get("id"): d for d in decisions}
    source_rows, healthy, failing = C.sources_of(facts, sources, settings)
    checks, record_at, lanes = R.fact(facts, "_checks"), record_time(record), R.lane_rows(settings, parts)
    rows, dropped, seen = [], [], {}
    for part in R.ordered_parts(parts, lanes):
        row = P.part_row(part, ctx)
        at = row.pop("evidenceAt")
        rows.append(row)
        dropped += [(row["id"], str(a)) for a in P.seq(part.get("after")) if str(a) not in ctx["part_ids"]]
        noted = isinstance(part.get("bug"), dict) and part["bug"].get("what")
        seen[row["id"]] = {"state": row["state"], "at": at, "steps": [s["name"] for s in row["steps"] if s["state"] == "done"],
                           "bug": (row["bug"] or {}).get("what"), "bugFrom": ("record" if noted else "issue") if row["bug"] else None}
    waiting, extra = R.waiting_rows(decisions, R.group(record, "terms"), ctx, checks)
    architecture, arch_risks = G.architecture_rows(settings, rows, ctx)
    extra += arch_risks
    names = {p.get("id"): p.get("name") or p.get("id") for p in parts}
    extra += [C.source_risk(name, note) for name, note in failing]
    extra += [{"what": "A part needs a part that is not in the record", "why": "%s names %s" % (names.get(pid) or pid, other), "label": None, "url": None} for pid, other in dropped]
    extra += [{"what": "These parts wait for each other", "why": ", ".join(waiting_for), "label": None, "url": None} for waiting_for in P.cycles(parts)]
    extra += [{"what": "Ticket #%d is named by two parts" % n, "why": "%s and %s" % (names.get(first) or first, names.get(second) or second), "label": None, "url": None} for n, first, second in ctx["clashes"]]
    extra += R.report_risks(facts, ctx)
    docs_facts = R.fact(facts, "docs")
    hidden_rows = P.listing(docs_facts.get("hidden"))
    denied_docs = P.whole(docs_facts.get("deniedCount")) + sum(1 for row in hidden_rows if row.get("why") == "denied path")
    page = {
        "meta": {"project": settings.get("name") or None, "slug": None, "snapshot": False, "generated": now, "recordAt": record_at,
                 "recordBehind": C.record_behind(parts, ctx, record_at, checks.get("*")), "sources": source_rows, "days": [],
                 "deniedDocs": denied_docs},
        "waiting": waiting, "guesses": R.guess_rows(record, facts, ctx), "carrying": R.carrying_rows(decisions),
        "decided": R.decided_rows(decisions, facts, ctx), "lanes": lanes, "parts": rows, "now": R.now_rows(ctx),
        "architecture": architecture,
        "changes": [], "smaller": C.smaller(ctx), "risks": [], "lists": R.list_rows(facts), "tests": R.test_rows(parts, ctx),
        "notes": R.note_rows(record), "docs": R.doc_rows(facts, ctx),
    }
    snapshot = {"parts": seen, "tags": [t.get("name") for t in ctx["tags"]], "sources": healthy,
                "questions": {d.get("id"): {"state": str(d.get("state") or "waiting"),
                                            "at": R.answer_of(d).get("at") or d.get("doneAt")} for d in decisions}}
    page["changes"] = C.changes(before, snapshot, page, ctx, ctx["parts"], ctx["questions"])
    page["risks"] = C.risks(page, ctx, extra)
    return page, page["changes"], snapshot
