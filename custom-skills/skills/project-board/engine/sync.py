"""One refresh of a project: lock, inbox, exchange, adapters, build, changes, render, ring."""
import dataclasses, fcntl, json, os, subprocess, sys, time
from datetime import datetime, timedelta, timezone
from . import VERSION, project as P, sync_clean, sync_inbox, sync_sources

PROJECT_TIME, KEEP_IDS, CHANGE_DAYS, TIMER_MINUTES, STALE_MINUTES = 90, 500, 14, 10, 2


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


def stale_refresh(found, seconds=STALE_MINUTES * 60):
    """Start a refresh from a read-only command when the last one is older than two minutes."""
    data = P.read_json(os.path.join(found.state_dir, "sync.json"), None)
    at = _when(data.get("at")) if isinstance(data, dict) else None
    now = datetime.now(timezone.utc)
    if at is not None and (now - at).total_seconds() < seconds:
        return False
    try: wake(found)
    except Exception: return False
    return True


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


def _exchange(store, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return "local only: out of time"
    return store.exchange(timeout=max(0.05, remaining))


def _render(found, page, record, facts, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("out of time before render")
    from . import render
    return render.write(found, page, record, facts, timeout=max(0.05, remaining))


def _repo_valid(found):
    """The saved repo path exists, its common dir is the saved one, and its root commits overlap roots."""
    record = P.read_json(os.path.join(found.home, "projects", found.id + ".json"), None)
    saved = record.get("roots") if isinstance(record, dict) else None
    ok, _common, current = P.identity(found)
    if not ok:
        return False
    if not isinstance(saved, list):
        return False
    saved = [item for item in saved if isinstance(item, str) and item]
    if not saved:
        return not current
    return bool(set(saved) & set(current))


def _round(found, by, force, deadline, from_timer):
    problems = sync_inbox.apply(found, by, deadline)
    if time.monotonic() >= deadline:
        result = {"ok": False, "at": P.now(), "note": "out of time"}
        _write_sync(found, result, from_timer); return result
    from . import store as store_mod
    store = store_mod.Store(found)
    exchange = _exchange(store, deadline)
    if not store.branch():
        result = {"ok": False, "at": P.now(), "note": "This project has no board yet. Run: board setup"}
        _write_sync(found, result, from_timer); return result
    if time.monotonic() >= deadline:
        result = {"ok": False, "at": P.now(), "note": "out of time"}
        _write_sync(found, result, from_timer); return result
    record, record_hits = sync_clean.clean_record(store.all())
    board = record.get("board.json") if isinstance(record.get("board.json"), dict) else {}
    now_text = P.now()
    parts = [record[path] for path in sorted(record) if path.startswith("parts/") and isinstance(record[path], dict)]
    active = sync_sources.collect(found, board, parts, force, now_text, deadline)
    hits = list(record_hits) + sync_clean.clean_active(active)
    sync_clean.update_visibility(found, active)
    checks = P.read_json(os.path.join(found.state_dir, "checks.json"), {})
    checks = checks if isinstance(checks, dict) else {}
    facts = {name: source["facts"] for name, source in active.items()}
    facts["_checks"] = {key: value.get("at") for key, value in checks.items() if isinstance(value, dict)}
    saved_project = P.read_json(os.path.join(found.home, "projects", found.id + ".json"), None)
    added = saved_project.get("addedAt") if isinstance(saved_project, dict) else None
    if isinstance(added, str) and added:
        facts["_registeredAt"] = added
    sources = {n: {"at": s.get("at"), "ok": s.get("ok", True), "note": s.get("note", "")} for n, s in active.items()}
    before = P.read_json(os.path.join(found.state_dir, "previous.json"), None)
    if before is not None:
        before, more = sync_clean.clean(before); hits.extend(more)
    from . import combine
    page, changes, snapshot = combine.build(record, facts, sources, before, now_text)
    page, more = sync_clean.clean(page if isinstance(page, dict) else {}); hits.extend(more)
    changes, more = sync_clean.clean(changes if isinstance(changes, list) else []); hits.extend(more)
    if snapshot is not None:
        snapshot, more = sync_clean.clean(snapshot); hits.extend(more)
    page["changes"] = _append_changes(found, changes, now_text)
    if not isinstance(page.get("smaller"), dict):
        page["smaller"] = {"count": 0, "since": None, "text": None}
    if problems or hits:
        risks = page.get("risks") if isinstance(page.get("risks"), list) else []
        if problems:
            risks.append({"what": "%d saved %s could not be filed" % (len(problems), "item" if len(problems) == 1 else "items"),
                          "why": "; ".join(problems), "label": None, "url": None})
        if hits:
            risks.append({"what": "A text was hidden", "why": "looks like a secret", "label": None, "url": None})
        page["risks"] = risks
    _render(found, page, record, facts, deadline)
    stopped = exchange if isinstance(exchange, str) and exchange.startswith("failed:") else None
    if active and all(not source.get("ok", True) for source in active.values()):
        stopped = stopped or "all sources failed"
    if stopped is None and not from_timer: stopped = _timer_stopped(found, now_text)
    remaining = deadline - time.monotonic()
    board_name = board.get("name") if isinstance(board, dict) and isinstance(board.get("name"), str) and board.get("name").strip() else None
    message_found = dataclasses.replace(found, name=board_name) if board_name and board_name != found.name else found
    try:
        from . import ring
        ring.ring(message_found, page.get("waiting") if isinstance(page.get("waiting"), list) else [], stopped,
                  timeout=max(1.0, remaining) if remaining > 0 else 1.0)
    except Exception: pass
    meta = page.get("meta") if isinstance(page.get("meta"), dict) else {}
    _write_sync(found, {"at": now_text, "by": by, "ok": True, "exchange": exchange, "sources": sources,
                        "recordBehind": meta.get("recordBehind")}, from_timer)
    if snapshot is not None: P.write_json(os.path.join(found.state_dir, "previous.json"), snapshot)
    return {"ok": True, "at": now_text, "exchange": exchange, "sources": sources, "changes": len(changes or [])}


def sync(found, by=None, force=False, from_timer=False):
    """Refresh one project; returns a dict and leaves a wish in again when another holder has the lock."""
    by = by or P.tool()
    if not _repo_valid(found):
        return _mark_missing(found)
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
        if os.path.exists(_again(found)):
            if time.monotonic() < deadline: continue
            wake(found)
        return result if isinstance(result, dict) else {"ok": True, "at": P.now()}


def _mark_missing(found):
    old = P.read_json(os.path.join(found.state_dir, "sync.json"), None); old = old if isinstance(old, dict) else {}
    since = old.get("notFoundSince") if isinstance(old.get("notFoundSince"), str) else P.now()
    data = {"at": P.now(), "ok": False, "notFoundSince": since, "note": "not found since %s" % since}
    try: _write_sync(found, data, True)
    except OSError: pass
    return data


def sync_all():
    """Refresh every registered project; set up valid inbox requests of projects not registered yet."""
    results = []
    try:
        registered = {item.id for item in P.registered()}
    except Exception:
        registered = set()
    results.extend(sync_inbox.setup_requests(registered))
    for found in P.registered():
        try:
            value = sync(found, P.tool(), from_timer=True)
            results.append(dict(value, id=found.id) if isinstance(value, dict) else {"id": found.id, "ok": True})
        except Exception as exc:
            try: _write_sync(found, {"at": P.now(), "ok": False, "note": str(exc) or exc.__class__.__name__}, True)
            except Exception: pass
            results.append({"id": found.id, "ok": False, "note": str(exc)})
    return results
