"""What check says first: how sending to the remote went, what waits in the inbox, what a merge left out."""
import json
from datetime import datetime, timezone

TIMER_MINUTES = 10  # the timer runs every two minutes; ten minutes without a tick mean that it stopped
MERGE_DAYS = 7


def parse(text):
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def age_minutes(text, now):
    moment = parse(text)
    if not moment or not now:
        return None
    return (now - moment).total_seconds() / 60.0


def cut(text, limit=240):
    flat = " ".join(str(text if text is not None else "").split())
    return flat if len(flat) <= limit else flat[:limit - 4].rstrip() + "..."


def _shown(value):
    return cut(json.dumps(value, sort_keys=True, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value), 80)


def _rows(function, project_id):
    try:
        return list(function(project_id)) if callable(function) else []
    except Exception:
        return []


def sending_lines(project, sync_data):
    """What check says first: the phone, how sending to the remote went, what waits in the inbox."""
    data = sync_data if isinstance(sync_data, dict) else {}
    lines = []
    try: from . import ring; trouble = ring.trouble(project)
    except Exception: trouble = None
    if trouble: lines.append(cut(trouble))
    exchange = data.get("exchange")
    if isinstance(exchange, dict):
        result = exchange.get("result")
        if isinstance(result, str) and result.strip() and result.strip() not in ("pushed", "same"):
            why = result.strip()
            for head in ("failed: ", "local only: "):
                if why.startswith(head):
                    why = why[len(head):]
            since = exchange.get("okAt") or exchange.get("at")
            since = since if isinstance(since, str) and since.strip() else "the last refresh"
            lines.append("Last sending to the remote failed: %s. Since %s." % (cut(why, 160), since))
    from . import inbox
    pending = data.get("pending")
    if not (isinstance(pending, int) and not isinstance(pending, bool)):
        pending = len(_rows(getattr(inbox, "take", None), project.id))
    if pending > 0:
        lines.append("%d saves wait to be filed." % pending)
    rows = data.get("quarantined")
    if not isinstance(rows, list):
        rows = _rows(getattr(inbox, "quarantined", None), project.id)
    reasons = {}
    for row in rows:
        if isinstance(row, dict):
            why = cut(str(row.get("why") or "refused"), 160)
            reasons[why] = reasons.get(why, 0) + 1
    for why, count in sorted(reasons.items(), key=lambda pair: (-pair[1], pair[0])):
        lines.append("%d saves could not be filed: %s. See: board show inbox" % (count, why))
    return lines


def timer_lines(sync_data, now_dt):
    """The timer ticked within the last ten minutes, or it stopped."""
    last = sync_data.get("lastTimer") if isinstance(sync_data, dict) else None
    age = age_minutes(last, now_dt) if isinstance(last, str) else None
    return [] if age is not None and age <= TIMER_MINUTES else ["The timer is stopped. Run: board setup"]


def merge_lines(store, now_dt):
    """What a merge left out in the last seven days: the value that was dropped and the one that was kept."""
    try:
        notes = store.read("merge-notes.json")
    except Exception:
        return []
    rows = notes.get("conflicts") if isinstance(notes, dict) and isinstance(notes.get("conflicts"), list) else []
    lines = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        age = age_minutes(row.get("at"), now_dt)
        if age is None or age > MERGE_DAYS * 24 * 60:
            continue
        lines.append(cut("A merge left out %s %s: %s. It kept: %s."
                         % (row.get("path"), row.get("key"), _shown(row.get("dropped")), _shown(row.get("kept"))), 300))
    return lines


def _entry_text(entry):
    args = entry.get("args") if isinstance(entry.get("args"), dict) else {}
    raw = args.get("raw") if isinstance(args.get("raw"), dict) else {}
    fields = args.get("fields")
    if isinstance(fields, list) and fields:
        return cut(" ".join("%s=%s" % (pair[0], pair[1]) for pair in fields
                            if isinstance(pair, (list, tuple)) and len(pair) == 2), 120)
    for value in (args.get("text"), raw.get("ask"), raw.get("name"), args.get("what"), args.get("id"), raw.get("id")):
        if isinstance(value, str) and value.strip():
            return cut(value, 120)
    return ""


def inbox_lines(project):
    """Every request that waits and every one that was refused: id, kind, text, and the reason."""
    from . import inbox
    lines = []
    for entry in _rows(getattr(inbox, "take", None), project.id):
        lines.append("%s  %s  %s" % (entry.get("id"), entry.get("op"), _entry_text(entry)))
    for entry in _rows(getattr(inbox, "quarantined", None), project.id):
        lines.append("%s  %s  %s  %s" % (entry.get("id"), entry.get("op"), _entry_text(entry),
                                         cut(entry.get("why") or "refused", 160)))
    return lines or ["The inbox is empty."]
