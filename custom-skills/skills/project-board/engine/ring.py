"""Telegram ringing for new questions and for a stopped refresh."""
import html
import json
import os

from . import project as project_mod, safe

MAX_ATTEMPTS = 5
MAX_LINES = 5


def _config(found):
    folder = project_mod.paths()["config"]
    cfg = project_mod.read_json(os.path.join(folder, "ring.json"), None)
    if not isinstance(cfg, dict):
        return None
    def where(key):
        raw = cfg.get(key)
        if not isinstance(raw, str) or not raw.strip():
            return None
        path = os.path.expanduser(raw.strip())
        return path if os.path.isabs(path) else os.path.abspath(os.path.join(folder, path))
    token_file, chat_file = where("tokenFile"), where("chatIdFile")
    if not token_file or not chat_file:
        return None
    token = _secret(token_file, cfg.get("tokenKey"))
    chat = _secret(chat_file, None)
    if not token or not chat:
        return None
    link = cfg.get("link") if isinstance(cfg.get("link"), str) and cfg.get("link").strip() else None
    return {"token": token, "chat": chat, "link": link}


def _secret(path, key):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = handle.read()
    except OSError:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return raw.strip() or None
    if isinstance(data, dict):
        if key and key in data:
            value = data[key]
        else:
            value = next((data[k] for k in ("token", "value", "key", "chatId", "chat_id", "id")
                          if isinstance(data.get(k), (str, int))), None)
        return str(value).strip() if value not in (None, "") else None
    if isinstance(data, (str, int)):
        return str(data).strip()
    return None


def _conf_quote(text):
    return str(text).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _clean(text):
    """Text that goes to Telegram and the dry log never carries a secret."""
    fn = getattr(safe, "clean", None)
    if fn is not None:
        try:
            value, _hits = fn(text)
            return value if isinstance(value, str) else str(value)
        except Exception:
            pass
    return "[hidden: looks like a secret]" if safe.looks_secret(text) else text


def _send(cfg, text, timeout=25):
    """Send one HTML message; address, chat id and text all live in curl's stdin config."""
    args = ["-sS", "--max-time", "20", "--config", "-"]
    lines = ['url = "https://api.telegram.org/bot%s/sendMessage"' % _conf_quote(cfg["token"]),
             'data-urlencode = "chat_id=%s"' % _conf_quote(cfg["chat"]),
             'data-urlencode = "parse_mode=HTML"',
             'data-urlencode = "text=%s"' % _conf_quote(_clean(text))]
    config = "\n".join(lines) + "\n"
    try:
        out = project_mod.run("curl", args, input=config, timeout=max(1, timeout))
    except Exception:
        return False
    low = str(out or "").strip().lower()
    if not low:
        return True
    try:
        answer = json.loads(out)
        if isinstance(answer, dict) and "ok" in answer:
            return bool(answer["ok"])
    except ValueError:
        pass
    return not any(word in low for word in ("error", "fail", "refused", "denied", "unauthorized"))


def _question_lines(rows):
    lines = []
    for row in rows[:MAX_LINES]:
        ask = row.get("ask") if isinstance(row, dict) else row
        lines.append("- " + html.escape(_clean(str(ask or "")), quote=False))
    if len(rows) > MAX_LINES:
        lines.append("and %d more" % (len(rows) - MAX_LINES))
    return lines


def _question_message(found, rows, link):
    name = html.escape(str(found.name or found.slug or "project"), quote=False)
    lines = ["<b>[%s] needs you</b>" % name] + _question_lines(rows)
    if link:
        lines.append(link)
    return "\n".join(lines)


def _stopped_message(found, reason, link):
    name = html.escape(str(found.name or found.slug or "project"), quote=False)
    text = "<b>[%s] Updating stopped</b>" % name
    if isinstance(reason, str) and reason.strip():
        text += "\n" + html.escape(_clean(reason.strip()), quote=False)
    if link:
        text += "\n" + link
    return text


def _load(path):
    data = project_mod.read_json(path, None)
    if not isinstance(data, dict):
        data = {}
    questions = data.get("questions") if isinstance(data.get("questions"), dict) else {}
    clean = {}
    for qid, entry in questions.items():
        if isinstance(entry, dict):
            clean[str(qid)] = {"asked": entry.get("asked"), "done": bool(entry.get("done")),
                               "tries": int(entry.get("tries") or 0)}
    stopped = data.get("stopped") if isinstance(data.get("stopped"), dict) else None
    if stopped is not None:
        stopped = {"key": stopped.get("key"), "done": bool(stopped.get("done")),
                   "tries": int(stopped.get("tries") or 0)}
    return {"questions": clean, "stopped": stopped}


def ring(found, waiting, stopped, timeout=None):
    """Ring the owner for new waiting questions and a stopped refresh."""
    state_dir = found.state_dir
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    path = os.path.join(state_dir, "rung.json")
    first = not os.path.exists(path)
    state = _load(path)
    rows = [row for row in (waiting or []) if isinstance(row, dict) and row.get("id")]
    current = {}
    for row in rows:
        qid = str(row.get("id"))
        asked = row.get("asked") or row.get("at")
        current[qid] = asked
        later = bool(row.get("later")) and not row.get("urgent")
        entry = state["questions"].get(qid)
        if entry is None or entry.get("asked") != asked:
            state["questions"][qid] = {"asked": asked, "done": bool(first and not later), "tries": 0}
        elif first and not later:
            entry["done"] = True
    stop_key = None
    if stopped:
        stop_key = "stopped" if stopped is True else str(stopped)
    if first:
        if stop_key:
            state["stopped"] = {"key": stop_key, "done": True, "tries": 0}
        else:
            state["stopped"] = None
        project_mod.write_json(path, state)
        return "first refresh: marked %d questions" % len(rows)
    if not stop_key:
        state["stopped"] = None
    elif state["stopped"] is None or state["stopped"].get("key") != stop_key:
        state["stopped"] = {"key": stop_key, "done": False, "tries": 0}
    cfg = _config(found)
    if cfg is None:
        project_mod.write_json(path, state)
        return "no ring settings"
    pending, seen = [], set()
    for row in rows:
        qid = str(row.get("id"))
        entry = state["questions"].get(qid)
        if qid in seen or entry is None or entry.get("done") or entry.get("tries", 0) >= MAX_ATTEMPTS:
            continue
        if row.get("later") and not row.get("urgent"):
            continue
        seen.add(qid)
        pending.append(row)
    sent = 0
    failed = False
    if pending:
        if _send(cfg, _question_message(found, pending, cfg["link"]), timeout or 25):
            sent += 1
            for row in pending:
                state["questions"][str(row.get("id"))]["done"] = True
        else:
            failed = True
            for row in pending:
                entry = state["questions"][str(row.get("id"))]
                entry["tries"] = entry.get("tries", 0) + 1
                if entry["tries"] >= MAX_ATTEMPTS:
                    entry["done"] = True
    stop = state["stopped"]
    if stop_key and stop and stop.get("key") == stop_key and not stop.get("done") and stop.get("tries", 0) < MAX_ATTEMPTS:
        if _send(cfg, _stopped_message(found, stopped, cfg["link"]), timeout or 25):
            sent += 1
            stop["done"] = True
        else:
            failed = True
            stop["tries"] = stop.get("tries", 0) + 1
            if stop["tries"] >= MAX_ATTEMPTS:
                stop["done"] = True
    project_mod.write_json(path, state)
    if failed and not sent:
        return "send failed"
    if sent:
        return "rung %d" % sent
    return "nothing new"
