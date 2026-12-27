"""Telegram ringing for new questions and for a stopped refresh; nothing gives up in silence."""
import html
import json
import os

from . import clock, project as project_mod, safe

MAX_ATTEMPTS = 5
MAX_LINES = 5
HOUR = 3600.0
WHY_LIMIT = 120


def _paths(folder, cfg):
    def where(key):
        raw = cfg.get(key)
        if not isinstance(raw, str) or not raw.strip():
            return None
        path = os.path.expanduser(raw.strip())
        return path if os.path.isabs(path) else os.path.abspath(os.path.join(folder, path))
    return where("tokenFile"), where("chatIdFile")


def _config(found):
    folder = project_mod.paths()["config"]
    cfg = project_mod.read_json(os.path.join(folder, "ring.json"), None)
    if not isinstance(cfg, dict):
        return None
    token_file, chat_file = _paths(folder, cfg)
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
        return _dotenv(raw, key) if key else (raw.strip() or None)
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


def _dotenv(raw, key):
    """NAME=value lines: the line of the key wins, without quotes; comments and other lines are ignored."""
    for line in raw.splitlines():
        text = line.strip()
        if text.startswith("export "):
            text = text[len("export "):].lstrip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        name, _sep, value = text.partition("=")
        if name.strip() == key:
            return _unquoted(value.strip()) or None
    return None if "=" in raw else (raw.strip() or None)  # a whole file is never the secret


def _unquoted(value):
    return value[1:-1] if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'" else value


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


def _why(answer, cfg):
    """Telegram's own description, cleaned, at most 120 characters, never the token or the chat id."""
    text = str(answer or "").strip()
    why = ""
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            why = str(data.get("description") or data.get("error_code") or "")
    except ValueError:
        why = text.splitlines()[0] if text else ""
    cleaned, _hits = safe.clean(safe.no_login(why))
    why = cleaned if isinstance(cleaned, str) else "[hidden]"
    for secret in (cfg.get("token"), cfg.get("chat")):
        if secret and str(secret) in why:
            why = why.replace(str(secret), "[hidden]")
    return why[:WHY_LIMIT].strip() or "no description"


def _send(cfg, text, timeout=25):
    """Send one HTML message; returns (sent, why not). Address, chat id and text live in curl's stdin config."""
    args = ["-sS", "--max-time", "20", "--config", "-"]
    lines = ['url = "https://api.telegram.org/bot%s/sendMessage"' % _conf_quote(cfg["token"]),
             'data-urlencode = "chat_id=%s"' % _conf_quote(cfg["chat"]),
             'data-urlencode = "parse_mode=HTML"',
             'data-urlencode = "text=%s"' % _conf_quote(_clean(text))]
    config = "\n".join(lines) + "\n"
    try:
        out = project_mod.run("curl", args, input=config, timeout=max(1, timeout))
    except Exception as exc:
        return False, _why(str(exc), cfg)
    low = str(out or "").strip().lower()
    if not low:
        return True, ""
    try:
        answer = json.loads(out)
        if isinstance(answer, dict) and "ok" in answer:
            return bool(answer["ok"]), ("" if answer["ok"] else _why(out, cfg))
    except ValueError:
        pass
    ok = not any(word in low for word in ("error", "fail", "refused", "denied", "unauthorized"))
    return ok, ("" if ok else _why(out, cfg))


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
            row = {"asked": entry.get("asked"), "done": bool(entry.get("done")),
                   "tries": int(entry.get("tries") or 0), "lastTry": entry.get("lastTry")}
            if row["done"] and row["tries"] >= MAX_ATTEMPTS:  # the old rule gave up without ever sending
                row["done"], row["tries"], row["lastTry"] = False, MAX_ATTEMPTS, None
            clean[str(qid)] = row
    stopped = data.get("stopped") if isinstance(data.get("stopped"), dict) else None
    if stopped is not None:
        stopped = {"key": stopped.get("key"), "done": bool(stopped.get("done")),
                   "tries": int(stopped.get("tries") or 0), "lastTry": stopped.get("lastTry")}
        if stopped["done"] and stopped["tries"] >= MAX_ATTEMPTS:
            stopped["done"], stopped["tries"], stopped["lastTry"] = False, MAX_ATTEMPTS, None
    failing = data.get("failing") if isinstance(data.get("failing"), dict) else None
    return {"questions": clean, "stopped": stopped, "failing": failing}


def _due(entry, now):
    """Due for another try: under five tries always, after that at most once per hour; a future time is due."""
    if (entry.get("tries", 0) or 0) < MAX_ATTEMPTS:
        return True
    return clock.age(entry.get("lastTry"), now) >= HOUR


def _fail(state, entry, now, why):
    state["failing"] = {"since": (state.get("failing") or {}).get("since") or now, "why": why}
    entry["tries"] = entry.get("tries", 0) + 1
    entry["lastTry"] = now


def ring(found, waiting, stopped, timeout=None):
    """Ring the owner for new waiting questions and a stopped refresh; a question is never marked done un-rung."""
    state_dir = found.state_dir
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    path = os.path.join(state_dir, "rung.json")
    now = project_mod.now()
    first = not os.path.exists(path)
    state = _load(path)
    rows = [row for row in (waiting or []) if isinstance(row, dict) and row.get("id")]
    for row in rows:
        qid = str(row.get("id"))
        asked = row.get("asked") or row.get("at")
        later = bool(row.get("later")) and not row.get("urgent")
        entry = state["questions"].get(qid)
        if entry is None or entry.get("asked") != asked:
            state["questions"][qid] = {"asked": asked, "done": bool(first and not later), "tries": 0, "lastTry": None}
        elif first and not later:
            entry["done"] = True
    stop_key = "stopped" if stopped is True else (str(stopped) if stopped else None)
    if first:
        state["stopped"] = {"key": stop_key, "done": True, "tries": 0, "lastTry": None} if stop_key else None
        project_mod.write_json(path, state)
        return "first refresh: marked %d questions" % len(rows)
    if not stop_key:
        state["stopped"] = None
    elif state["stopped"] is None or state["stopped"].get("key") != stop_key:
        state["stopped"] = {"key": stop_key, "done": False, "tries": 0, "lastTry": None}
    cfg = _config(found)
    if cfg is None:
        project_mod.write_json(path, state)
        return "no ring settings"
    pending, seen = [], set()
    for row in rows:
        qid = str(row.get("id"))
        entry = state["questions"].get(qid)
        if qid in seen or entry is None or entry.get("done") or not _due(entry, now):
            continue
        if row.get("later") and not row.get("urgent"):
            continue
        seen.add(qid)
        pending.append(row)
    sent, why = 0, None
    if pending:
        ok, bad = _send(cfg, _question_message(found, pending, cfg["link"]), timeout or 25)
        if ok:
            sent += 1
            for row in pending:
                entry = state["questions"][str(row.get("id"))]
                entry["done"], entry["tries"], entry["lastTry"] = True, 0, None  # the failing streak is over
        else:
            why = bad
            for row in pending:
                _fail(state, state["questions"][str(row.get("id"))], now, why)
    stop = state["stopped"]
    if stop_key and stop and stop.get("key") == stop_key and not stop.get("done") and _due(stop, now):
        ok, bad = _send(cfg, _stopped_message(found, stopped, cfg["link"]), timeout or 25)
        if ok:
            sent += 1
            stop["done"], stop["tries"], stop["lastTry"] = True, 0, None
        else:
            why = bad
            _fail(state, stop, now, why)
    if sent:
        state.pop("failing", None)  # a message went through: the trouble is over
    project_mod.write_json(path, state)
    if sent:
        return "rung %d" % sent
    if why is not None:
        return "send failed"
    return "nothing new"


def trouble(found):
    """`Messages to the phone fail since HH:MM: <why>` while sending fails; None when nothing is wrong."""
    folder = project_mod.paths()["config"]
    cfg = project_mod.read_json(os.path.join(folder, "ring.json"), None)
    if not isinstance(cfg, dict):
        return None
    token_file, chat_file = _paths(folder, cfg)
    if not token_file or not chat_file:
        return None  # the settings name no files: ring only says "no ring settings"
    for path, key in ((token_file, cfg.get("tokenKey")), (chat_file, None)):
        if not _secret(path, key):
            return "Messages to the phone cannot be sent: %s gives no key" % path
    data = project_mod.read_json(os.path.join(found.state_dir, "rung.json"), None)
    failing = data.get("failing") if isinstance(data, dict) and isinstance(data.get("failing"), dict) else None
    if not isinstance(failing, dict) or not str(failing.get("why") or "").strip():
        return None
    shown = ""
    for part in str(failing.get("since") or "").split("T"):
        if len(part) >= 5 and part[2] == ":":
            shown = part[:5]
            break
    if shown:
        return "Messages to the phone fail since %s: %s" % (shown, str(failing["why"]).strip())
    return "Messages to the phone fail: %s" % str(failing["why"]).strip()
