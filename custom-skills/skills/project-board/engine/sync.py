"""One refresh of a project: lock, inbox, exchange, adapters, build, changes, render, ring."""
import dataclasses, fcntl, os, subprocess, sys, time
from datetime import datetime, timezone
from . import VERSION, project as P, sync_clean, sync_inbox, sync_report, sync_sources

PROJECT_TIME, TIMER_MINUTES, STALE_MINUTES = 90, 10, 2


def _when(text):
    return sync_report.when(text)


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


def _write_sync(found, data, from_timer, exchange=None):
    """sync.json: what this run did, the exchange result, pending saves, the version and lastTimer."""
    path = os.path.join(found.state_dir, "sync.json")
    old = P.read_json(path, None)
    old = old if isinstance(old, dict) else {}
    data = dict(data)
    data["version"] = VERSION
    data["lastTimer"] = P.now() if from_timer else (old.get("lastTimer") if isinstance(old.get("lastTimer"), str) else None)
    if exchange is None and isinstance(old.get("exchange"), dict):
        exchange = old.get("exchange")
    if isinstance(exchange, dict):
        result = sync_clean.sanitize_text(str(exchange.get("result") or ""))
        data["exchange"] = dict(exchange, result=result)
    pending, quarantined = sync_inbox.status(found.id)
    data["pending"] = pending
    data["quarantined"] = quarantined
    if isinstance(data.get("note"), str):
        data["note"] = sync_clean.sanitize_text(data["note"])
    P.write_json(path, data)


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
    """(valid, why): saved repo path, common dir and main-history roots must still match."""
    record = P.read_json(os.path.join(found.home, "projects", found.id + ".json"), None)
    saved = record.get("roots") if isinstance(record, dict) else None
    ok, _common, current = P.identity(found)
    if not ok:
        return False, "the repository is not the registered one"
    if not isinstance(saved, list):
        return False, "the registration has no roots"
    saved = [item for item in saved if isinstance(item, str) and item]
    if not saved:
        return False, "the registration has no roots to compare"
    if not current:
        from . import access
        _roots, reason = access.roots_detail(found)
        return False, reason or "no root commits could be read"
    if not set(saved) & set(current):
        return False, "the repository has unrelated history"
    return True, ""


def _round(found, by, force, deadline, from_timer):
    problems = sync_inbox.apply(found, by, deadline)
    if time.monotonic() >= deadline:
        result = {"ok": False, "at": P.now(), "note": "out of time"}
        _write_sync(found, result, from_timer); return result
    from . import store as store_mod
    store = store_mod.Store(found)
    now_text = P.now()
    old_sync = P.read_json(os.path.join(found.state_dir, "sync.json"), None)
    old_sync = old_sync if isinstance(old_sync, dict) else {}
    pre_record, _pre_hits = sync_clean.clean_record(store.all()) if store.branch() else ({}, [])
    pre_board = pre_record.get("board.json") if isinstance(pre_record.get("board.json"), dict) else {}
    pre_parts = [pre_record[path] for path in sorted(pre_record) if path.startswith("parts/") and isinstance(pre_record[path], dict)]
    pre_collected = bool(store.branch())
    active = sync_sources.collect(found, pre_board, pre_parts, force, now_text, deadline) if pre_collected else {}
    vis_facts = {}
    gh_source = active.get("github")
    if isinstance(gh_source, dict) and gh_source.get("_fresh") is True and gh_source.get("ok", True):
        if isinstance(gh_source.get("facts"), dict):
            vis_facts["github"] = gh_source["facts"]
    from . import access
    access.refresh_visibility(found, vis_facts)
    exchange = _exchange(store, deadline)
    exchange = sync_clean.sanitize_text(exchange) if isinstance(exchange, str) else exchange
    ex_info = sync_report.exchange_info(exchange, old_sync, now_text)
    if not store.branch():
        result = {"ok": False, "at": now_text, "note": "This project has no board yet. Run: board setup"}
        _write_sync(found, result, from_timer, ex_info); return result
    if time.monotonic() >= deadline:
        result = {"ok": False, "at": now_text, "note": "out of time"}
        _write_sync(found, result, from_timer, ex_info); return result
    record, record_hits = sync_clean.clean_record(store.all())
    board = record.get("board.json") if isinstance(record.get("board.json"), dict) else {}
    parts = [record[path] for path in sorted(record) if path.startswith("parts/") and isinstance(record[path], dict)]
    if not pre_collected:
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
    page["changes"] = sync_report.append_changes(found, changes, now_text)
    if not isinstance(page.get("smaller"), dict):
        page["smaller"] = {"count": 0, "since": None, "text": None}
    failed, _why = sync_report.exchange_result(exchange)
    since = sync_report.failure_since(old_sync, exchange, now_text)
    failure_text = sync_report.exchange_failure(exchange, since) if failed else None
    timer_line = sync_report.timer_sentence(found, now_text) if not from_timer else None
    pending, quarantined = sync_inbox.status(found.id)
    empty_notes = ["nothing found with these settings" for _name, source in sorted(active.items())
                   if source.get("note") == "nothing found with these settings"]
    extra_risks = sync_report.page_risks(problems, hits, pending, quarantined, failure_text, timer_line, empty_notes)
    if extra_risks:
        risks = page.get("risks") if isinstance(page.get("risks"), list) else []
        page["risks"] = risks + extra_risks
    _render(found, page, record, facts, deadline)
    stopped = sync_report.ring_stopped(exchange, since, timer_line, now_text)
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
                        "recordBehind": meta.get("recordBehind")}, from_timer, ex_info)
    if snapshot is not None: P.write_json(os.path.join(found.state_dir, "previous.json"), snapshot)
    return {"ok": True, "at": now_text, "exchange": exchange, "sources": sources, "changes": len(changes or [])}


def sync(found, by=None, force=False, from_timer=False):
    """Refresh one project; returns a dict and leaves a wish in again when another holder has the lock."""
    by = by or P.tool()
    valid, why = _repo_valid(found)
    if not valid:
        return _mark_missing(found, why)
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
                    result = {"ok": False, "at": P.now(), "note": sync_clean.sanitize_text(str(exc) or exc.__class__.__name__)}
                    try: _write_sync(found, result, from_timer)
                    except Exception: pass
                if not os.path.exists(_again(found)) or time.monotonic() >= deadline: break
        finally: _unlock(fd)
        if os.path.exists(_again(found)):
            if time.monotonic() < deadline: continue
            wake(found)
        return result if isinstance(result, dict) else {"ok": True, "at": P.now()}


def _mark_missing(found, why=None):
    old = P.read_json(os.path.join(found.state_dir, "sync.json"), None); old = old if isinstance(old, dict) else {}
    since = old.get("notFoundSince") if isinstance(old.get("notFoundSince"), str) else P.now()
    note = "not found since %s" % since
    if why:
        note += ": %s" % why
    data = {"at": P.now(), "ok": False, "notFoundSince": since, "note": note}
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
            try: _write_sync(found, {"at": P.now(), "ok": False, "note": sync_clean.sanitize_text(str(exc) or exc.__class__.__name__)}, True)
            except Exception: pass
            results.append({"id": found.id, "ok": False, "note": sync_clean.sanitize_text(str(exc))})
    return results
