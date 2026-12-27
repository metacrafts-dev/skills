"""Rows of the page that are not parts: waiting, carrying, decided, guesses, lanes, now, tests, notes, lists, documents. Pure."""

import re

try:
    from engine import combine_parts as P, safe
except ImportError:  # the engine started from inside its own folder
    import combine_parts as P, safe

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
    if isinstance(value, dict): return {"label": value.get("label"), "url": safe.no_login(value.get("url"))} if value.get("label") else None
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
            "maybeAnswered": why, "later": bool(item.get("later")), "urgent": bool(item.get("urgent")),
        })
    rows.sort(key=lambda row: (bool(row.get("later")) and not row.get("urgent"), not bool(row.get("urgent")),
                               not row["blocks"], -len(row["blocks"]),
                               -(P.age(row["asked"], ctx["now"]) or 0), str(row["id"])))
    return rows, extra

def readable(text, ctx):
    """A `blocks` entry as words a person can read: a ticket, a file, a part or a question."""
    link = P.ref_link(text, ctx)
    if link: return link["label"]
    text = str(text)
    if text in ctx["parts"]: return str(ctx["parts"][text].get("name") or text)
    if text in ctx["questions"]: return P.cut(ctx["questions"][text].get("ask"), 90)
    return text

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
    def add(row, by_home=True):
        """One entry per id; with `by_home` also one per home, a home without an address counting by its label."""
        home = row.get("home") or {}
        key = (home.get("url") or (home.get("label") if not home.get("url") else None)) if by_home else None
        if (row.get("id") and row["id"] in ids) or (key and key in homes): return
        ids.add(row.get("id")); homes.add(key); rows.append(row)
    for item in decisions:
        if str(item.get("state") or "") in ("answered", "done"):
            add({"id": item.get("id"), "ask": item.get("ask"), "words": answer_of(item).get("words"),
                 "at": answer_of(item).get("at") or item.get("doneAt"),
                 "home": P.ref_link(item.get("home"), ctx) or plain(item.get("home")) or {"label": None, "url": None}})
    for entry in P.listing(fact(facts, "decisions").get("decided")):
        # many decisions can live in one file: they are told apart by their id, never by their home
        add({"id": entry.get("id"), "ask": entry.get("ask"), "words": entry.get("words"), "at": entry.get("at"),
             "home": {"label": entry.get("label") or entry.get("path"), "url": doc_url(entry, ctx)}}, by_home=False)
    for row in map_decisions(ctx): add(row, by_home=False)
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
            rows.append({"title": entry.get("title"), "why": entry.get("why"), "label": entry.get("label"), "url": safe.no_login(entry.get("url"))})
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
        if pid is not None and part and row["state"] == "silent" and P.state_of(part, ctx)[0] in ("merged", "completed", "released"):
            continue
        if pid is not None:
            rows.append(row)
        elif branch:
            row["what"] = "Work on %s" % branch
            loose.append(row)
    return P.newest_first(rows) + P.newest_first(loose)[:1]

def test_rows(parts, ctx):
    """page-data.md `tests`: the newest runs, at most 10, with the part whose branch head they ran on."""
    rows = []
    for row in ctx["runs"]:
        head = P.run_head(row.get("commit"), ctx)
        part_id = None
        if head is not None:
            name = head.get("branch") or head.get("name")
            found = P.branch_part(name, ctx)
            if found in ctx["part_ids"]:
                part_id = found
        rows.append({"name": row.get("name"), "at": row.get("at"), "commit": row.get("commit"), "part": part_id,
                     "ok": row.get("ok") if isinstance(row.get("ok"), bool) else None})
    return P.newest_first(rows)[:10]

def note_rows(record):
    """page-data.md `notes`."""
    return [{"kind": n.get("kind") if n.get("kind") in ("note", "task") else "note", "text": n.get("text"),
             "at": n.get("at"), "done": n.get("done")} for n in group(record, "notes")]

def list_rows(facts):
    """page-data.md `lists`."""
    return [{"name": l.get("name"), "total": l.get("total"), "done": l.get("done"), "next": l.get("next"), "url": safe.no_login(l.get("url"))}
            for l in P.listing(fact(facts, "lists").get("lists"))]

def doc_url(entry, ctx):
    """Where a file of the facts lives: on GitHub when the repository is known, else on the documents page."""
    ref, path = entry.get("ref"), entry.get("path")
    if not (isinstance(ref, str) and ref and isinstance(path, str) and path): return None
    if ctx["repo"]: return P.blob_url(ctx["repo"], ref, path)
    row = ctx["docs_by"].get((ref, path))
    return "documents.html#%s" % row["id"] if row and row.get("id") else None

def doc_rows(facts, ctx):
    """page-data.md `docs`: the documents found, the generated runbook, and the lessons and reports they do not list."""
    def row(entry, purpose=None, updated=False):
        return {"id": entry.get("id"), "title": entry.get("title"), "purpose": purpose or entry.get("purpose"), "line": entry.get("line"),
                "path": entry.get("path"), "ref": entry.get("ref"), "updated": entry.get("updated") if updated is False else updated,
                "risky": bool(entry.get("risky")), "url": doc_url(entry, ctx)}
    rows = [row(d) for d in ctx["docs"]]
    if fact(facts, "runbook").get("markdown"):
        rows.append({"id": "runbook", "title": "Build, run, serve and test", "purpose": "runbook", "line": None,
                     "path": None, "ref": None, "updated": None, "risky": False, "url": None})
    listed = {(str(d.get("id"))) for d in rows} | {(str(d.get("ref") or ""), str(d.get("path") or "")) for d in ctx["docs"]}
    def known(entry):
        return str(entry.get("id")) in listed or (str(entry.get("ref") or ""), str(entry.get("path") or "")) in listed
    rows += [row(l, "research", l.get("updated") or l.get("at")) for l in P.listing(fact(facts, "lessons").get("lessons")) if not known(l)]
    rows += [row(r, "research") for r in P.listing(fact(facts, "reports").get("reports")) if not known(r)]
    return rows

def report_risks(facts, ctx):
    """A report with open findings is one risk; five at most, newest first."""
    rows = [r for r in P.listing(fact(facts, "reports").get("reports")) if P.whole(r.get("open"))]
    rows.sort(key=lambda r: P.when(r.get("updated")) or P.OLD, reverse=True)
    return [{"what": "%d open findings in %s" % (P.whole(r.get("open")), r.get("title") or r.get("path")),
             "why": r.get("status") or None, "label": r.get("path"), "url": doc_url(r, ctx)} for r in rows[:5]]
