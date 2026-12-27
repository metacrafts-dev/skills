"""One refresh of a project: lock, inbox, exchange, adapters, build, changes, render, ring."""
import fcntl, json, os, subprocess, sys, time
from datetime import datetime, timedelta, timezone
from . import VERSION, project as P, sync_sources

PROJECT_TIME, KEEP_IDS, CHANGE_DAYS, TIMER_MINUTES = 90, 500, 14, 10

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

def _apply_inbox(found, by):
    """File every waiting request of this project; one that cannot be filed goes to bad/ with the reason."""
    from . import cli, inbox
    problems = []
    try: waiting = inbox.entries(found.id)
    except Exception: return problems
    for name, entry in waiting:
        op = entry.get("op")
        args = entry.get("args") if isinstance(entry.get("args"), dict) else {}
        try:
            if op == "setup":
                path = args.get("path") or args.get("repo") or entry.get("repo")
                if not path: raise ValueError("the request names no folder")
                from . import setup
                if setup.busy(found.id):
                    continue  # this refresh is the first refresh of that very setup; the request stays for sync --all
                setup.run(path)
            else: cli.apply(found, op, args, entry.get("by") or by)
        except Exception as exc:
            why = str(exc) or exc.__class__.__name__
            try: inbox.reject(found.id, name, entry, why)
            except Exception: pass
            problems.append(why)
        else:
            inbox.forget(found.id, name)
    return problems

def _changes_path(found): return os.path.join(found.state_dir, "changes.jsonl")

def _append_changes(found, changes, now_text):
    path, entries, raw = _changes_path(found), [], b""
    try:
        with open(path, "rb") as handle: raw = handle.read()
    except OSError: pass
    text = raw.decode("utf-8", "replace")
    for line in text.splitlines():
        try: value = json.loads(line)
        except ValueError: continue
        if isinstance(value, dict): entries.append(value)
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
            if text and not text.endswith("\n"): handle.write("\n")
            for item in added: handle.write(json.dumps(item, sort_keys=True, ensure_ascii=False) + "\n")
    cutoff = (_when(now_text) or datetime.now(timezone.utc)) - timedelta(days=CHANGE_DAYS)
    recent = [(moment, item) for item in entries + added for moment in [_when(item.get("at"))] if moment and moment >= cutoff]
    recent.sort(key=lambda pair: pair[0], reverse=True)
    keys = ("at", "kind", "part", "text", "label", "url")
    return [{key: item.get(key) for key in keys} for _moment, item in recent]

def _record_public(found, active):
    """GitHub says whether the project is private; the registration keeps it, so that a public project is never pushed."""
    source = active.get("github") if isinstance(active.get("github"), dict) else {}
    private = source.get("facts", {}).get("private") if isinstance(source.get("facts"), dict) else None
    if not isinstance(private, bool): return
    path = os.path.join(found.home, "projects", found.id + ".json")
    record = P.read_json(path, None)
    if not isinstance(record, dict) or record.get("public") == (not private): return
    record["public"] = not private
    P.write_json(path, record)

def _write_sync(found, data, from_timer):
    """sync.json: what this run did, the version that ran it, and when the timer last ran."""
    path = os.path.join(found.state_dir, "sync.json")
    old = P.read_json(path, None)
    old = old if isinstance(old, dict) else {}
    data = dict(data)
    data["version"] = VERSION
    data["lastTimer"] = P.now() if from_timer else (old.get("lastTimer") if isinstance(old.get("lastTimer"), str) else None)
    P.write_json(path, data)

def _timer_stopped(found, now_text):
    """A refresh started by a command sees that the timer has not run for 10 minutes; None when it has."""
    old = P.read_json(os.path.join(found.state_dir, "sync.json"), None)
    last = old.get("lastTimer") if isinstance(old, dict) else None
    moment, now = _when(last), _when(now_text)
    if not moment or not now or (now - moment).total_seconds() <= TIMER_MINUTES * 60: return None
    return "the timer has not run since %s" % last

def _round(found, by, force, deadline, from_timer):
    problems = _apply_inbox(found, by)
    from . import store as store_mod
    store = store_mod.Store(found)
    exchange = store.exchange()
    if not store.branch():
        result = {"ok": False, "at": P.now(), "note": "This project has no board yet. Run: board setup"}
        _write_sync(found, result, from_timer); return result
    record = store.all()
    board = record.get("board.json") if isinstance(record.get("board.json"), dict) else {}
    now_text = P.now()
    parts = [record[path] for path in sorted(record) if path.startswith("parts/") and isinstance(record[path], dict)]
    active = sync_sources.collect(found, board, parts, force, now_text, deadline)
    _record_public(found, active)
    checks = P.read_json(os.path.join(found.state_dir, "checks.json"), {})
    checks = checks if isinstance(checks, dict) else {}
    facts = {name: source["facts"] for name, source in active.items()}
    facts["_checks"] = {key: value.get("at") for key, value in checks.items() if isinstance(value, dict)}
    sources = {n: {"at": s.get("at"), "ok": s.get("ok", True), "note": s.get("note", "")} for n, s in active.items()}
    before = P.read_json(os.path.join(found.state_dir, "previous.json"), None)
    from . import combine
    page, changes, snapshot = combine.build(record, facts, sources, before, now_text)
    page = page if isinstance(page, dict) else {}
    page["changes"] = _append_changes(found, changes, now_text)
    if not isinstance(page.get("smaller"), dict):
        page["smaller"] = {"count": 0, "since": None, "text": None}
    if problems:
        risks = page.get("risks") if isinstance(page.get("risks"), list) else []
        risks.append({"what": "%d saved %s could not be filed" % (len(problems), "item" if len(problems) == 1 else "items"),
                      "why": "; ".join(problems), "label": None, "url": None})
        page["risks"] = risks
    from . import render
    render.write(found, page, record, facts)
    stopped = exchange if isinstance(exchange, str) and exchange.startswith("failed:") else None
    if active and all(not source.get("ok", True) for source in active.values()):
        stopped = stopped or "all sources failed"
    if stopped is None and not from_timer: stopped = _timer_stopped(found, now_text)
    try:
        from . import ring
        ring.ring(found, page.get("waiting") if isinstance(page.get("waiting"), list) else [], stopped)
    except Exception: pass
    meta = page.get("meta") if isinstance(page.get("meta"), dict) else {}
    _write_sync(found, {"at": now_text, "by": by, "ok": True, "exchange": exchange, "sources": sources,
                        "recordBehind": meta.get("recordBehind")}, from_timer)
    if snapshot is not None: P.write_json(os.path.join(found.state_dir, "previous.json"), snapshot)
    return {"ok": True, "at": now_text, "exchange": exchange, "sources": sources, "changes": len(changes or [])}

def sync(found, by=None, force=False, from_timer=False):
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
                try: result = _round(found, by, force, deadline, from_timer)
                except Exception as exc:
                    result = {"ok": False, "at": P.now(), "note": str(exc) or exc.__class__.__name__}
                    try: _write_sync(found, result, from_timer)
                    except Exception: pass
                if not os.path.exists(_again(found)) or time.monotonic() >= deadline: break
        finally: _unlock(fd)
        if os.path.exists(_again(found)) and time.monotonic() < deadline: continue
        return result if isinstance(result, dict) else {"ok": True, "at": P.now()}

def _mark_missing(found):
    old = P.read_json(os.path.join(found.state_dir, "sync.json"), None); old = old if isinstance(old, dict) else {}
    since = old.get("notFoundSince") if isinstance(old.get("notFoundSince"), str) else P.now()
    data = {"at": P.now(), "ok": False, "notFoundSince": since, "note": "not found since %s" % since}
    try: _write_sync(found, data, True)
    except OSError: pass
    return data

def _valid_setup(repo):
    if not isinstance(repo, str) or not repo.strip() or repo.rstrip("/") in ("", "/"): return None
    try: info = os.stat(repo)
    except OSError: return None
    return P.find(repo) if os.path.isdir(repo) and info.st_uid == os.geteuid() else None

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
        try: waiting = inbox.entries(pid)
        except Exception: continue
        for name, entry in waiting:
            if entry.get("op") != "setup": continue
            args = entry.get("args") if isinstance(entry.get("args"), dict) else {}
            repo = args.get("repo") or args.get("path") or entry.get("repo")
            found = _valid_setup(repo)
            if found is None or found.id in registered: continue
            try:
                from . import setup
                setup.run(repo); registered.add(found.id)
                inbox.forget(pid, name)
                results.append({"id": found.id, "ok": True, "setup": repo})
            except Exception as exc: results.append({"id": pid, "ok": False, "note": str(exc)})
    for found in P.registered():
        if not (os.path.isdir(found.repo) or os.path.isdir(found.common)):
            marked = _mark_missing(found); results.append(dict(marked, id=found.id)); continue
        try:
            value = sync(found, P.tool(), from_timer=True)
            results.append(dict(value, id=found.id) if isinstance(value, dict) else {"id": found.id, "ok": True})
        except Exception as exc:
            try: _write_sync(found, {"at": P.now(), "ok": False, "note": str(exc) or exc.__class__.__name__}, True)
            except Exception: pass
            results.append({"id": found.id, "ok": False, "note": str(exc)})
    return results
