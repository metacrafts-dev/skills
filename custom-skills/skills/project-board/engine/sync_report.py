"""Reporting helpers for a refresh: changes, exchange result, timer risk, ring reason and page risks."""
import json, os
from datetime import datetime, timedelta, timezone
from . import project as P

TIMER_MINUTES, FAILURE_RING_HOURS = 10, 2
KEEP_IDS, CHANGE_DAYS = 500, 14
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


def timer_sentence(found, now_text):
    old = P.read_json(os.path.join(found.state_dir, "sync.json"), None)
    now = when(now_text) or datetime.now(timezone.utc)
    last = old.get("lastTimer") if isinstance(old, dict) else None
    moment = when(last)
    if moment is not None:
        if (now - moment).total_seconds() > TIMER_MINUTES * 60:
            return "The timer has not run since %s." % clock(last)
        return None
    record = P.read_json(os.path.join(found.home, "projects", found.id + ".json"), None)
    added = record.get("addedAt") if isinstance(record, dict) else None
    moment = when(added)
    if moment is not None and (now - moment).total_seconds() > TIMER_MINUTES * 60:
        return "The timer has not run since %s." % clock(added)
    return None


def ring_stopped(result, since, timer_stopped, now_text):
    failed, why = exchange_result(result)
    now = when(now_text) or datetime.now(timezone.utc)
    moment = when(since)
    if failed and moment is not None and (now - moment).total_seconds() >= FAILURE_RING_HOURS * 3600:
        return exchange_failure(result, since)
    return timer_stopped


def changes_path(found): return os.path.join(found.state_dir, "changes.jsonl")


def append_changes(found, changes, now_text):
    """Keep the recent changes (14 days) and the newest 500 ids across refreshes."""
    path, entries, raw = changes_path(found), [], b""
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


def page_risks(problems, hits, pending, quarantined, failure, timer_line, notes):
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
    for note in notes or []:
        if isinstance(note, str) and note.strip():
            out.append({"what": "Nothing found with these settings", "why": note, "label": None, "url": None})
    return out
