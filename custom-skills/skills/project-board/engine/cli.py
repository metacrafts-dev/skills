"""Command line of the project board."""
import inspect, json, os, re, sys
from . import cli_check, items, project as project_mod
OUTSIDE = "This folder is in no git repository."
NO_BOARD = "This project has no board yet. Run: board setup"
class Stop(Exception):
    def __init__(self, message, code=1): super().__init__(message); self.msg = message; self.code = code
def _emit(text):
    for line in (str(text).splitlines() if text is not None else []): print(line)
def _emit_lines(lines):
    for line in lines or []: _emit(line)
def _require(ok, message, code=2):
    if not ok: raise Stop(message, code)
def _args(rest, valued=(), flags=(), usage="Wrong usage."):
    pos, opts, seen, i = [], {}, set(), 0
    while i < len(rest):
        arg = rest[i]
        if arg in flags: seen.add(arg)
        elif arg in valued:
            i += 1
            if i >= len(rest): raise Stop("%s needs a value." % arg, 2)
            opts[arg] = rest[i]
        elif arg.startswith("--") and "=" in arg and arg.split("=", 1)[0] in valued:
            key, value = arg.split("=", 1); opts[key] = value
        elif arg.startswith("-") and arg != "-": raise Stop(usage, 2)
        else: pos.append(arg)
        i += 1
    return pos, opts, seen
def _form(name):
    root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    with open(os.path.join(root, "forms", name), "r", encoding="utf-8") as handle: return handle.read()
def _help():
    text = _form("note.md"); sys.stdout.write(text if text.endswith("\n") else text + "\n"); return 0
def _snapshot(store, prefix): return cli_check.snapshot(store, prefix)
def _taken(store, prefix): return {p[len(prefix):-5] for p in _snapshot(store, prefix) if isinstance(p, str) and p.startswith(prefix) and p.endswith(".json")}
def _terms(store):
    return {v["word"].strip(): (v.get("meaning") if isinstance(v.get("meaning"), str) else "") for v in _snapshot(store, "terms/").values() if isinstance(v, dict) and isinstance(v.get("word"), str) and v["word"].strip()}
def _unique(store, prefix, text): return items.unique_id(items.make_id(text, "item"), _taken(store, prefix))
def _plan(project, value):
    if not isinstance(value, str): return value
    text = value.strip()
    if not text: return None
    if re.match(r"^.+:.+@[0-9a-fA-F]{4,40}$", text): return text
    if ":" not in text: return text
    ref, path = text.split(":", 1); sha = project_mod.git(project, "rev-parse", "%s:%s" % (ref, path), check=False)
    return "%s:%s@%s" % (ref, path, sha[:8]) if re.match(r"^[0-9a-f]{7,40}$", sha) else text
def _about_keys(value):
    keys = set()
    for entry in value if isinstance(value, list) else []:
        if isinstance(entry, dict):
            label, url = str(entry.get("label") or entry.get("id") or ""), str(entry.get("url") or "")
            if label or url: keys.add((label.casefold(), url.casefold()))
            if label: keys.add(label.casefold())
        elif isinstance(entry, str) and entry.strip(): keys.add(entry.strip().casefold())
    return keys
def _peers(store, item):
    if not (mine := _about_keys(item.get("about"))): return []
    found = [v for v in _snapshot(store, "decisions/").values() if isinstance(v, dict) and v.get("id") != item.get("id") and v.get("state") == "waiting" and mine & _about_keys(v.get("about"))]
    return sorted(found, key=lambda row: str(row.get("asked") or ""))[:2]
def _short(text, limit=280):
    flat = " ".join(str(text if text is not None else "").split()); return flat if len(flat) <= limit else flat[:limit - 3].rstrip() + "..."
def _suggest(word):
    word = str(word); return "options:" if word.startswith("option ") else (word if word in ("ask", "explain", "options", "pick", "because", "steps", "undo") else "terms.%s" % word)
def _need(store, read, item_id, kinds):
    found = cli_check.locate(read, item_id, kinds); _require(bool(found), cli_check.unknown_message(store, item_id, kinds), 1); return found
def _compute(project, store, op, args, by, read):
    now = args.get("now") or project_mod.now()
    if op == "ask":
        raw = dict(args.get("raw") or {})
        if not raw.get("id"): raw["id"] = _unique(store, "decisions/", raw.get("ask") or "")
        existing = read("decisions/%s.json" % raw["id"]) if isinstance(raw.get("id"), str) else None
        if isinstance(existing, dict) and existing.get("state") != "waiting" and not (isinstance(raw.get("again"), str) and raw.get("again").strip()):
            answer = existing.get("answer") if isinstance(existing.get("answer"), dict) else {}
            raise Stop("you already have an answer: %s, %s" % (answer.get("words", ""), str(answer.get("at") or "")[:10]), 1)
        item, miss = items.ask(raw, _terms(store), now, by)
        lines = ["Saved: %s. The owner sees it in a moment." % item["id"]]
        if miss: lines.append(_short("Not fully explained yet: %s. Add with: board set %s %s=..." % (", ".join(str(x) for x in miss), item["id"], _suggest(miss[0]))))
        if (peers := _peers(store, item)): lines.append(_short("Also open: " + "; ".join("%s: %s" % (p["id"], _short(str(p.get("ask") or ""), 60)) for p in peers[:2])))
        return {"decisions/%s.json" % item["id"]: item}, lines[:3]
    if op == "part":
        raw = dict(args.get("raw") or {})
        if not raw.get("id"): raw["id"] = _unique(store, "parts/", raw.get("name") or raw.get("goal") or "")
        if "plan" in raw: raw["plan"] = _plan(project, raw.get("plan"))
        old = read("parts/%s.json" % raw["id"]) if isinstance(raw.get("id"), str) else None
        item = items.part(raw, now, by)
        if isinstance(old, dict) and isinstance(old.get("steps"), list):
            dones = {str(s.get("name")): s.get("done") for s in old["steps"] if isinstance(s, dict) and s.get("done")}
            for step in item["steps"]:
                if not step.get("done") and str(step.get("name")) in dones: step["done"] = dones[str(step.get("name"))]
        return {"parts/%s.json" % item["id"]: item}, ["Saved: %s." % item["id"]]
    if op == "answer":
        item_id = args["id"]; kind, path, item = _need(store, read, item_id, ("decision",))
        return {path: items.answer(item, args.get("option"), args.get("words"), args.get("home"), now, by)}, ["Saved: %s answered." % item_id]
    if op == "set":
        item_id = args["id"]; fields = args.get("fields") or []; names = ", ".join(str(f) for f, _ in fields)
        if item_id == "board":
            item = read("board.json"); item = dict(item) if isinstance(item, dict) else {"projectBoard": 1}
            for field, value in fields:
                if field in ("id", "projectBoard"): raise Stop("Field %s cannot be changed." % field, 1)
                items.check_text(field); items.check_text(value); item[field] = value
            return {"board.json": item}, ["Saved: board %s." % names]
        kind, path, item = _need(store, read, item_id, ("decision", "part", "note")); new = item; known = _terms(store)
        for field, value in fields:
            if kind == "part" and field == "plan": value = _plan(project, value)
            new = items.set_field(new, field, value, known_terms=known)
        if kind == "part": new["at"] = now; new["by"] = by
        return {path: new}, ["Saved: %s %s." % (item_id, names)]
    if op == "note":
        raw = {"text": args.get("text"), "kind": args.get("kind", "note")}; raw["id"] = _unique(store, "notes/", raw["text"] or "")
        item = items.note(raw, now, by)
        return {"notes/%s.json" % item["id"]: item}, ["Saved: %s %s." % (item["kind"], item["id"])]
    if op == "bug":
        item_id = args["id"]; kind, path, item = _need(store, read, item_id, ("part",)); what = args.get("what")
        if not isinstance(what, str) or not what.strip(): raise Stop("The bug text is empty.", 1)
        bug = {"what": what.strip(), "since": now}
        if args.get("ticket") not in (None, ""): bug["ticket"] = args["ticket"]
        new = items.set_field(item, "bug", bug, known_terms=None); new["at"] = now; new["by"] = by
        return {path: new}, ["Saved: %s has a bug." % item_id]
    if op == "fix":
        item_id = args["id"]; kind, path, item = _need(store, read, item_id, ("part",))
        new = items.set_field(item, "bug", None, known_terms=None); new["at"] = now; new["by"] = by
        return {path: new}, ["Saved: %s fixed." % item_id]
    if op == "done":
        item_id = args["id"]; step = args.get("step")
        if step is None:
            found = cli_check.locate(read, item_id, ("decision",))
            if not found:
                if cli_check.locate(read, item_id, ("part",)): raise Stop("Use: board done <part> <step>", 2)
                raise Stop(cli_check.unknown_message(store, item_id, ("decision", "part")), 1)
            kind, path, item = found
            return {path: items.done(item, None, now, by)}, ["Saved: %s done." % item_id]
        kind, path, item = _need(store, read, item_id, ("part",))
        return {path: items.done(item, step, now, by)}, ["Saved: %s step done." % item_id]
    raise Stop("Unknown operation: %s." % op, 2)
def _writable(store):
    try: return bool(store.writable())
    except Exception: return True
def _wake(project):
    try: from . import sync; sync.wake(project)
    except Exception: pass
def _message(op, args): return ("%s %s" % (op, args.get("id") or (args.get("raw") or {}).get("id") or "")).strip()
def _perform(project, store, op, args, by):
    args = dict(args); args.setdefault("now", project_mod.now())
    if not _writable(store):
        changes, lines = _compute(project, store, op, args, by, store.read)
        from . import inbox; inbox.put(project.id, project.repo, op, args, by); return lines
    lines = store.change(lambda read: _compute(project, store, op, args, by, read), _message(op, args))
    _wake(project); return lines
def apply(project, op, args, by):
    args = dict(args or {}); args.setdefault("now", project_mod.now())
    if op == "ok":
        ids = args.get("ids") or ([args.get("id")] if args.get("id") else [])
        if not isinstance(ids, list): ids = list(ids)
        if ids: cli_check.stamp(project, ids, args["now"], by)
        return ["Saved: %s checked." % args["id"]] if args.get("id") else ["Saved: check stamps."]
    from . import store as store_mod
    store = store_mod.Store(project)
    return store.change(lambda read: _compute(project, store, op, args, by, read), _message(op, args))
def _saved(project, store, op, args, by): _emit_lines(_perform(project, store, op, args, by)); return 0
def _context(require_board=True):
    project = project_mod.find(os.getcwd())
    if not project: raise Stop(OUTSIDE, 1)
    if not require_board: return project, None
    from . import store as store_mod; store = store_mod.Store(project)
    if not store.branch() or store.read("board.json") is None: raise Stop(NO_BOARD, 1)
    return project, store
def _read_source(source):
    if source == "-":
        try: tty = sys.stdin is not None and sys.stdin.isatty()
        except Exception: tty = False
        if tty: raise Stop("Reading from a terminal is not supported. Pipe the form or give a file.", 2)
        try: return sys.stdin.read() if sys.stdin is not None else ""
        except Exception: return ""
    try:
        with open(source, "r", encoding="utf-8") as handle: return handle.read()
    except OSError as exc: raise Stop("Cannot read %s: %s" % (source, exc.strerror or exc), 1)
def _parse_json(text):
    try: return json.loads(text)
    except ValueError as exc: raise Stop("Invalid JSON: %s" % exc, 1)
def _cmd_ask(rest):
    usage = "Usage: board ask [--action] [file|-]"; pos, opts, flags = _args(rest, (), ("--action",), usage); _require(len(pos) <= 1, usage)
    if not pos: text = _form("action.json" if "--action" in flags else "decision.json"); sys.stdout.write(text if text.endswith("\n") else text + "\n"); print("Save it with: %s - <<'END' ... END" % ("board ask --action" if "--action" in flags else "board ask")); return 0
    raw = _parse_json(_read_source(pos[0])); _require(isinstance(raw, dict), "The form must be a JSON object.", 1)
    if "--action" in flags: raw["kind"] = "action"
    project, store = _context(); return _saved(project, store, "ask", {"raw": raw}, project_mod.tool())
def _cmd_part(rest):
    usage = "Usage: board part [file|-]"; pos, opts, flags = _args(rest, (), (), usage); _require(len(pos) <= 1, usage)
    if not pos: text = _form("part.json"); sys.stdout.write(text if text.endswith("\n") else text + "\n"); print("Save it with: board part - <<'END' ... END"); return 0
    raw = _parse_json(_read_source(pos[0])); _require(isinstance(raw, dict), "The form must be a JSON object.", 1)
    project, store = _context(); return _saved(project, store, "part", {"raw": raw}, project_mod.tool())
def _cmd_answer(rest):
    usage = 'Usage: board answer <id> <option|-> --words "..." [--home <place>]'; pos, opts, flags = _args(rest, ("--words", "--home"), (), usage)
    _require(len(pos) == 2, usage); _require("--words" in opts, "--words is required."); project, store = _context()
    return _saved(project, store, "answer", {"id": pos[0], "option": pos[1], "words": opts["--words"], "home": opts.get("--home")}, project_mod.tool())
def _assignment(text):
    _require("=" in text, "Use field=value or field:=<json>.")
    index = text.index("=")
    if index > 0 and text[index - 1] == ":":
        field, raw = text[:index - 1].strip(), text[index + 1:]
        try: value = json.loads(raw)
        except ValueError: raise Stop("Invalid JSON for %s." % field, 1)
    else: field, value = text[:index].strip(), text[index + 1:]
    _require(bool(field), "The field name is empty."); return field, value
def _cmd_set(rest):
    _require(len(rest) >= 2, "Usage: board set <id> <field>=<value> ...")
    fields = [_assignment(text) for text in rest[1:]]; project, store = _context(); return _saved(project, store, "set", {"id": rest[0], "fields": fields}, project_mod.tool())
def _cmd_note(rest):
    usage = 'Usage: board note [--task] "text"'; pos, opts, flags = _args(rest, (), ("--task",), usage); _require(len(pos) == 1, usage)
    project, store = _context(); return _saved(project, store, "note", {"text": pos[0], "kind": "task" if "--task" in flags else "note"}, project_mod.tool())
def _cmd_bug(rest):
    usage = 'Usage: board bug <part> "what" [--ticket N]'; pos, opts, flags = _args(rest, ("--ticket",), (), usage); _require(len(pos) == 2, usage)
    project, store = _context(); return _saved(project, store, "bug", {"id": pos[0], "what": pos[1], "ticket": opts.get("--ticket")}, project_mod.tool())
def _cmd_fix(rest):
    _require(len(rest) == 1, "Usage: board fix <part>"); project, store = _context(); return _saved(project, store, "fix", {"id": rest[0]}, project_mod.tool())
def _cmd_done(rest):
    _require(len(rest) in (1, 2), "Usage: board done <id> | board done <part> <step>"); project, store = _context(); return _saved(project, store, "done", {"id": rest[0], "step": rest[1] if len(rest) == 2 else None}, project_mod.tool())
def _cmd_ok(rest):
    _require(len(rest) == 1, "Usage: board ok <id>"); item_id = rest[0]; project, store = _context()
    _require(bool(cli_check.locate(store.read, item_id, ("decision", "part"))), cli_check.unknown_message(store, item_id, ("decision", "part")), 1)
    now, by = project_mod.now(), project_mod.tool()
    if not _writable(store):
        from . import inbox
        inbox.put(project.id, project.repo, "ok", {"ids": [item_id], "id": item_id, "now": now}, by)
    else: cli_check.stamp(project, [item_id], now, by); _wake(project)
    _emit("Saved: %s checked." % item_id); return 0
def _cmd_check(rest):
    _require(not rest, "Usage: board check"); project, store = _context(); _emit_lines(cli_check.run(project, store, now=project_mod.now(), by=project_mod.tool())); return 0
def _cmd_show(rest):
    _require(len(rest) <= 1, "Usage: board show [<id>]"); project, store = _context()
    if not rest:
        decisions = [v for v in _snapshot(store, "decisions/").values() if isinstance(v, dict)]; parts = [v for v in _snapshot(store, "parts/").values() if isinstance(v, dict)]
        print("Questions: %d waiting, %d answered." % (len([d for d in decisions if d.get("state") == "waiting"]), len([d for d in decisions if d.get("state") == "answered"])))
        print("Parts: %d." % len(parts)); return 0
    item_id = rest[0]
    if item_id == "board": item = store.read("board.json")
    else: found = cli_check.locate(store.read, item_id, ("decision", "part", "note")); _require(bool(found), cli_check.unknown_message(store, item_id), 1); item = found[2]
    print(json.dumps(item, sort_keys=True, ensure_ascii=False)); return 0
def _cmd_setup(rest):
    _require(not rest, "Usage: board setup"); _require(bool(project_mod.find(os.getcwd())), OUTSIDE, 1)
    from . import setup
    try: lines = setup.run(os.getcwd())
    except Exception as exc: raise Stop("Refused: %s" % exc, 1)
    _emit_lines(lines if isinstance(lines, list) else [str(lines)]); return 0
def _cmd_sync(rest):
    usage = "Usage: board sync [--all] [--force]"; pos, opts, flags = _args(rest, (), ("--all", "--force"), usage); _require(not pos, usage)
    from . import sync
    try:
        if "--all" in flags: sync.sync_all()
        else:
            project = project_mod.find(os.getcwd()); _require(bool(project), OUTSIDE, 1)
            result = sync.sync(project, project_mod.tool(), force="--force" in flags)
            if isinstance(result, str) and result: _emit(result)
    except Stop: raise
    except Exception as exc: raise Stop("Refused: %s" % exc, 1)
    return 0
def _cmd_share(rest):
    usage = "Usage: board share [--off] [--port N]"; pos, opts, flags = _args(rest, ("--port",), ("--off",), usage); _require(not pos, usage)
    try: port = int(opts.get("--port", 8088))
    except ValueError: raise Stop("--port needs a number.", 2)
    _require(1 <= port <= 65535, "The port must be 1-65535."); _require(bool(project_mod.find(os.getcwd())), OUTSIDE, 1)
    from . import share
    try:
        if "--off" in flags:
            if hasattr(share, "off"): lines = share.off()
            elif "off" in inspect.signature(share.share).parameters: lines = share.share(port=port, off=True)
            elif "on" in inspect.signature(share.share).parameters: lines = share.share(port=port, on=False)
            else: lines = share.share(port=port, off=True)
        else: lines = share.share(port=port)
    except Stop: raise
    except Exception as exc: raise Stop("Refused: %s" % exc, 1)
    _emit_lines(lines if isinstance(lines, list) else ([str(lines)] if lines is not None else [])); return 0
def _cmd_remove(rest):
    _require(len(rest) <= 1, "Usage: board remove [<id>]")
    if rest: item_id = rest[0]; _require(project_mod.remove(item_id), "Not registered: %s." % item_id, 1)
    else: project = project_mod.find(os.getcwd()); _require(bool(project), OUTSIDE, 1); item_id = project.id; project_mod.remove(item_id)
    print("Removed: %s." % item_id); return 0
def _cmd_where(rest):
    _require(not rest, "Usage: board where"); project, store = _context(); address = None
    for path in (os.path.join(project.state_dir, "share.json"), os.path.join(project.home, "share.json")):
        data = project_mod.read_json(path, None)
        if isinstance(data, dict):
            value = data.get("url") or data.get("address") or data.get("site")
            if isinstance(value, str) and value.strip(): address = value.strip(); break
    print(address or ("file://" + os.path.join(project.site_dir, "index.html"))); return 0
def _dispatch(args):
    if not args or args[0] in ("help", "-h", "--help"): return _help()
    cmd, rest = args[0], args[1:]
    table = {"ask": _cmd_ask, "part": _cmd_part, "answer": _cmd_answer, "set": _cmd_set, "note": _cmd_note, "bug": _cmd_bug, "fix": _cmd_fix, "done": _cmd_done, "ok": _cmd_ok, "check": _cmd_check, "show": _cmd_show, "setup": _cmd_setup, "sync": _cmd_sync, "share": _cmd_share, "remove": _cmd_remove, "where": _cmd_where}
    if cmd not in table: raise Stop("Unknown command: %s. Run: board help" % cmd, 2)
    return table[cmd](rest)
def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    try: return _dispatch(args)
    except Stop as exc: _emit(exc.msg); return exc.code
    except ValueError as exc: _emit(str(exc)); return 1
    except (OSError, RuntimeError) as exc: _emit("Refused: %s" % exc); return 1
if __name__ == "__main__": sys.exit(main())
