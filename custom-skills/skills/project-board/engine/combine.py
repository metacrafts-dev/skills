"""The record and the facts of a project as the data of its pages (guides/page-data.md). Pure."""

import re

try:
    from engine import combine_changes as C, combine_parts as P
except ImportError:  # the engine started from inside its own folder
    import combine_changes as C, combine_parts as P

LIMITS = {"recordBehindMinutes": 60, "questionHours": 24, "silentMinutes": 20}
MAP_LABEL = "wayfinder:map"

def group(record, name):
    """The items of one kind of the record, in a steady order."""
    return [record[path] for path in sorted(record) if path.startswith(name + "/") and isinstance(record[path], dict)]

def fact(facts, name):
    """The facts of one adapter; an empty dict when they are missing."""
    return facts.get(name) if isinstance(facts.get(name), dict) else {}

def answer_of(item):
    """The answer of a question as a dict; empty when there is none."""
    return item.get("answer") if isinstance(item.get("answer"), dict) else {}

def plain(text):
    """A text as a link without an address; None when there is no text."""
    return {"label": str(text), "url": None} if text else None

def limits_of(settings):
    """The limits of the record, or the ones every project starts with."""
    given = settings.get("limits") if isinstance(settings.get("limits"), dict) else {}
    return {k: given[k] if isinstance(given.get(k), (int, float)) and not isinstance(given.get(k), bool) and given[k] >= 0 else v for k, v in LIMITS.items()}

def context(parts, facts, settings, now):
    """Everything the rules need to know, read once."""
    git, github, docs = fact(facts, "git"), fact(facts, "github"), fact(facts, "docs")
    prs = P.listing(github.get("prs"))
    tickets, branches, clashes = P.claims(parts, prs)
    return {
        "now": P.when(now), "now_text": now, "limits": limits_of(settings),
        "repo": github.get("url") if isinstance(github.get("url"), str) else None,
        "git": git, "git_branches": P.listing(git.get("branches")), "worktrees": P.listing(git.get("worktrees")),
        "issues": {n: i for i in P.listing(github.get("issues")) for n in [P.number(i.get("number"))] if n},
        "prs": prs, "pr_numbers": {n: p for p in prs for n in [P.number(p.get("number"))] if n},
        "tags": P.listing(git.get("tags")), "agents": P.listing(fact(facts, "agents").get("agents")),
        "runs": P.listing(fact(facts, "testlogs").get("runs")), "docs": P.listing(docs.get("docs")), "hidden": P.listing(docs.get("hidden")),
        "tickets": tickets, "branches": branches, "clashes": clashes,
        "parts": {p.get("id"): p for p in parts}, "part_ids": {p.get("id") for p in parts},
    }

def record_time(record):
    """The newest time written anywhere in the record."""
    times = [item.get("at") for item in group(record, "notes") + group(record, "terms") + group(record, "guesses")]
    times += [item.get("done") for item in group(record, "notes")]
    times += [t for item in group(record, "decisions") for t in (item.get("asked"), item.get("doneAt"), answer_of(item).get("at"))]
    for part in group(record, "parts"):
        bug = part.get("bug")
        times += [part.get("at"), bug.get("since") if isinstance(bug, dict) else None] + [s.get("done") for s in P.listing(part.get("steps"))]
    return P.newest(*times)

def readable(text, ctx):
    """A `blocks` entry as words a person can read: a ticket, a file, a part or a question."""
    link = P.ref_link(text, ctx)
    if link: return link["label"]
    text = str(text)
    if text in ctx["parts"]: return str(ctx["parts"][text].get("name") or text)
    if text in ctx["questions"]: return P.cut(ctx["questions"][text].get("ask"), 90)
    return text

def terms_of(item, known):
    """The words of a question: its own, plus the record's meanings of the words it uses."""
    own = item.get("terms")
    out = {str(word): meaning for word, meaning in own.items()} if isinstance(own, dict) else {}
    text = " ".join(str(t) for t in [item.get("ask"), item.get("explain")] + P.seq(item.get("steps"))
                    + [o.get("do") for o in P.listing(item.get("options"))])
    return dict(out, **{str(w): m for w, m in known.items() if str(w) not in out and re.search(r"\b%s\b" % re.escape(str(w)), text)})

def advice_of(item, ctx):
    """adviceFrom as {label, url}: a ticket or a document becomes a link, a text stays a label."""
    value = item.get("adviceFrom")
    if isinstance(value, dict): return {"label": value.get("label"), "url": value.get("url")} if value.get("label") else None
    return P.ref_link(value, ctx) or plain(value)

def maybe_answered(item, ctx):
    """('why', link) when a ticket named in `about` is closed; else (None, None)."""
    for entry in P.seq(item.get("about")):
        n = P.number(entry)
        for ticket in [t for t in (ctx["issues"].get(n), ctx["pr_numbers"].get(n)) if t] if n else []:
            if str(ticket.get("state") or "").lower() in ("closed", "merged"): return "Ticket #%d is closed." % n, P.ticket_link(n, ctx)
    return None, None

def waiting_rows(decisions, terms, ctx, checks):
    """page-data.md `waiting`, most important first, and the risks of questions that may be answered."""
    known = {t.get("word"): t.get("meaning") for t in terms if t.get("word")}
    rows, extra = [], []
    for item in decisions:
        if str(item.get("state") or "") != "waiting": continue
        missing = [str(m) for m in P.seq(item.get("missing"))]
        why, link = maybe_answered(item, ctx)
        if why: extra.append({"what": "A question may be answered already", "why": "%s: %s" % (P.cut(item.get("ask"), 90), why), "label": link["label"], "url": link["url"]})
        asked = item.get("asked")
        rows.append({
            "id": item.get("id"), "kind": item.get("kind") if item.get("kind") in ("decision", "action") else "decision",
            "ask": item.get("ask"), "explain": item.get("explain"), "terms": terms_of(item, known),
            "options": [{"id": o.get("id"), "do": o.get("do"), "gain": o.get("gain"), "cost": o.get("cost")} for o in P.listing(item.get("options"))],
            "steps": [str(s) for s in P.seq(item.get("steps"))], "pick": item.get("pick") or None, "because": item.get("because") or None,
            "adviceFrom": advice_of(item, ctx), "undo": item.get("undo") if item.get("undo") in ("easy", "hard", "never") else None,
            "blocks": [readable(b, ctx) for b in P.seq(item.get("blocks"))], "asked": asked,
            "about": [P.ref_link(a, ctx) or {"label": None if isinstance(a, dict) else str(a), "url": None} for a in P.seq(item.get("about"))],
            "source": P.ref_link(item.get("home"), ctx) or plain(item.get("home")), "full": not missing, "missing": missing,
            "old": (P.age(P.newest(asked, checks.get(item.get("id"))), ctx["now"]) or 0) > ctx["limits"]["questionHours"] * 60,
            "maybeAnswered": why,
        })
    rows.sort(key=lambda row: (not row["blocks"], -len(row["blocks"]), -(P.age(row["asked"], ctx["now"]) or 0), str(row["id"])))
    return rows, extra

def carrying_rows(decisions):
    """Answered questions that are not carried out yet."""
    return [{"ask": item.get("ask"), "words": answer_of(item).get("words"), "at": answer_of(item).get("at"),
             "state": "answered"} for item in decisions if str(item.get("state") or "") == "answered"]

def map_decisions(ctx):
    """Closed tickets under an issue labelled wayfinder:map are decisions the owner made there."""
    maps = {n for n, issue in ctx["issues"].items() if MAP_LABEL in [str(l) for l in P.seq(issue.get("labels"))]}
    rows = []
    for n, issue in ctx["issues"].items():
        labels = [str(label) for label in P.seq(issue.get("labels"))]
        if (P.number(issue.get("parent")) in maps or MAP_LABEL in labels) and P.closed_as_completed(n, ctx):
            rows.append({"id": "ticket-%d" % n, "ask": issue.get("title"), "words": None, "at": issue.get("closedAt"), "home": P.ticket_link(n, ctx)})
    return rows

def decided_rows(decisions, facts, ctx):
    """Answered and done questions of the record, the adapter's decisions and closed map tickets; newest first."""
    rows, ids, homes = [], set(), set()
    def add(row, own_label=False):
        """One entry per id or home; `own_label` lets a home without an address count as the same home."""
        home = row.get("home") or {}
        key = home.get("url") or (home.get("label") if own_label else None)
        if (row.get("id") and row["id"] in ids) or (key and key in homes): return
        ids.add(row.get("id")); homes.add(key); rows.append(row)
    for item in decisions:
        if str(item.get("state") or "") in ("answered", "done"):
            add({"id": item.get("id"), "ask": item.get("ask"), "words": answer_of(item).get("words"),
                 "at": answer_of(item).get("at") or item.get("doneAt"),
                 "home": P.ref_link(item.get("home"), ctx) or plain(item.get("home")) or {"label": None, "url": None}}, True)
    for entry in P.listing(fact(facts, "decisions").get("decided")):
        add({"id": entry.get("id"), "ask": entry.get("ask"), "words": entry.get("words"), "at": entry.get("at"),
             "home": {"label": entry.get("label"), "url": entry.get("url")}})
    for row in map_decisions(ctx): add(row)
    return P.newest_first(rows)

def guess_rows(record, facts, ctx):
    """Tickets that may wait for the owner (the adapter table) plus the adapter's own guesses."""
    dismissed = {str(g.get("key")) for g in group(record, "guesses") if g.get("key")}
    named = set()
    for item in group(record, "decisions"):
        named |= {n for n in map(P.number, P.seq(item.get("about"))) if n}
        named |= {int(n) for n in re.findall(r"#(\d+)", str(item.get("ask") or ""))}
    rows = []
    for n, issue in sorted(ctx["issues"].items()):
        labels = [str(label) for label in P.seq(issue.get("labels"))]
        why = []
        if "ready-for-human" in labels: why.append("labelled ready-for-human")
        if {"wayfinder:grilling", "wayfinder:prototype"} & set(labels): why.append("labelled for a grilling or a prototype")
        if "OWNER" in str(issue.get("title") or ""): why.append("names the owner in its title")
        if (why and str(issue.get("state") or "").lower() == "open" and not P.seq(issue.get("blockedBy"))
                and n not in named and "#%d" % n not in dismissed and str(n) not in dismissed):
            rows.append({"title": issue.get("title"), "why": ", ".join(why) + ", no open blocker",
                         "label": "#%d" % n, "url": P.ticket_link(n, ctx)["url"]})
    for entry in P.listing(fact(facts, "guesses").get("guesses")):
        key = str(entry.get("key") or "")
        if key not in dismissed and P.number(key) not in named:
            rows.append({"title": entry.get("title"), "why": entry.get("why"), "label": entry.get("label"), "url": entry.get("url")})
    return rows

def lane_rows(settings, parts):
    """page-data.md `lanes`; without a list, the lanes of the parts, first seen first."""
    lanes = [{"id": l.get("id"), "name": l.get("name") or l.get("id"), "serial": bool(l.get("serial", True))} for l in P.listing(settings.get("lanes"))]
    if lanes: return lanes
    seen = []
    for part in parts:
        if part.get("lane") and part["lane"] not in seen: seen.append(part["lane"])
    return [{"id": lane, "name": lane, "serial": True} for lane in seen]

def ordered_parts(parts, lanes):
    """Parts lane after lane, in order within a lane."""
    rank = {lane["id"]: i for i, lane in enumerate(lanes)}
    def order_of(part):
        value = part.get("order")
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else float("inf")
    return sorted(parts, key=lambda part: (rank.get(part.get("lane"), len(rank)), order_of(part), str(part.get("id"))))

def now_state(agents, moved, ctx):
    """'silent' when an agent is there and nothing moved for a while; else the word for what it does."""
    if agents and (P.age(moved, ctx["now"]) or 0) > ctx["limits"]["silentMinutes"]: return "silent"
    for status, word in (("working", "working"), ("waiting", "waiting for a test run")):
        if any(str(a.get("status") or "").lower() == status for a in agents): return word
    return "paused" if agents else "working"

def now_rows(ctx):
    """page-data.md `now`: one row per part with an agent at work or a worktree that just moved."""
    quiet, work = ctx["limits"]["silentMinutes"], {}
    for tree in ctx["worktrees"]:
        work.setdefault(P.branch_part(tree.get("branch"), ctx), {"agents": [], "trees": []})["trees"].append(tree)
    for agent in ctx["agents"]:
        if agent.get("branch"):
            work.setdefault(P.branch_part(agent.get("branch"), ctx), {"agents": [], "trees": []})["agents"].append(agent)
    rows, loose = [], []
    for pid, box in work.items():
        busy = [a for a in box["agents"] if str(a.get("status") or "").lower() in ("working", "waiting")]
        if not busy and not any(P.fresh(t.get("movedAt"), ctx["now"], quiet) for t in box["trees"]): continue
        movers = ([(a.get("movedAt"), a.get("branch")) for a in box["agents"]]
                  + [(t.get("movedAt"), t.get("branch")) for t in box["trees"]])
        moved = P.newest(*[at for at, _ in movers])
        branch = next((b for at, b in movers if at == moved), None)
        part = ctx["parts"].get(pid) or {}
        step = next((s.get("name") for s in P.listing(part.get("steps")) if not s.get("done")), None)
        row = {"part": pid, "what": step if step is not None else (P.cut(part.get("goal"), 90) or None),
               "who": ", ".join(sorted({str(a.get("tool")) for a in box["agents"] if a.get("tool")})) or None,
               "branch": branch, "moved": moved, "state": now_state(box["agents"], moved, ctx)}
        if pid is not None:
            rows.append(row)
        elif branch:
            row["what"] = "Work on %s" % branch
            loose.append(row)
    return P.newest_first(rows) + P.newest_first(loose)[:1]

def test_rows(parts, ctx):
    """page-data.md `tests`: the newest runs, at most 10, with the part whose branch head they ran on."""
    owner = {}
    for part in parts:
        for branch in P.on_branch(part, ctx, ctx["git_branches"], "name"):
            if branch.get("sha"): owner.setdefault(str(branch["sha"]), part.get("id"))
    rows = [{"name": r.get("name"), "at": r.get("at"), "commit": r.get("commit"), "part": owner.get(str(r.get("commit"))),
             "ok": r.get("ok") if isinstance(r.get("ok"), bool) else None} for r in ctx["runs"]]
    return P.newest_first(rows)[:10]

def note_rows(record):
    """page-data.md `notes`."""
    return [{"kind": n.get("kind") if n.get("kind") in ("note", "task") else "note", "text": n.get("text"),
             "at": n.get("at"), "done": n.get("done")} for n in group(record, "notes")]

def list_rows(facts):
    """page-data.md `lists`."""
    return [{"name": l.get("name"), "total": l.get("total"), "done": l.get("done"), "next": l.get("next"), "url": l.get("url")}
            for l in P.listing(fact(facts, "lists").get("lists"))]

def doc_rows(facts, ctx):
    """page-data.md `docs`: the documents found, the generated runbook and the lessons."""
    rows = [{"id": d.get("id"), "title": d.get("title"), "purpose": d.get("purpose"), "line": d.get("line"),
             "path": d.get("path"), "ref": d.get("ref"), "updated": d.get("updated"), "risky": bool(d.get("risky"))} for d in ctx["docs"]]
    if fact(facts, "runbook").get("markdown"):
        rows.append({"id": "runbook", "title": "Build, run, serve and test", "purpose": "runbook", "line": None,
                     "path": None, "ref": None, "updated": None, "risky": False})
    rows += [{"id": l.get("id"), "title": l.get("title"), "purpose": "research", "line": None, "path": None, "ref": None,
              "updated": l.get("at"), "risky": False} for l in P.listing(fact(facts, "lessons").get("lessons"))]
    return rows

def build(record, facts, sources, before, now):
    """(page, changes, snapshot) for one project; missing or odd input gives empty lists, never an error."""
    record = record if isinstance(record, dict) else {}
    facts = facts if isinstance(facts, dict) else {}
    sources = sources if isinstance(sources, dict) else {}
    settings = record.get("board.json")
    settings = settings if isinstance(settings, dict) else {}
    parts, decisions = group(record, "parts"), group(record, "decisions")
    ctx = context(parts, facts, settings, now)
    ctx["questions"] = {d.get("id"): d for d in decisions}
    source_rows, healthy, failing = C.sources_of(facts, sources, settings)
    checks, record_at, lanes = fact(facts, "_checks"), record_time(record), lane_rows(settings, parts)
    rows, dropped, seen = [], [], {}
    for part in ordered_parts(parts, lanes):
        row = P.part_row(part, ctx)
        at = row.pop("evidenceAt")
        rows.append(row)
        dropped += [(row["id"], str(a)) for a in P.seq(part.get("after")) if str(a) not in ctx["part_ids"]]
        noted = isinstance(part.get("bug"), dict) and part["bug"].get("what")
        seen[row["id"]] = {"state": row["state"], "at": at, "steps": [s["name"] for s in row["steps"] if s["state"] == "done"],
                           "bug": (row["bug"] or {}).get("what"), "bugFrom": ("record" if noted else "issue") if row["bug"] else None}
    waiting, extra = waiting_rows(decisions, group(record, "terms"), ctx, checks)
    names = {p.get("id"): p.get("name") or p.get("id") for p in parts}
    extra += [{"what": "Could not read %s" % name, "why": note or "no facts", "label": None, "url": None} for name, note in failing]
    extra += [{"what": "A part needs a part that is not in the record", "why": "%s names %s" % (names.get(pid) or pid, other), "label": None, "url": None} for pid, other in dropped]
    extra += [{"what": "Ticket #%d is named by two parts" % n, "why": "%s and %s" % (names.get(first) or first, names.get(second) or second), "label": None, "url": None} for n, first, second in ctx["clashes"]]
    page = {
        "meta": {"project": settings.get("name") or None, "slug": None, "snapshot": False, "generated": now, "recordAt": record_at,
                 "recordBehind": C.record_behind(parts, ctx, record_at, checks.get("*")), "sources": source_rows, "days": []},
        "waiting": waiting, "guesses": guess_rows(record, facts, ctx), "carrying": carrying_rows(decisions),
        "decided": decided_rows(decisions, facts, ctx), "lanes": lanes, "parts": rows, "now": now_rows(ctx),
        "changes": [], "smaller": C.smaller(ctx), "risks": [], "lists": list_rows(facts), "tests": test_rows(parts, ctx),
        "notes": note_rows(record), "docs": doc_rows(facts, ctx),
    }
    snapshot = {"parts": seen, "tags": [t.get("name") for t in ctx["tags"]], "sources": healthy,
                "questions": {d.get("id"): {"state": str(d.get("state") or "waiting"),
                                            "at": answer_of(d).get("at") or d.get("doneAt")} for d in decisions}}
    page["changes"] = C.changes(before, snapshot, page, ctx, ctx["parts"], ctx["questions"])
    page["risks"] = C.risks(page, ctx, extra)
    return page, page["changes"], snapshot
