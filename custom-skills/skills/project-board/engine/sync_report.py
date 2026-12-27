"""Reporting helpers for a refresh: changes, exchange result, timer risk, ring reason, the fetching answer, page risks."""
import json, os, time
from datetime import datetime, timedelta, timezone
from . import clock as clockmod, mdtext, project as P, sync_clean, sync_sources

TIMER_MINUTES, FAILURE_RING_HOURS = 10, 2
KEEP_IDS, CHANGE_DAYS, KEEP_LINES = 500, 14, 2000
STOP_TEXT = "The refresh was stopped after 2 minutes"
JUMPED = "The clock of this computer jumped"
BENIGN = ("the project is public", "push is off in board.json", "push is not true or false in board.json",
          "it is unknown whether this project is public", "there is no remote", "there is no record yet",
          "there is no remote push address")


def when(text):
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def clock(text):
    moment = when(text)
    if moment is None:
        return "--:--"
    return moment.astimezone().strftime("%H:%M")


def jumped(then, now_text):
    """A time more than 60 s ahead of now: the clock jumped; clock.age already counts it as very old."""
    a, b = when(then), when(now_text)
    if a is None or b is None:
        return False
    return clockmod.age(str(a), str(b)) == float("inf")


def mark_stopped(found, why=STOP_TEXT, timer=False):
    """sync.json records that the refresh of this project hit the 2-minute limit."""
    path = os.path.join(found.state_dir, "sync.json")
    data = P.read_json(path, None)
    data = dict(data) if isinstance(data, dict) else {}
    data["stopped"] = {"at": P.now(), "why": why}
    if timer: data["lastTimer"] = P.now()  # the timer did run; the refresh did not finish
    try: P.write_json(path, data)
    except OSError: pass
    return data


def _disk_full(row):
    return "no space left on device" in " ".join(str(row.get(key) or "") for key in ("note", "why")).lower()


def _fetching(found, board, parts, deadline, limit=60.0):
    """The optional fetching module runs before the adapters, inside the refresh limit, at most 60 s."""
    try: from . import fetching
    except Exception: return None
    remaining = deadline - time.monotonic()
    if remaining <= 0: return None
    raw = board.get("adapters") if isinstance(board.get("adapters"), dict) else {}
    raw = raw.get("fetching") if isinstance(raw.get("fetching"), dict) else {}
    cfg = sync_sources.settings(board, raw, "fetching", parts)
    try: result = fetching.run(found, cfg, max(0.05, min(float(limit), remaining)))
    except Exception as exc:
        return {"ok": False, "note": str(exc) or exc.__class__.__name__, "at": P.now()}
    return result if isinstance(result, dict) else None


def exchange_deadline(fetch, deadline, total):
    """The exchange leaves the last quarter for the page. After a failed fetch it gets 10 s: a hung remote
    must not cost every round a minute, and `sync --all` goes through the projects one by one."""
    until = deadline - total / 4
    return min(until, time.monotonic() + 10) if fetch and fetch.get("ok") is False else until


def _merge_fetch(found, active, fetch):
    """The fetching answer becomes one source; without the module its last word goes, a failure stays without facts."""
    if fetch is None:
        sync_sources.forget(found, "remote"); return
    ok = fetch.get("ok") is not False
    at = fetch.get("at") if isinstance(fetch.get("at"), str) and fetch.get("at").strip() else P.now()
    note = sync_clean.sanitize_text(str(fetch.get("note") or ""))
    entry = {"facts": {}, "at": at, "ok": ok, "note": note}
    sync_sources._write_source(found, "remote", entry)
    active["remote"] = dict(entry, _fresh=True) if ok else {"at": at, "ok": False, "note": note}


def all_lines(results):
    """One line per problem of a `sync --all` round: failed, killed, could not push, disk full."""
    lines, disk = [], False
    for row in results or []:
        if not isinstance(row, dict):
            continue
        disk = disk or _disk_full(row)
        if row.get("ok") is not False:
            continue
        pid = str(row.get("id") or "?")
        if row.get("stopped"):
            lines.append("%s: the refresh was stopped after 2 minutes" % pid)
        elif row.get("push") is False:
            lines.append("%s: the board could not be sent to the remote" % pid)
        else:
            lines.append("%s: the refresh failed: %s" % (pid, str(row.get("note") or "unknown reason").strip()))
    if disk:
        lines.append("the disk is full")
    return lines


def exchange_result(result):
    text = str(result or "")
    if text.startswith("failed:"):
        return True, text[len("failed:"):].strip() or "failed"
    if text.startswith("local only:"):
        why = text[len("local only:"):].strip()
        if not why or any(why == word or why.startswith(word) for word in BENIGN):
            return False, why
        return True, why
    if text in ("pushed", "same"):
        return False, ""
    return bool(text), text


def failure_since(old, result, now_text):
    old = old if isinstance(old, dict) else {}
    previous = old.get("exchange")
    if isinstance(previous, dict):
        ok_at = previous.get("okAt")
        if isinstance(ok_at, str) and when(ok_at):
            return ok_at
        failed, _ = exchange_result(previous.get("result"))
        stamp = previous.get("at")
        if failed and isinstance(stamp, str) and when(stamp):
            return stamp
    elif isinstance(previous, str) and isinstance(old.get("at"), str) and when(old.get("at")):
        failed, _ = exchange_result(previous)
        if failed:
            return old["at"]
    return now_text


def exchange_info(result, old, now_text):
    old = old if isinstance(old, dict) else {}
    text = str(result or "")
    ok = text in ("pushed", "same")
    previous = old.get("exchange")
    ok_at, at = None, now_text
    if ok:
        ok_at = now_text
    elif isinstance(previous, dict):
        ok_at = previous.get("okAt") if isinstance(previous.get("okAt"), str) else None
        failed, _ = exchange_result(previous.get("result"))
        if not ok_at and failed and isinstance(previous.get("at"), str) and when(previous.get("at")):
            at = previous["at"]
    elif isinstance(previous, str) and previous in ("pushed", "same"):
        ok_at = old.get("at") if isinstance(old.get("at"), str) else None
    return {"at": at, "result": text, "okAt": ok_at}


def exchange_failure(result, since):
    failed, why = exchange_result(result)
    if not failed:
        return None
    why = " ".join(str(why).split())
    return "The board could not be sent to the remote since %s: %s" % (clock(since), why)


def page_failure(result, since, fetch):
    """One cause, one line: a remote that could not be read has its own risk already."""
    failed, why = exchange_result(result)
    unread = fetch and fetch.get("ok") is False and why.startswith(("the remote cannot be reached", "out of time"))
    return exchange_failure(result, since) if failed and not unread else None


def timer_sentence(found, now_text):
    old = P.read_json(os.path.join(found.state_dir, "sync.json"), None)
    last = old.get("lastTimer") if isinstance(old, dict) else None
    moment = when(last)
    if moment is not None:
        if clockmod.age(last, now_text) > TIMER_MINUTES * 60:
            return "The timer has not run since %s." % clock(last)
        return None
    record = P.read_json(os.path.join(found.home, "projects", found.id + ".json"), None)
    added = record.get("addedAt") if isinstance(record, dict) else None
    if added is not None and clockmod.age(added, now_text) > TIMER_MINUTES * 60:
        return "The timer has not run since %s." % clock(added)
    return None


def ring_stopped(result, since, timer_stopped, now_text):
    failed, why = exchange_result(result)
    moment = when(since)
    if failed and moment is not None and clockmod.age(since, now_text) >= FAILURE_RING_HOURS * 3600:
        return exchange_failure(result, since)
    return timer_stopped


def changes_path(found): return os.path.join(found.state_dir, "changes.jsonl")


def append_changes(found, changes, now_text):
    """Keep the recent changes (14 days) and the newest 2000 lines and 500 ids across refreshes."""
    path, entries, raw = changes_path(found), [], b""
    try:
        with open(path, "rb") as handle: raw = handle.read()
    except OSError: pass
    text = raw.decode("utf-8", "replace")
    lines = [line for line in text.splitlines() if line.strip()]
    for line in lines:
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
    if added or len(lines) > KEEP_LINES:
        os.makedirs(found.state_dir, exist_ok=True)
        if added:
            lines = lines + [json.dumps(item, sort_keys=True, ensure_ascii=False) for item in added]
        if len(lines) > KEEP_LINES:  # the file keeps the newest lines and is rewritten by rename
            lines = lines[-KEEP_LINES:]
            tmp = path + ".new-%d" % os.getpid()
            try:
                with open(tmp, "w", encoding="utf-8") as handle:
                    for line in lines: handle.write(line + "\n")
                os.replace(tmp, path)
            except BaseException:
                try: os.unlink(tmp)
                except OSError: pass
                raise
        else:
            with open(path, "a", encoding="utf-8") as handle:
                if text and not text.endswith("\n"): handle.write("\n")
                for item in added: handle.write(json.dumps(item, sort_keys=True, ensure_ascii=False) + "\n")
    cutoff = (when(now_text) or datetime.now(timezone.utc)) - timedelta(days=CHANGE_DAYS)
    recent = [(moment, item) for item in entries + added for moment in [when(item.get("at"))] if moment and moment >= cutoff]
    recent.sort(key=lambda pair: pair[0], reverse=True)
    keys = ("at", "kind", "part", "text", "label", "url")
    return [{key: item.get(key) for key in keys} for _moment, item in recent]


def command_exit(cwd=None):
    """Exit code of board sync: 1 with one line when the last exchange failed."""
    found = P.find(cwd or os.getcwd())
    if found is None or not os.path.isfile(os.path.join(found.home, "projects", found.id + ".json")):
        return 0
    data = P.read_json(os.path.join(found.state_dir, "sync.json"), None)
    exchange = data.get("exchange") if isinstance(data, dict) else None
    if not isinstance(exchange, dict):
        return 0
    failed, _ = exchange_result(exchange.get("result"))
    if not failed:
        return 0
    since = exchange.get("okAt") or exchange.get("at") or (data.get("at") if isinstance(data, dict) else None)
    line = exchange_failure(exchange.get("result"), since)
    if line:
        print(line)
        return 1
    return 0


def missing_refs(found, board):
    """Branches the settings name that this copy does not have: their documents and lists would be missing without a word."""
    return sorted({"the branch %s is not in this copy of the project" % spec["ref"]
                   for spec in mdtext.settings_refs(board if isinstance(board, dict) else {})
                   if mdtext.resolve_ref(found, spec["ref"]) is None})

def page_risks(problems, hits, pending, quarantined, failure, timer_line, notes, stopped=None, jumped_clock=False):
    out = []
    if pending:
        out.append({"what": "%d saved %s wait to be filed" % (pending, "item" if pending == 1 else "items"),
                    "why": None, "label": None, "url": None})
    if quarantined:
        out.append({"what": "%d saved %s could not be filed" % (len(quarantined), "item" if len(quarantined) == 1 else "items"),
                    "why": "; ".join(str(row.get("why") or "") for row in quarantined) or None,
                    "label": None, "url": None})
    if not quarantined and problems:
        out.append({"what": "%d saved %s could not be filed" % (len(problems), "item" if len(problems) == 1 else "items"),
                    "why": "; ".join(problems), "label": None, "url": None})
    if hits:
        out.append({"what": "A text was hidden", "why": "looks like a secret", "label": None, "url": None})
    if failure:
        out.append({"what": failure, "why": None, "label": None, "url": None})
    if timer_line:
        out.append({"what": timer_line, "why": None, "label": None, "url": None})
    if isinstance(stopped, dict) and str(stopped.get("why") or "").strip():
        out.append({"what": str(stopped["why"]).strip(), "why": None, "label": None, "url": None})
    if jumped_clock:
        out.append({"what": JUMPED, "why": None, "label": None, "url": None})
    for note in notes or []:
        if isinstance(note, str) and note.strip():
            out.append({"what": "Nothing found with these settings", "why": note, "label": None, "url": None})
    return out
