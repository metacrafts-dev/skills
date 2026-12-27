"""Command line of the project board."""
import json, os, sys
from . import cli_check, cli_ops, items, project as project_mod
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
def _writable(store):
    try: return bool(store.writable())
    except Exception: return True
def _wake(project):
    try: from . import sync; sync.wake(project)
    except Exception: pass
def _with_revision(store, item_id, args):
    """answer, done on a question and set carry the revision of the question as it is when the command starts."""
    found = cli_check.locate(store.read, item_id, ("decision",))
    if found: args["rev"] = items.revision(found[2])
    return args
def _message(op, args): return ("%s %s" % (op, args.get("id") or (args.get("raw") or {}).get("id") or "")).strip()
def _perform(project, store, op, args, by):
    """A save from a command: into the record when git may be written, else into the inbox."""
    args = dict(args); args.setdefault("now", project_mod.now())
    if not _writable(store):
        read = store.view(store.head())  # one commit: the change and what it expected come from that same record
        changes, lines = cli_ops.compute(project, store, op, args, by, read)
        told = cli_ops.told_id(op, changes)  # the queued request carries the id the answer gave the agent
        if told and op in ("ask", "part"): args.setdefault("raw", {})["id"] = told
        elif told: args["id"] = told
        args["expected"] = cli_ops.expected(read, op, args, changes)
        from . import inbox; inbox.put(project.id, project.repo, op, args, by)
        why = getattr(store, "blocked", None)
        return ["Saved for later: %s" % why] if why else lines
    lines = store.change(lambda read: cli_ops.compute(project, store, op, args, by, read), _message(op, args))
    _wake(project); return lines
def apply(project, op, args=None, by=None, entry=None):
    """File one request that came through the inbox; this is what sync calls for every entry.

    op may be the entry itself (a dict with op, args, by and id); entry may also be given as a dict or an id.
    """
    if isinstance(op, dict):
        entry, op = op, op.get("op")
        args, by = entry.get("args"), entry.get("by")
    args = dict(args or {}); args.setdefault("now", project_mod.now())
    entry_id = entry if isinstance(entry, str) else (entry.get("id") if isinstance(entry, dict) else None)
    if op == "ok":
        ids = args.get("ids") or ([args.get("id")] if args.get("id") else [])
        if not isinstance(ids, list): ids = list(ids)
        if ids: cli_check.stamp(project, ids, args["now"], by)
        return ["Saved: %s checked." % args["id"]] if args.get("id") else ["Saved: check stamps."]
    from . import store as store_mod
    store = store_mod.Store(project)
    if entry_id and store.filed(entry_id):  # filed before a refresh died: done, without a second save
        return ["Already filed: %s." % entry_id]
    def write(read):
        changes, lines = cli_ops.compute(project, store, op, args, by, read)
        if not entry_id:
            return changes, lines
        filed = cli_ops.filed_request(read, entry_id, changes, args["now"])  # the same commit says it was filed
        return dict(changes, **{"requests.json": filed}), lines
    return store.change(write, _message(op, args))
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
    args = _with_revision(store, pos[0], {"id": pos[0], "option": pos[1], "words": opts["--words"], "home": opts.get("--home")})
    return _saved(project, store, "answer", args, project_mod.tool())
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
    fields = [_assignment(text) for text in rest[1:]]; project, store = _context()
    if rest[0] == "board":  # push=false is read as the boolean false, not as the word
        def _value(field, value):
            if field == "push" and isinstance(value, str) and value.strip().lower() in ("true", "false"):
                return {"true": True, "false": False}[value.strip().lower()]
            if field == "name" and isinstance(value, str) and len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                return value[1:-1]
            return value
        fields = [(field, _value(field, value)) for field, value in fields]
    return _saved(project, store, "set", _with_revision(store, rest[0], {"id": rest[0], "fields": fields}), project_mod.tool())
def _cmd_note(rest):
    usage = 'Usage: board note [--task] "text"'; pos, opts, flags = _args(rest, (), ("--task",), usage); _require(len(pos) == 1, usage)
    project, store = _context(); return _saved(project, store, "note", {"text": pos[0], "kind": "task" if "--task" in flags else "note"}, project_mod.tool())
def _cmd_bug(rest):
    usage = 'Usage: board bug <part> "what" [--ticket N]'; pos, opts, flags = _args(rest, ("--ticket",), (), usage); _require(len(pos) == 2, usage)
    project, store = _context(); return _saved(project, store, "bug", {"id": pos[0], "what": pos[1], "ticket": opts.get("--ticket")}, project_mod.tool())
def _cmd_fix(rest):
    _require(len(rest) == 1, "Usage: board fix <part>"); project, store = _context(); return _saved(project, store, "fix", {"id": rest[0]}, project_mod.tool())
def _done_hint(store):
    """The one line after a step was marked done: done means merged, built is not enough."""
    board = store.read("board.json")
    main = board.get("mainRef") if isinstance(board, dict) and isinstance(board.get("mainRef"), str) and board.get("mainRef").strip() else None
    return "A step counts as done when it is merged into %s. Only built? Take the mark away: board set <part> steps:=..." % (main or "the main branch")

def _cmd_done(rest):
    _require(len(rest) in (1, 2), "Usage: board done <id> | board done <part> <step>"); project, store = _context()
    args = {"id": rest[0], "step": rest[1] if len(rest) == 2 else None}
    if len(rest) == 1: args = _with_revision(store, rest[0], args)
    code = _saved(project, store, "done", args, project_mod.tool())
    if len(rest) == 2: _emit(_done_hint(store))
    return code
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
    if rest and rest[0] == "inbox":
        _emit_lines(cli_check.inbox_lines(project)); return 0
    if not rest:
        decisions = [v for v in cli_ops.snapshot(store, "decisions/").values() if isinstance(v, dict)]; parts = [v for v in cli_ops.snapshot(store, "parts/").values() if isinstance(v, dict)]
        print("Questions: %d waiting, %d answered." % (len([d for d in decisions if d.get("state") == "waiting"]), len([d for d in decisions if d.get("state") == "answered"])))
        print("Parts: %d." % len(parts)); return 0
    item_id = rest[0]
    if item_id == "board": item = store.read("board.json")
    else: found = cli_check.locate(store.read, item_id, ("decision", "part", "note")); _require(bool(found), cli_check.unknown_message(store, item_id), 1); item = found[2]
    print(json.dumps(item, sort_keys=True, ensure_ascii=False)); return 0
def _cmd_retry(rest):
    _require(len(rest) == 1, "Usage: board retry <id>"); project, _store = _context()
    from . import inbox
    if not inbox.retry(project.id, rest[0]): raise Stop("No refused request %s in the inbox." % rest[0], 1)
    print("Back in the inbox: %s. It is filed with the next refresh." % rest[0]); return 0
def _cmd_setup(rest):
    _require(not rest, "Usage: board setup"); _require(bool(project_mod.find(os.getcwd())), OUTSIDE, 1)
    from . import setup
    try: lines = setup.run(os.getcwd())
    except Exception as exc: raise Stop("Refused: %s" % exc, 1)
    _emit_lines(lines if isinstance(lines, list) else [str(lines)]); return 0
def _cmd_sync(rest):
    usage = "Usage: board sync [--all] [--force]"; pos, opts, flags = _args(rest, (), ("--all", "--force", "--timer"), usage); _require(not pos, usage)
    from . import sync
    try:
        if "--all" in flags: sync.sync_all()
        else:
            project = project_mod.find(os.getcwd()); _require(bool(project), OUTSIDE, 1)
            timer = {"from_timer": True} if "--timer" in flags else {}  # set by sync --all for its own children
            result = sync.sync(project, project_mod.tool(), force="--force" in flags, **timer)
            if isinstance(result, str) and result: _emit(result)
            if timer and result.get("ok") is False: return 1
    except Stop: raise
    except Exception as exc: raise Stop("Refused: %s" % exc, 1)
    return 0
def _cmd_share(rest):
    usage = "Usage: board share [--tailscale [--port N]] [--off]"
    pos, opts, flags = _args(rest, ("--port",), ("--off", "--tailscale"), usage); _require(not pos, usage)
    _require("--port" not in opts or "--tailscale" in flags, usage)
    try: port = int(opts.get("--port", 8088))
    except ValueError: raise Stop("--port needs a number.", 2)
    _require(1 <= port <= 65535, "The port must be 1-65535."); _require(bool(project_mod.find(os.getcwd())), OUTSIDE, 1)
    from . import share
    try:
        if "--tailscale" in flags: lines = share.tailscale(port=port, off="--off" in flags)
        else: lines = share.share(off="--off" in flags)
    except Stop: raise
    except Exception as exc: raise Stop("Refused: %s" % exc, 1)
    _emit_lines(lines if isinstance(lines, list) else ([str(lines)] if lines is not None else [])); return 0
def _cmd_serve(rest):
    """Hidden, like _adapter: the page server the share unit runs; not in the help."""
    _require(len(rest) == 1 and rest[0].isdigit(), "Usage: board _serve <port>", 2)
    from . import web
    web.serve(int(rest[0])); return 0
def _cmd_remove(rest):
    """Closing a project: the registration and the state folder go, the branch in the repository stays.

    The last project also ends the board's own leftovers: the timer and everything sharing started.
    """
    _require(len(rest) <= 1, "Usage: board remove [<id>]")
    if rest: item_id = rest[0]
    else: project = project_mod.find(os.getcwd()); _require(bool(project), OUTSIDE, 1); item_id = project.id
    _require(project_mod.remove(item_id), "Not registered: %s." % item_id, 1)
    print("Removed: %s. Its state folder is gone; the board branch stays in the repository." % item_id)
    folder = os.path.join(project_mod.paths()["home"], "projects")
    try: names = os.listdir(folder)
    except OSError: names = []
    if not any(name.endswith(".json") for name in names):  # an unreadable registration still counts
        from . import share as share_mod, timer
        note = [line for line in share_mod.teardown() if not line.startswith("nothing to stop")]
        if timer.remove() == "removed": note.append("removed the timer")
        for line in note: print(line)
    return 0
def _cmd_where(rest):
    """The address when the page is shared, and always the file to open."""
    _require(not rest, "Usage: board where"); project, store = _context(); address = None
    for path in (os.path.join(project.home, "tunnel.json"), os.path.join(project.state_dir, "share.json"),
                 os.path.join(project.home, "share.json")):
        data = project_mod.read_json(path, None)
        if isinstance(data, dict):
            value = data.get("url") or data.get("address") or data.get("site")
            if isinstance(value, str) and value.strip(): address = value.strip(); break
    if address: print(address)
    print("file://" + os.path.join(project.site_dir, "index.html")); return 0
def _dispatch(args):
    if not args or args[0] in ("help", "-h", "--help"): return _help()
    cmd, rest = args[0], args[1:]
    if cmd == "_serve": return _cmd_serve(rest)
    table = {"ask": _cmd_ask, "part": _cmd_part, "answer": _cmd_answer, "set": _cmd_set, "note": _cmd_note, "bug": _cmd_bug, "fix": _cmd_fix, "done": _cmd_done, "ok": _cmd_ok, "check": _cmd_check, "show": _cmd_show, "retry": _cmd_retry, "setup": _cmd_setup, "sync": _cmd_sync, "share": _cmd_share, "remove": _cmd_remove, "where": _cmd_where}
    if cmd not in table: raise Stop("Unknown command: %s. Run: board help" % cmd, 2)
    return table[cmd](rest)
def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    try: return _dispatch(args)
    except Stop as exc: _emit(exc.msg); return exc.code
    except cli_ops.UsageError as exc: _emit(str(exc)); return 2
    except ValueError as exc: _emit(str(exc)); return 1
    except (OSError, RuntimeError) as exc: _emit("Refused: %s" % exc); return 1
if __name__ == "__main__": sys.exit(main())
