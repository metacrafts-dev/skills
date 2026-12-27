"""Changes since the last snapshot, the smaller changes, the risks, the sources and the record behind (section 6). Pure."""

import hashlib
import re
from datetime import timedelta

try:
    from engine import clock, combine_parts as P, safe
except ImportError:  # the engine started from inside its own folder
    import clock, combine_parts as P, safe

ADAPTERS = ("git", "github", "agents", "docs", "runbook", "decisions", "lists", "testlogs", "lessons", "reports", "guesses")
STATE_SOURCES = ("git", "github")
SIX_HOURS = 360
WEEK = 7 * 24 * 60
FRIENDLY = {"git": "branches", "github": "GitHub", "agents": "agents", "testlogs": "test logs",
            "guesses": "questions in files", "lists": "checklists", "reports": "review reports",
            "lessons": "lessons", "decisions": "decisions", "docs": "documents", "runbook": "commands",
            "remote": "branches on the remote"}

def friendly(name):
    """The name a person reads for a source, never its key."""
    text = str(name)
    return FRIENDLY.get(text, text)

def _cap(text):
    return text[:1].upper() + text[1:]

def _clean_note(note):
    """A source note for the page: no absolute path; a refusal points to board check."""
    if not isinstance(note, str):
        return note
    if "not allowed on this computer" in note or "board allow" in note:
        return "not allowed on this computer yet. `board check` says how to allow it."
    return re.sub(r"(?<!\w)(?:/|~|\.\./)[^\s,;)]+", "[path]", note)

def source_risk(name, note):
    """The risk of a missing source, with a friendly name and a reason without paths."""
    label = friendly(name)
    if isinstance(note, str) and note.startswith("not allowed on this computer yet"):
        return {"what": "%s: %s" % (_cap(label), note), "why": None, "label": None, "url": None}
    if name == "remote" and str(note).startswith("Branches on the remote could not be read since "):
        return {"what": note + ".", "why": None, "label": None, "url": None}
    return {"what": "Could not read %s" % label, "why": note or "no facts", "label": None, "url": None}

def change_id(kind, part, subject, at):
    """A stable id: the same kind, part, subject and minute always give the same id."""
    moment = P.when(at)
    raw = "\x1f".join([str(kind or ""), str(part or ""), str(subject or ""), str(int(moment.timestamp() // 60) if moment else 0)])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

def change(kind, part, subject, at, text, label=None, url=None):
    """One line of page-data.md `changes`, with the id that lets the caller drop doubles."""
    return {"id": change_id(kind, part, subject, at), "at": at, "kind": kind, "part": part, "text": text,
            "label": label, "url": url}

def state_sources(old_state, state):
    """The adapters a change of state rests on."""
    return list(STATE_SOURCES) + (["testlogs"] if "tested" in (old_state, state) else [])

def later(text, than, minutes):
    """Is this time more than minutes after another one? Two events are compared, not an age."""
    return bool(P.when(text) and P.when(than) and P.when(text) - P.when(than) > timedelta(minutes=minutes))

def sources_of(facts, sources, settings):
    """page-data.md `sources`: what was read, when and whether it worked; which are healthy; which fail."""
    on = settings.get("adapters") if isinstance(settings.get("adapters"), dict) else {}
    rows, healthy, failing = [], {}, []
    for name in list(ADAPTERS) + sorted((set(facts) | set(sources) | set(on)) - set(ADAPTERS)):
        if name.startswith("_"): continue
        said = sources.get(name) if isinstance(sources.get(name), dict) else {}
        setting = on.get(name) if isinstance(on.get(name), dict) else {}
        ok = isinstance(facts.get(name), dict) and said.get("ok") is not False
        raw = said.get("note") if isinstance(said.get("note"), str) and said.get("note").strip() else None
        note = _clean_note(raw) if raw else (None if ok else "switched off in the record" if setting.get("on") is False
                                             else "no facts" if setting.get("on") is True else "not read")
        missing = (setting.get("on") is not False and
                   (said.get("ok") is False or (setting.get("on") is True and not ok)))
        rows.append({"name": name, "at": said.get("at"), "ok": ok, "note": note, "missing": missing})
        healthy[name] = ok
        if missing: failing.append((name, note))
    return rows, healthy, failing

def completion_time(part, ctx):
    """When a part's work was closed, merged or its last step done."""
    return P.newest(*([p.get("mergedAt") for p in P.part_prs(part, ctx)]
                     + [i.get("closedAt") for i in P.part_issues(part, ctx)]
                     + [s.get("done") for s in P.listing(part.get("steps"))]))

def tag_of(row, ctx):
    """The tag a released part is in: from the facts, else from its note."""
    note = str(row.get("stateNote") or "")
    return next((t for t in ctx["tags"] if "in version %s" % t.get("name") == note), None) or {"name": note.replace("in version ", ""), "at": None}

def backfill(page, ctx, parts):
    """A first run fills the last 7 days from close, merge and tag times; older step events are kept, at most 40."""
    out, old_steps = [], []
    registered = P.when(ctx.get("registeredAt"))
    for row in page["parts"]:
        part = parts.get(row["id"]) or {}
        if row["state"] == "released":
            tag = tag_of(row, ctx)
            if P.fresh(tag.get("at"), ctx["now"], WEEK):
                out.append(change("released", row["id"], tag.get("name"), tag.get("at"), "In version %s." % tag.get("name")))
        elif row["state"] == "completed":
            at = completion_time(part, ctx)
            if P.fresh(at, ctx["now"], WEEK):
                out.append(change("completed", row["id"], row["id"], at, "Completed: %s." % row["name"]))
        for step in P.listing(part.get("steps")):
            when = step.get("done")
            item = change("step", row["id"], step.get("name"), when, "Step finished: %s." % P.cut(step.get("name"), 90))
            if P.fresh(when, ctx["now"], WEEK):
                out.append(item)
            elif registered and P.when(when) and P.when(when) < registered:
                old_steps.append(item)
    if old_steps:
        out.extend(P.newest_first(old_steps)[:40])
    return P.newest_first(out)

def changes(before, snapshot, page, ctx, parts, questions):
    """Changes since the last snapshot: only where the sources were healthy both times."""
    if not isinstance(before, dict):
        return backfill(page, ctx, parts)
    then = before.get("sources") or {}
    def healthy(names):
        return all(snapshot["sources"].get(name) and then.get(name) for name in names)
    out = []
    for row in page["parts"]:
        pid, part = row["id"], parts.get(row["id"]) or {}
        was = (before.get("parts") or {}).get(pid) or {}
        old_state, state = was.get("state"), row["state"]
        if healthy(state_sources(old_state, state)):
            if state in P.ACTIVE and old_state not in P.ACTIVE:
                out.append(change("started", pid, pid, row["moved"] or ctx["now_text"], "Started: %s." % row["name"]))
            if state == "completed" and old_state != "completed":
                out.append(change("completed", pid, pid, row["moved"] or ctx["now_text"], "Completed: %s." % row["name"]))
            if state == "released" and old_state != "released":
                tag = tag_of(row, ctx)
                out.append(change("released", pid, tag.get("name"), tag.get("at") or row["moved"] or ctx["now_text"],
                                  "In version %s." % tag.get("name")))
        times = {s.get("name"): s.get("done") for s in P.listing(part.get("steps"))}
        for step in row["steps"]:
            if step["state"] == "done" and step["name"] not in (was.get("steps") or []):
                out.append(change("step", pid, step["name"], times.get(step["name"]) or row["moved"] or ctx["now_text"],
                                  "Step finished: %s." % P.cut(step["name"], 90)))
        bug, old_bug = row["bug"], was.get("bug")
        if bug and bug.get("what") != old_bug and (part.get("bug") or healthy(["github"])):
            out.append(change("bug", pid, bug.get("what"), bug.get("since") or ctx["now_text"], "Bug found: %s" % bug.get("what"),
                              bug.get("label"), bug.get("url")))
        elif old_bug and not bug and (was.get("bugFrom") == "record" or healthy(["github"])):
            out.append(change("fixed", pid, old_bug, row["moved"] or ctx["now_text"], "Fixed: %s" % old_bug))
    for qid, question in (snapshot.get("questions") or {}).items():
        was = (before.get("questions") or {}).get(qid) or {}
        if question.get("state") in ("answered", "done") and was.get("state") not in ("answered", "done"):
            out.append(change("decided", None, qid, question.get("at") or ctx["now_text"],
                              "You decided: %s" % P.cut((questions.get(qid) or {}).get("ask"), 120)))
    return P.newest_first(out)

def smaller(ctx):
    """Commits are only counted: the last day of them in one line."""
    count, merges = P.whole(ctx["git"].get("commits24h")), P.whole(ctx["git"].get("merges24h"))
    if not count or not ctx["now"]:
        return {"count": 0, "since": None, "text": None}
    text = "commits in the last 24 hours" + (", %d of them merges" % merges if merges else "")
    return {"count": count, "since": (ctx["now"] - timedelta(hours=24)).isoformat(timespec="seconds"), "text": text}

def record_behind(parts, ctx, record_at, check_stamp):
    """Worktrees and branches of parts that moved long after the last record entry or check stamp."""
    limit = ctx["limits"]["recordBehindMinutes"]
    stamps = [at for at in (record_at, check_stamp) if P.when(at)]
    # a stamp from a clock that was ahead ends nothing
    stamp = P.newest(*[at for at in stamps if P.age(at, ctx["now"]) != float("inf")]) or (P.OLD.isoformat() if stamps else None)
    hits = []
    for part in parts:
        for tree in P.on_branch(part, ctx, ctx["worktrees"], "branch"):
            if later(tree.get("movedAt"), stamp, limit):
                hits.append((tree.get("movedAt"), "Worktree of branch %s" % (tree.get("branch") or "?")))
        for branch in P.on_branch(part, ctx, ctx["git_branches"], "name"):
            if later(branch.get("at"), stamp, limit):
                hits.append((branch.get("at"), "Branch %s" % (branch.get("name") or "?")))
    since = P.newest(*[at for at, _ in hits])
    if not since:
        return None
    return {"since": since, "what": "%s moved after the last record entry." % next(what for at, what in hits if at == since)}

def risks(page, ctx, extra):
    """Risks and doubts (section 6), plus what the caller found in the record."""
    out = [{"what": "Two sources disagree about %s" % row["name"], "why": row["conflict"], "label": None, "url": None}
           for row in page["parts"] if row["conflict"]]
    run = P.latest(ctx["runs"])
    if run and run.get("ok") is False:
        out.append({"what": "The newest test run failed", "why": str(run.get("name") or "the newest run"), "label": None, "url": None})
    jumped = False
    for branch in ctx["git_branches"]:
        minutes = P.age(branch.get("at"), ctx["now"]) or 0
        if minutes == float("inf"):
            jumped = True  # a branch time ahead of the clock: the clock of this computer jumped
            continue
        if (P.whole(branch.get("unpushed")) or (branch.get("remote") is False and P.whole(branch.get("ahead")))) and minutes > SIX_HOURS:
            out.append({"what": "Branch %s has commits that are on no remote" % branch.get("name"),
                        "why": "its last commit is %d hours old" % (minutes // 60), "label": branch.get("name"),
                        "url": safe.no_login("%s/tree/%s" % (ctx["repo"], branch.get("name"))) if ctx["repo"] else None})
    for tree in ctx["worktrees"]:
        if (P.age(tree.get("movedAt"), ctx["now"]) or 0) == float("inf"):
            jumped = True  # a worktree time ahead of the clock
            break
    if jumped:
        out.append({"what": "The clock of this computer jumped", "why": None, "label": None, "url": None})
    out += [{"what": "A document is hidden", "why": doc.get("why"), "label": None, "url": None}
            for doc in ctx["hidden"] if doc.get("why") != "denied path"]
    if page["meta"]["recordBehind"]:
        out.append({"what": "The record is behind", "why": page["meta"]["recordBehind"]["what"], "label": None, "url": None})
    return out + list(extra)
