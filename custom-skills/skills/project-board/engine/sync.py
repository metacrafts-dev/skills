"""One refresh of a project: lock, inbox, exchange, adapters, build, changes, render, ring."""
import dataclasses, fcntl, os, signal, subprocess, sys, time
from datetime import datetime, timezone
from . import VERSION, access, clock, project as P, store as store_mod, sync_clean, sync_inbox, sync_report, sync_sources

PROJECT_TIME, STALE_MINUTES = 90, 2
LIMIT_SECONDS, FETCH_SECONDS = 120, 60
_BOARD = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "board")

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
    """Write again and start a background refresh without making any tool wait; the child ends its own group."""
    try: _touch_again(found)
    except OSError: return
    cwd = found.repo if found.repo and os.path.isdir(found.repo) else found.common
    try:
        subprocess.Popen([sys.executable, _BOARD, "sync"], cwd=cwd or None, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                         env=os.environ.copy(), close_fds=True)
    except Exception: pass

def stale_refresh(found, seconds=STALE_MINUTES * 60):
    """Start a refresh from a read-only command when the last one is older than two minutes."""
    data = P.read_json(os.path.join(found.state_dir, "sync.json"), None)
    at = sync_report.when(data.get("at")) if isinstance(data, dict) else None
    if at is not None and clock.age(data.get("at"), datetime.now(timezone.utc)) < seconds:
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
        data["exchange"] = dict(exchange, result=sync_clean.sanitize_text(str(exchange.get("result") or "")))
    data["pending"], data["quarantined"] = sync_inbox.status(found.id)
    if isinstance(data.get("note"), str): data["note"] = sync_clean.sanitize_text(data["note"])
    P.write_json(path, data)

def _exchange(store, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0: return "local only: out of time"
    return store.exchange(timeout=max(0.05, remaining))

def _render(found, page, record, facts, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0: raise TimeoutError("out of time before render")
    from . import render
    return render.write(found, page, record, facts, timeout=max(0.05, remaining))

def _repo_valid(found):
    """(valid, why): saved repo path, common dir and main-history roots must still match."""
    record = P.read_json(os.path.join(found.home, "projects", found.id + ".json"), None)
    saved = record.get("roots") if isinstance(record, dict) else None
    ok, _common, current = P.identity(found)
    if not ok:
        return False, "the repository is not the registered one"
    saved = [item for item in saved if isinstance(item, str) and item] if isinstance(saved, list) else []
    if not saved:
        return False, "the registration has no roots to compare"
    if not current:
        _roots, reason = access.roots_detail(found)
        return False, reason or "no root commits could be read"
    if not set(saved) & set(current):
        return False, "the repository has unrelated history"
    return True, ""

def _one_risk(page, what):
    """The page keeps this risk once: several causes say it with one line."""
    rows = page.get("risks") if isinstance(page.get("risks"), list) else []
    kept, seen = [], False
    for row in rows:
        hit = isinstance(row, dict) and row.get("what") == what
        if hit and seen: continue
        seen = seen or hit
        kept.append(row)
    page["risks"] = kept

def _round(found, by, force, deadline, from_timer):
    problems = sync_inbox.apply(found, by, deadline)
    if time.monotonic() >= deadline:
        result = {"ok": False, "at": P.now(), "note": "out of time"}
        _write_sync(found, result, from_timer); return result
    store = store_mod.Store(found)
    now_text = P.now()
    old_sync = P.read_json(os.path.join(found.state_dir, "sync.json"), None)
    old_sync = old_sync if isinstance(old_sync, dict) else {}
    jumps = []
    if sync_report.jumped(old_sync.get("lastTimer"), now_text): jumps.append(now_text)
    pre_record, _pre_hits = sync_clean.clean_record(store.all()) if store.branch() else ({}, [])
    pre_board = pre_record.get("board.json") if isinstance(pre_record.get("board.json"), dict) else {}
    pre_parts = [pre_record[path] for path in sorted(pre_record) if path.startswith("parts/") and isinstance(pre_record[path], dict)]
    pre_collected = bool(store.branch())
    fetch = sync_report._fetching(found, pre_board, pre_parts, deadline, FETCH_SECONDS) if pre_collected else None
    active = sync_sources.collect(found, pre_board, pre_parts, force, now_text, deadline, jumps) if pre_collected else {}
    vis_facts, gh = {}, active.get("github")
    if isinstance(gh, dict) and gh.get("_fresh") is True and gh.get("ok", True) and isinstance(gh.get("facts"), dict):
        vis_facts["github"] = gh["facts"]
    access.refresh_visibility(found, vis_facts)
    exchange = _exchange(store, sync_report.exchange_deadline(fetch, deadline, PROJECT_TIME))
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
        active = sync_sources.collect(found, board, parts, force, now_text, deadline, jumps)
    sync_report._merge_fetch(found, active, fetch)
    hits = list(record_hits) + sync_clean.clean_active(active)
    sync_clean.update_visibility(found, active)
    checks = P.read_json(os.path.join(found.state_dir, "checks.json"), {})
    checks = checks if isinstance(checks, dict) else {}
    facts = {name: source["facts"] for name, source in active.items()}
    facts["_checks"] = {key: value.get("at") for key, value in checks.items() if isinstance(value, dict)}
    saved_project = P.read_json(os.path.join(found.home, "projects", found.id + ".json"), None)
    added = saved_project.get("addedAt") if isinstance(saved_project, dict) else None
    if isinstance(added, str) and added: facts["_registeredAt"] = added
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
    since = sync_report.failure_since(old_sync, exchange, now_text)
    if sync_report.jumped(since, now_text): jumps.append(now_text)
    failure_text = sync_report.page_failure(exchange, since, fetch)
    timer_line = sync_report.timer_sentence(found, now_text) if not from_timer else None
    pending, quarantined = sync_inbox.status(found.id)
    empty_notes = ["nothing found with these settings" for _name, source in sorted(active.items())
                   if source.get("note") == "nothing found with these settings"]
    empty_notes += sync_report.missing_refs(found, board)
    stopped = old_sync.get("stopped") if isinstance(old_sync.get("stopped"), dict) else None
    extra_risks = sync_report.page_risks(problems, hits, pending, quarantined, failure_text, timer_line, empty_notes,
                                         stopped=stopped, jumped_clock=bool(jumps))
    try: from . import ring; phone = ring.trouble(found)
    except Exception: phone = None
    if phone: extra_risks.append({"what": phone, "why": None, "label": None, "url": None})
    if extra_risks:
        risks = page.get("risks") if isinstance(page.get("risks"), list) else []
        page["risks"] = risks + extra_risks
    _one_risk(page, sync_report.JUMPED)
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
    note = "not found since %s" % since + (": %s" % why if why else "")
    data = {"at": P.now(), "ok": False, "notFoundSince": since, "note": note}
    try: _write_sync(found, data, True)
    except OSError: pass
    return data

def _limited(found):
    """One project in its own process group: `board sync` for it alone, killed after 120 s so the next project runs."""
    valid, why = _repo_valid(found)  # here, not in the child: a folder that is gone or changed has no child to mark it
    if not valid:
        return dict(_mark_missing(found, why), id=found.id)
    folder = found.repo if found.repo and os.path.isdir(found.repo) else found.common
    try:
        proc = subprocess.Popen([sys.executable, _BOARD, "sync", "--timer"], cwd=folder, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                                env=os.environ.copy(), close_fds=True)
    except Exception as exc:
        return {"id": found.id, "ok": False, "note": sync_clean.sanitize_text(str(exc) or exc.__class__.__name__)}
    code, stopped = 0, False
    try:
        code = proc.wait(timeout=LIMIT_SECONDS)
    except subprocess.TimeoutExpired:
        stopped = True; sync_report.mark_stopped(found, timer=True)
    finally:
        try: os.killpg(proc.pid, signal.SIGKILL)  # the whole group goes, leader or no leader
        except OSError: pass
        try: proc.wait(timeout=5)
        except Exception: pass
    if stopped:
        return {"id": found.id, "ok": False, "stopped": True, "note": sync_report.STOP_TEXT}
    value = {"id": found.id, "ok": code == 0}
    if code == 0:
        return value
    data = P.read_json(os.path.join(found.state_dir, "sync.json"), None)
    data = data if isinstance(data, dict) else {}
    if data.get("ok") is False and isinstance(data.get("note"), str):
        value["note"] = sync_clean.sanitize_text(data["note"])
    exchange = data.get("exchange") if isinstance(data.get("exchange"), dict) else None
    if isinstance(exchange, dict) and sync_report.exchange_result(exchange.get("result"))[0]:
        value.update({"push": False, "note": "the board could not be sent to the remote"})
    return value

def sync_all():
    """Refresh every registered project, each in its own process group killed after 120 s;
    set up valid inbox requests of projects not registered yet."""
    try:
        registered = {item.id for item in P.registered()}
    except Exception:
        registered = set()
    results = sync_inbox.setup_requests(registered)
    try:
        from . import setup
        setup.sweep_staging()  # staging folders that an interrupted setup left behind
    except Exception: pass
    for found in P.registered():
        try:
            results.append(_limited(found))
        except Exception as exc:
            try: _write_sync(found, {"at": P.now(), "ok": False, "note": sync_clean.sanitize_text(str(exc) or exc.__class__.__name__)}, True)
            except Exception: pass
            results.append({"id": found.id, "ok": False, "note": sync_clean.sanitize_text(str(exc))})
    return results
