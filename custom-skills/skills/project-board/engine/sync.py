"""One refresh of a project: lock, inbox, exchange, adapters, build, changes, render, ring."""
import fcntl, importlib, json, os, queue, subprocess, sys, threading, time
from datetime import datetime, timedelta, timezone
from . import project as P
ADAPTER_TIMEOUT, MAX_WORKERS, PROJECT_TIME, KEEP_IDS, CHANGE_DAYS = 25, 4, 90, 500, 14
def _when(text):
    if not isinstance(text, str): return None
    try: moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError: return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
def _state(found):
    os.makedirs(found.state_dir, mode=0o700, exist_ok=True)
    try: os.chmod(found.state_dir, 0o700)
    except OSError: pass
    return found.state_dir
def _again(found): return os.path.join(found.state_dir, "again")
def _touch_again(found):
    _state(found)
    with open(_again(found), "w", encoding="utf-8") as handle: handle.write(P.now() + "\n")
def _remove_again(found):
    try: os.unlink(_again(found))
    except OSError: pass
def _lock(found):
    fd = os.open(os.path.join(_state(found), "lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except OSError:
        os.close(fd); return None
def _unlock(fd):
    try: fcntl.flock(fd, fcntl.LOCK_UN)
    finally: os.close(fd)
def wake(found):
    """Write again and start a background refresh without making any tool wait."""
    try: _touch_again(found)
    except OSError: return
    board = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "board")
    cwd = found.repo if found.repo and os.path.isdir(found.repo) else found.common
    try:
        subprocess.Popen([sys.executable, board, "sync"], cwd=cwd or None, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                         env=os.environ.copy(), close_fds=True)
    except Exception: pass
def _adapters():
    folder = os.path.join(os.path.dirname(os.path.realpath(__file__)), "adapters")
    out = []
    try: names = sorted(os.listdir(folder))
    except OSError: return out
    for filename in names:
        if not filename.endswith(".py") or filename.startswith("_"): continue
        try: mod = importlib.import_module("engine.adapters." + filename[:-3])
        except Exception: continue
        if hasattr(mod, "collect") and hasattr(mod, "detect"): out.append(mod)
    return out
def _name(mod):
    raw = str(getattr(mod, "NAME", None) or getattr(mod, "__name__", "adapter").rsplit(".", 1)[-1] or "adapter")
    return "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in raw) or "adapter"
def _source_path(found, name): return os.path.join(found.state_dir, "sources", name + ".json")
def _read_source(found, name):
    data = P.read_json(_source_path(found, name), None)
    if not isinstance(data, dict): return None
    facts = data.get("facts")
    note = data.get("note") if isinstance(data.get("note"), str) else ""
    return {"facts": facts if isinstance(facts, dict) else {}, "at": data.get("at"), "ok": data.get("ok") is not False, "note": note}
def _write_source(found, name, data):
    path = _source_path(found, name)
    if P.read_json(path, None) != data: P.write_json(path, data)
def _drop_source(found, name):
    try: os.unlink(_source_path(found, name))
    except OSError: pass
def _plan(found, board, force, now_text):
    cfg = board.get("adapters") if isinstance(board.get("adapters"), dict) else {}
    now_dt = _when(now_text) or datetime.now(timezone.utc)
    entries, tasks = [], []
    for mod in _adapters():
        name = _name(mod)
        raw = cfg.get(name) if isinstance(cfg.get(name), dict) else {}
        settings = dict(board); settings.update(raw)
        explicit = bool(raw["on"]) if "on" in raw and raw["on"] is not None else None
        old = _read_source(found, name)
        if explicit is False:
            _drop_source(found, name); continue
        try: every = float(getattr(mod, "EVERY", 600))
        except (TypeError, ValueError): every = 600
        at = _when(old.get("at")) if old else None
        due = bool(force or old is None or at is None or (now_dt - at).total_seconds() >= every)
        entry = {"name": name, "mod": mod, "settings": settings, "explicit": explicit, "old": old}
        entries.append(entry)
        if due: tasks.append(entry)
    return entries, tasks
def _run_tasks(found, tasks, deadline):
    results, pending, active, inbox = {}, list(tasks), [], queue.Queue()
    def work(task):
        mod = task["mod"]
        try:
            if task["explicit"] is None and not bool(mod.detect(found, task["settings"])):
                inbox.put((task["name"], {"active": False})); return
            before = task["old"].get("facts") if task["old"] else None
            facts = mod.collect(found, task["settings"], before)
            if not isinstance(facts, dict): raise ValueError("facts must be a dict")
            inbox.put((task["name"], {"active": True, "facts": facts}))
        except BaseException as exc: inbox.put((task["name"], {"error": str(exc) or exc.__class__.__name__}))
    while pending or active:
        moment = time.monotonic()
        while pending and len(active) < MAX_WORKERS and moment < deadline:
            task = pending.pop(0); task["start"] = moment
            task["thread"] = threading.Thread(target=work, args=(task,), daemon=True)
            task["thread"].start(); active.append(task)
        while True:
            try: name, payload = inbox.get_nowait()
            except queue.Empty: break
            if name not in results: results[name] = payload
        moment = time.monotonic()
        for task in list(active):
            name = task["name"]
            if name in results: active.remove(task); continue
            if moment >= min(task["start"] + ADAPTER_TIMEOUT, deadline):
                timed = moment - task["start"] >= ADAPTER_TIMEOUT
                results[name] = {"error": ("timed out after %d s" % ADAPTER_TIMEOUT) if timed else "out of time"}
                active.remove(task)
        if not active and pending and time.monotonic() >= deadline:
            for task in pending: results[task["name"]] = {"error": "out of time"}
            pending = []; break
        if active: time.sleep(0.03)
    return results
def _collect(found, board, force, now_text, deadline):
    entries, tasks = _plan(found, board, force, now_text)
    finished = _run_tasks(found, tasks, deadline)
    active = {}
    task_names = {task["name"] for task in tasks}
    for entry in entries:
        name, old = entry["name"], entry["old"]
        if name in task_names:
            result = finished.get(name, {"error": "no answer"})
            if result.get("active") is False:
                _drop_source(found, name); continue
            if "error" in result:
                source = {"facts": old.get("facts") if old else {}, "at": old.get("at") if old else None,
                          "ok": False, "note": result["error"]}
            else:
                source = {"facts": result["facts"], "at": now_text, "ok": True, "note": ""}
            _write_source(found, name, source)
        else:
            if old is None: continue
            source = old
        active[name] = source
    return active
def _apply_inbox(found, by):
    from . import cli, inbox
    try: entries = inbox.take(found.id)
    except Exception: return
    for entry in entries:
        op = entry.get("op")
        args = entry.get("args") if isinstance(entry.get("args"), dict) else {}
        sender = entry.get("by") or by
        try:
            if op == "setup":
                from . import setup
                path = args.get("path") or args.get("repo") or entry.get("repo")
                if path: setup.run(path)
            else: cli.apply(found, op, args, sender)
        except Exception: pass
def _changes_path(found): return os.path.join(found.state_dir, "changes.jsonl")
def _append_changes(found, changes, now_text):
    path, entries = _changes_path(found), []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                try: value = json.loads(line)
                except ValueError: continue
                if isinstance(value, dict): entries.append(value)
    except OSError: pass
    seen = {str(item.get("id")) for item in entries[-KEEP_IDS:] if item.get("id") not in (None, "")}
    added = []
    for item in changes or []:
        if not isinstance(item, dict): continue
        ident = item.get("id")
        if ident not in (None, "") and str(ident) in seen: continue
        if ident not in (None, ""): seen.add(str(ident))
        added.append(item)
    if added:
        os.makedirs(found.state_dir, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            for item in added: handle.write(json.dumps(item, sort_keys=True, ensure_ascii=False) + "\n")
    cutoff = (_when(now_text) or datetime.now(timezone.utc)) - timedelta(days=CHANGE_DAYS)
    recent = [(moment, item) for item in entries + added for moment in [_when(item.get("at"))] if moment and moment >= cutoff]
    recent.sort(key=lambda pair: pair[0], reverse=True)
    keys = ("at", "kind", "part", "text", "label", "url")
    return [{key: item.get(key) for key in keys} for _moment, item in recent]
def _round(found, by, force, deadline):
    _apply_inbox(found, by)
    from . import store as store_mod
    store = store_mod.Store(found)
    exchange = store.exchange()
    if not store.branch():
        result = {"ok": False, "at": P.now(), "note": "This project has no board yet. Run: board setup"}
        P.write_json(os.path.join(found.state_dir, "sync.json"), result); return result
    record = store.all()
    board = record.get("board.json") if isinstance(record.get("board.json"), dict) else {}
    now_text = P.now()
    active = _collect(found, board, force, now_text, deadline)
    checks = P.read_json(os.path.join(found.state_dir, "checks.json"), {})
    facts = {name: source["facts"] for name, source in active.items()}
    facts["_checks"] = checks if isinstance(checks, dict) else {}
    sources = {n: {"at": s.get("at"), "ok": s.get("ok", True), "note": s.get("note", "")} for n, s in active.items()}
    before = P.read_json(os.path.join(found.state_dir, "previous.json"), None)
    from . import combine
    page, changes, snapshot = combine.build(record, facts, sources, before, now_text)
    page = page if isinstance(page, dict) else {}
    page["changes"] = _append_changes(found, changes, now_text)
    if not isinstance(page.get("smaller"), dict):
        page["smaller"] = {"count": 0, "since": None, "text": None}
    from . import render
    render.write(found, page, record, facts)
    stopped = exchange if isinstance(exchange, str) and exchange.startswith("failed:") else None
    if active and all(not source.get("ok", True) for source in active.values()):
        stopped = stopped or "all sources failed"
    try:
        from . import ring
        ring.ring(found, page.get("waiting") if isinstance(page.get("waiting"), list) else [], stopped)
    except Exception: pass
    meta = page.get("meta") if isinstance(page.get("meta"), dict) else {}
    sync_data = {"at": now_text, "by": by, "ok": True, "exchange": exchange, "sources": sources, "recordBehind": meta.get("recordBehind")}
    P.write_json(os.path.join(found.state_dir, "sync.json"), sync_data)
    if snapshot is not None: P.write_json(os.path.join(found.state_dir, "previous.json"), snapshot)
    return {"ok": True, "at": now_text, "exchange": exchange, "sources": sources, "changes": len(changes or [])}
def sync(found, by=None, force=False):
    """Refresh one project; returns a dict and leaves a wish in again when another holder has the lock."""
    by = by or P.tool()
    _touch_again(found)
    deadline = time.monotonic() + PROJECT_TIME
    while True:
        fd = _lock(found)
        if fd is None: return {"ok": True, "skipped": "locked"}
        result = None
        try:
            while True:
                _remove_again(found)
                try: result = _round(found, by, force, deadline)
                except Exception as exc:
                    result = {"ok": False, "at": P.now(), "note": str(exc) or exc.__class__.__name__}
                    try: P.write_json(os.path.join(found.state_dir, "sync.json"), result)
                    except Exception: pass
                if not os.path.exists(_again(found)) or time.monotonic() >= deadline: break
        finally: _unlock(fd)
        if os.path.exists(_again(found)) and time.monotonic() < deadline: continue
        return result if isinstance(result, dict) else {"ok": True, "at": P.now()}
def _mark_missing(found):
    path = os.path.join(found.state_dir, "sync.json"); old = P.read_json(path, None); old = old if isinstance(old, dict) else {}; since = old.get("notFoundSince") if isinstance(old.get("notFoundSince"), str) else P.now()
    data = {"at": P.now(), "ok": False, "notFoundSince": since, "note": "not found since %s" % since}
    try: P.write_json(path, data)
    except OSError: pass
    return data
def _valid_setup(repo):
    if not isinstance(repo, str) or not repo.strip() or repo.rstrip("/") in ("", "/"): return None
    try: info = os.stat(repo)
    except OSError: return None
    return P.find(repo) if os.path.isdir(repo) and info.st_uid == os.geteuid() else None
def _requeue(pid, entry):
    try:
        from . import inbox
        inbox.put(pid, entry.get("repo") or "", entry.get("op") or "note", entry.get("args") if isinstance(entry.get("args"), dict) else {}, entry.get("by") or "terminal")
    except Exception: return
def sync_all():
    """Refresh every registered project; set up valid inbox requests of projects not registered yet."""
    results = []
    try:
        from . import inbox
        ids = inbox.ids()
    except Exception: ids = []
    registered = {item.id for item in P.registered()}
    for pid in ids:
        if pid in registered: continue
        try: entries = inbox.take(pid)
        except Exception: continue
        for entry in entries:
            if entry.get("op") != "setup":
                _requeue(pid, entry); continue
            args = entry.get("args") if isinstance(entry.get("args"), dict) else {}
            repo = args.get("repo") or args.get("path") or entry.get("repo")
            found = _valid_setup(repo)
            if found is None or found.id in registered:
                _requeue(pid, entry); continue
            try:
                from . import setup
                setup.run(repo); registered.add(found.id)
                results.append({"id": found.id, "ok": True, "setup": repo})
            except Exception as exc: results.append({"id": pid, "ok": False, "note": str(exc)})
    for found in P.registered():
        if not (os.path.isdir(found.repo) or os.path.isdir(found.common)):
            marked = _mark_missing(found); results.append(dict(marked, id=found.id)); continue
        try:
            value = sync(found, P.tool())
            results.append(dict(value, id=found.id) if isinstance(value, dict) else {"id": found.id, "ok": True})
        except Exception as exc:
            try: P.write_json(os.path.join(found.state_dir, "sync.json"), {"at": P.now(), "ok": False, "note": str(exc) or exc.__class__.__name__})
            except Exception: pass
            results.append({"id": found.id, "ok": False, "note": str(exc)})
    return results
