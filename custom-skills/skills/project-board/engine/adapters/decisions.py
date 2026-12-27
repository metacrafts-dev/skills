"""Decisions adapter: ADR folders and decisions*.md tables."""
import os, re
from .. import mdtext, safe
NAME, EVERY = "decisions", 600
_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?)\b")
_QUOTES = (re.compile(r'"([^"]+)"'), re.compile(r"\u201c([^\u201d]+)\u201d"), re.compile(r"\u00ab([^\u00bb]+)\u00bb"))
_STATUS_WORDS = re.compile(r"(?i)\b(decided|accepted)\b")

def _board_value(settings, key, default=None):
    if isinstance(settings, dict):
        if key in settings: return settings[key]
        board = settings.get("board")
        if isinstance(board, dict) and key in board: return board[key]
    return default

def _adr_path(path):
    low = path.lower()
    if not low.endswith(".md"): return False
    return any(low.startswith(prefix) for prefix in ("docs/adr/", "docs/decisions/", "adr/"))

def _table_path(path):
    base = os.path.basename(path).lower()
    return base.startswith("decisions") and base.endswith(".md")

def _norm_date(text):
    text = text.strip()
    return text.replace(" ", "T", 1) if " " in text and "T" not in text else text

def _status_word(body, fields):
    raw = fields.get("status")
    if not raw:
        for line in body.split("\n"):
            s = re.sub(r"^\s*(?:[-*+]\s+)?", "", line.strip())
            plain = re.sub(r"[*_\x60]", "", s)
            m = re.match(r"(?i)^status\s*:\s*(.+)$", plain)
            if m:
                raw = m.group(1)
                break
    if not raw:
        lines = body.split("\n")
        for i, line in enumerate(lines):
            m = re.match(r"^\s{0,3}#{1,6}\s+status\b\s*:?\s*(.*)$", line, re.I)
            if m:
                raw = m.group(1).strip()
                if not raw:
                    raw = next((x.strip() for x in lines[i + 1:] if x.strip()), "")
                break
    if not raw: return None
    plain = mdtext.strip_marks(raw).strip()
    m = re.match(r"[A-Za-z\u0600-\u06FF]+", plain)
    return m.group(0).lower() if m else None

def _date_of(text, fields):
    for key in ("date", "at", "created", "updated", "when"):
        value = fields.get(key)
        if value:
            found = _DATE.search(str(value))
            if found: return _norm_date(found.group(1))
            if str(value).strip(): return str(value).strip()
    for line in text.split("\n"):
        plain = re.sub(r"[*_\x60]", "", line.strip())
        plain = re.sub(r"^(?:[-*+]\s+)?", "", plain)
        m = re.match(r"(?i)^date\s*:\s*(.+)$", plain)
        if m:
            found = _DATE.search(m.group(1))
            if found: return _norm_date(found.group(1))
    found = _DATE.search(text)
    return _norm_date(found.group(1)) if found else None

def _unique(base, used):
    if base not in used:
        used.add(base)
        return base
    number = 2
    while "%s-%d" % (base, number) in used:
        number += 1
    found = "%s-%d" % (base, number)
    used.add(found)
    return found

def _adr_row(entry, text, used, updated):
    path = entry["path"]
    fields, body = mdtext.split_front_matter(text)
    stem = os.path.basename(path)[:-3].replace("-", " ").replace("_", " ")
    ask = mdtext.title(text, fallback=stem) or stem
    status = _status_word(body, fields)
    if status and status.startswith("superseded"):
        ask = ask + " (replaced)"
    return {"id": _unique(safe.ident(path) or "adr", used), "ask": ask, "words": None,
            "at": _date_of(text, fields), "label": path, "url": None,
            "path": path, "ref": entry.get("ref"), "blob": entry.get("blob"), "updated": updated}

def _quoted(cells):
    for cell in cells:
        for pattern in _QUOTES:
            m = pattern.search(cell)
            if m:
                value = mdtext.collapse(mdtext.strip_marks(m.group(1)))
                if value: return value
    return None

def _table_rows(entry, text, used, updated):
    path = entry["path"]
    stem = os.path.basename(path)[:-3]
    rows = []
    id_names = {"id", "key", "ref", "code", "#", "no", "number", "num"}
    ask_names = {"decision", "decided", "choice", "what", "question", "item", "title", "ask", "description", "topic", "rule"}
    for table in mdtext.tables(text):
        header = [mdtext.collapse(mdtext.strip_marks(cell)).lower() for cell in table["header"]]
        id_idx = next((i for i, h in enumerate(header) if h in id_names), None)
        ask_idx = next((i for i, h in enumerate(header) if h in ask_names), None)
        for number, cells in enumerate(table["rows"], 1):
            if not any(_STATUS_WORDS.search(mdtext.strip_marks(cell)) for cell in cells):
                continue
            raw_id = None
            if id_idx is not None and id_idx < len(cells):
                raw_id = mdtext.collapse(mdtext.strip_marks(cells[id_idx]))
            if not raw_id:
                for cell in cells:
                    value = mdtext.collapse(mdtext.strip_marks(cell))
                    if re.fullmatch(r"[A-Za-z]{0,4}[-_]?\d+[A-Za-z0-9_-]*", value):
                        raw_id = value
                        break
            if not raw_id:
                raw_id = "R%d" % number
            ask = ""
            if ask_idx is not None and ask_idx < len(cells):
                ask = mdtext.collapse(mdtext.strip_marks(cells[ask_idx]))
            if not ask:
                choices = []
                for i, cell in enumerate(cells):
                    if i == id_idx: continue
                    value = mdtext.collapse(mdtext.strip_marks(cell))
                    if not value or _STATUS_WORDS.search(value) or _DATE.fullmatch(value): continue
                    if _quoted([cell]) == value: continue
                    choices.append((len(value), value))
                ask = max(choices)[1] if choices else (mdtext.collapse(mdtext.strip_marks(cells[0])) if cells else "")
            at = None
            for cell in cells:
                found = _DATE.search(mdtext.strip_marks(cell))
                if found:
                    at = _norm_date(found.group(1))
                    break
            rows.append({"id": _unique("%s:%s" % (stem, raw_id), used), "ask": ask,
                         "words": _quoted(cells), "at": at, "label": path, "url": None,
                         "path": path, "ref": entry.get("ref"), "blob": entry.get("blob"), "updated": updated})
    return rows

def _candidates(tree):
    mapping = tree()
    adr, table = [], []
    for path in sorted(mapping):
        entry = mapping[path]
        if mdtext.skip_path(path) or entry["mode"] == "120000" or entry["type"] != "blob" or not entry["mode"].startswith("100"):
            continue
        if _adr_path(path): adr.append(entry)
        if _table_path(path): table.append(entry)
    return adr, table

def detect(project, settings):
    adr, table = _candidates(mdtext.Tree(project, settings))
    deny = _board_value(settings, "denyPaths", []) or []
    return any(not safe.denied(e["path"], deny) for e in adr + table)

def collect(project, settings, before):
    deny = _board_value(settings, "denyPaths", []) or []
    tree = mdtext.Tree(project, settings)
    adr, table = _candidates(tree)
    wanted = [e for e in adr + table if not safe.denied(e["path"], deny)]
    blobs = tree.blobs(wanted)
    used, decided, times = set(), [], {}
    for entry in wanted:
        text = mdtext.text_of(blobs.get(entry["blob"]))
        if text is None: continue
        if entry["ref"] not in times: times[entry["ref"]] = tree.commits(entry["ref"])
        updated = times[entry["ref"]].get(entry["path"])
        if entry in adr:
            decided.append(_adr_row(entry, text, used, updated))
        if entry in table:
            decided.extend(_table_rows(entry, text, used, updated))
    decided.sort(key=lambda row: row.get("at") or "", reverse=True)
    return {"decided": decided}
