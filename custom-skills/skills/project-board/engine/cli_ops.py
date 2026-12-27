"""What a save changes in the record: one branch per operation, free of side effects (guides/design.md, section 5).

compute(project, store, op, args, by, read) returns ({path: value}, lines). It runs inside Store.change,
which may call it again when the branch moved, so it only reads through `read` and through git.
"""
import re

from . import boardjson, cli_check, items, project as project_mod
from .cli_queue import at, check_expected, expected, told_id

PLAN = re.compile(r"^([^:]+):(.+)@([0-9a-fA-F]{4,40})$")
SHA = re.compile(r"^[0-9a-f]{7,40}$")


class UsageError(Exception):
    """The request is not a save the board knows (exit code 2)."""


def snapshot(store, prefix):
    return cli_check.snapshot(store, prefix)


def _all(store, read, prefix):
    """Every record under prefix, read inside the transaction; a failed read is an error, never an empty record."""
    getter = getattr(read, "all", None)
    if callable(getter):
        return getter(prefix)
    return store.all(prefix)


def terms(store, read=None):
    """The words the record explains: word -> meaning."""
    rows = _all(store, read, "terms/").values()
    return {v["word"].strip(): (v.get("meaning") if isinstance(v.get("meaning"), str) else "")
            for v in rows if isinstance(v, dict) and isinstance(v.get("word"), str) and v["word"].strip()}


def free_id(read, prefix, text, base=None):
    """The first free id made from text; asked of the transaction's own read, one candidate at a time."""
    base, taken = base or items.make_id(text, "item"), set()
    while True:
        candidate = items.unique_id(base, taken)
        if read(prefix + candidate + ".json") is None:
            return candidate
        taken.add(candidate)










def _same_question(args, item, item_id):
    """answer, done on a question and set carry the revision of the question as it was when the command started."""
    wanted = args.get("rev")
    if wanted and items.revision(item) != wanted:
        raise ValueError("The question changed meanwhile. It now asks: %s. Read it (board show %s) and answer again."
                         % (item.get("ask") or "", item_id))


def _mirror(project, ref):
    """origin/x is read from refs/project-board/heads/x when that exists (design.md, section 3)."""
    if ref.startswith("origin/"):
        mirror = "refs/project-board/heads/" + ref[len("origin/"):]
        if project_mod.git(project, "rev-parse", "--verify", "--quiet", mirror + "^{commit}", check=False):
            return mirror
    return ref


def plan(project, value):
    """<ref>:<path> -> <ref>:<path>@<first 8 of the blob>; a ref or a path that is not there is refused."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text:
        return None
    if PLAN.match(text):
        return text
    if ":" not in text:
        raise ValueError("A plan is <branch>:<path>, for example main:docs/plan.md.")
    ref, path = (part.strip() for part in text.split(":", 1))
    if not ref or not path or ref.startswith("-") or path.startswith(("-", "/")) or ".." in path.split("/"):
        raise ValueError("A plan is <branch>:<path>, for example main:docs/plan.md.")
    found = project_mod.git(project, "rev-parse", "--verify", "--quiet", _mirror(project, ref) + "^{commit}", check=False)
    if not found:
        raise ValueError("There is no branch %s." % ref)
    sha = project_mod.git(project, "rev-parse", "--verify", "--quiet", "%s:%s" % (_mirror(project, ref), path), check=False)
    if not SHA.match(sha) or project_mod.git(project, "cat-file", "-t", sha, check=False).strip() != "blob":
        raise ValueError("There is no file %s on %s." % (path, ref))
    return "%s:%s@%s" % (ref, path, sha[:8])


def _about_keys(value):
    keys = set()
    for entry in value if isinstance(value, list) else []:
        if isinstance(entry, dict):
            label, url = str(entry.get("label") or entry.get("id") or ""), str(entry.get("url") or "")
            if label or url:
                keys.add((label.casefold(), url.casefold()))
            if label:
                keys.add(label.casefold())
        elif isinstance(entry, str) and entry.strip():
            keys.add(entry.strip().casefold())
    return keys


def _peers(store, item, read=None):
    """Up to two open questions that are about the same thing."""
    if not (mine := _about_keys(item.get("about"))):
        return []
    found = [v for v in _all(store, read, "decisions/").values()
             if isinstance(v, dict) and v.get("id") != item.get("id") and v.get("state") == "waiting"
             and mine & _about_keys(v.get("about"))]
    return sorted(found, key=lambda row: str(row.get("asked") or ""))[:2]


def _short(text, limit=280):
    flat = " ".join(str(text if text is not None else "").split())
    return flat if len(flat) <= limit else flat[:limit - 3].rstrip() + "..."


def _suggest(word):
    word = str(word)
    if word.startswith("option "):
        return "options:"
    return word if word in ("ask", "explain", "options", "pick", "because", "steps", "undo") else "terms.%s" % word


def _need(store, read, item_id, kinds):
    found = cli_check.locate(read, item_id, kinds)
    if not found:
        raise ValueError(cli_check.unknown_message(store, item_id, kinds))
    return found


def _board_fields(read, fields):
    """board.json with the settings changed; only the fields of guides/settings.md, with the types of design.md 4."""
    item = read("board.json")
    item = dict(item) if isinstance(item, dict) else {"projectBoard": 1}
    for field, value in fields:
        items.check_text(field)
        items.check_text(value)
        item = boardjson.apply(item, field, value)
    return item


def _step_done_at(item, selector, now):
    """Does the step a request names carry the time of that request? Then the request was filed already."""
    steps = [s for s in (item.get("steps") or []) if isinstance(s, dict)]
    text = str(selector).strip()
    if text.startswith("#") and text[1:].isdigit(): text = text[1:]
    if text.isdigit():
        chosen = steps[int(text) - 1] if 0 < int(text) <= len(steps) else None
    else:
        low = text.casefold()
        hits = [s for s in steps if str(s.get("name") or "").strip().casefold() == low]
        if not hits: hits = [s for s in steps if str(s.get("name") or "").strip().casefold().startswith(low)]
        chosen = hits[0] if len(hits) == 1 else None
    return bool(chosen and chosen.get("done") == now)


def compute(project, store, op, args, by, read):
    now = args.get("now") or project_mod.now()
    refiled = bool(args.get("refiled"))  # a request that came back through the inbox, maybe for the second time
    wanted = args.get("expected")
    if op == "ask":
        raw = dict(args.get("raw") or {})
        if not raw.get("id"):
            raw["id"] = free_id(read, "decisions/", raw.get("ask") or "")
        check_expected(read, wanted)
        existing = read("decisions/%s.json" % raw["id"]) if isinstance(raw.get("id"), str) else None
        if (isinstance(existing, dict) and existing.get("state") != "waiting"
                and not (isinstance(raw.get("again"), str) and raw.get("again").strip())):
            answer = existing.get("answer") if isinstance(existing.get("answer"), dict) else {}
            raise ValueError("you already have an answer: %s, %s"
                             % (answer.get("words", ""), str(answer.get("at") or "")[:10]))
        item, miss = items.ask(raw, terms(store, read), now, by)
        lines = ["Saved: %s. The owner sees it in a moment." % item["id"]]
        if miss:
            lines.append(_short("Not fully explained yet: %s. Add with: board set %s %s=..."
                                % (", ".join(str(x) for x in miss), item["id"], _suggest(miss[0]))))
        if (peers := _peers(store, item, read)):
            lines.append(_short("Also open: " + "; ".join("%s: %s" % (p["id"], _short(str(p.get("ask") or ""), 60))
                                                         for p in peers[:2])))
        return {"decisions/%s.json" % item["id"]: item}, lines[:3]
    if op == "part":
        raw = dict(args.get("raw") or {})
        if not raw.get("id"):
            raw["id"] = free_id(read, "parts/", raw.get("name") or raw.get("goal") or "")
        check_expected(read, wanted)
        if "plan" in raw:
            raw["plan"] = plan(project, raw.get("plan"))
        old = read("parts/%s.json" % raw["id"]) if isinstance(raw.get("id"), str) else None
        old = old if isinstance(old, dict) else None
        item = items.part(raw, now, by, old=old)
        if old and isinstance(old.get("steps"), list):
            dones = {str(s.get("name")): s.get("done") for s in old["steps"] if isinstance(s, dict) and s.get("done")}
            for step in item["steps"]:
                if not step.get("done") and str(step.get("name")) in dones:
                    step["done"] = dones[str(step.get("name"))]
        return {"parts/%s.json" % item["id"]: item}, ["Saved: %s." % item["id"]]
    if op == "answer":
        item_id = args["id"]
        check_expected(read, wanted)
        _kind, path, item = _need(store, read, item_id, ("decision",))
        _same_question(args, item, item_id)
        old = item.get("answer") if isinstance(item.get("answer"), dict) else {}
        if refiled and old.get("at") == now and old.get("by") == by and old.get("words") == args.get("words"):
            return {}, ["Saved: %s answered." % item_id]  # filed before a refresh died; nothing left to do
        return {path: items.answer(item, args.get("option"), args.get("words"), args.get("home"), now, by)}, \
               ["Saved: %s answered." % item_id]
    if op == "set":
        item_id, fields = args["id"], args.get("fields") or []
        names = ", ".join(str(f) for f, _ in fields)
        check_expected(read, wanted)
        if item_id == "board":
            return {"board.json": _board_fields(read, fields)}, ["Saved: board %s." % names]
        kind, path, item = _need(store, read, item_id, ("decision", "part", "note"))
        if kind == "decision":
            _same_question(args, item, item_id)
        new, known = item, terms(store, read)
        for field, value in fields:
            if kind == "part" and field == "plan":
                value = plan(project, value)
            new = items.set_field(new, field, value, known_terms=known)
        if kind == "part":
            new["at"], new["by"] = now, by
        elif kind == "decision":
            new["savedAt"] = now
        return {path: new}, ["Saved: %s %s." % (item_id, names)]
    if op == "note":
        raw = {"text": args.get("text"), "kind": args.get("kind", "note")}
        check_expected(read, wanted, skip=("id",))  # a note whose id was taken meanwhile gets a new free one
        for value in (_all(store, read, "notes/").values() if refiled else []):
            if isinstance(value, dict) and value.get("text") == raw["text"] and value.get("at") == now:
                return {}, ["Saved: %s %s." % (value.get("kind", "note"), value.get("id"))]  # filed before a refresh died
        told = args.get("id") if isinstance(args.get("id"), str) and args["id"] else None
        raw["id"] = free_id(read, "notes/", raw["text"] or "", told)
        item = items.note(raw, now, by)
        return {"notes/%s.json" % item["id"]: item}, ["Saved: %s %s." % (item["kind"], item["id"])]
    if op == "bug":
        item_id, what = args["id"], args.get("what")
        check_expected(read, wanted)
        _kind, path, item = _need(store, read, item_id, ("part",))
        if not isinstance(what, str) or not what.strip():
            raise ValueError("The bug text is empty.")
        bug = {"what": what.strip(), "since": now}
        if args.get("ticket") not in (None, ""):
            bug["ticket"] = args["ticket"]
        new = items.set_field(item, "bug", bug, known_terms=None)
        new["at"], new["by"] = now, by
        return {path: new}, ["Saved: %s has a bug." % item_id]
    if op == "fix":
        item_id = args["id"]
        check_expected(read, wanted)
        _kind, path, item = _need(store, read, item_id, ("part",))
        new = items.set_field(item, "bug", None, known_terms=None)
        new["at"], new["by"] = now, by
        return {path: new}, ["Saved: %s fixed." % item_id]
    if op == "done":
        item_id, step = args["id"], args.get("step")
        check_expected(read, wanted)
        if step is None:
            found = cli_check.locate(read, item_id, ("decision",))
            if not found:
                if cli_check.locate(read, item_id, ("part",)):
                    raise UsageError("Use: board done <part> <step>")
                raise ValueError(cli_check.unknown_message(store, item_id, ("decision", "part")))
            _kind, path, item = found
            _same_question(args, item, item_id)
            if refiled and item.get("doneAt") == now:
                return {}, ["Saved: %s done." % item_id]  # filed before a refresh died; nothing left to do
            return {path: items.done(item, None, now, by)}, ["Saved: %s done." % item_id]
        _kind, path, item = _need(store, read, item_id, ("part",))
        if refiled and _step_done_at(item, step, now):
            return {}, ["Saved: %s step done." % item_id]  # filed before a refresh died; nothing left to do
        return {path: items.done(item, step, now, by)}, ["Saved: %s step done." % item_id]
    raise UsageError("Unknown operation: %s." % op)