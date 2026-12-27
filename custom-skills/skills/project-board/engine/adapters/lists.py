"""Lists adapter: checklists, Box tables and JSON 'only on paper' lists."""
import json, re
from .. import mdtext, safe
NAME, EVERY = "lists", 600

def _specs(settings):
    if isinstance(settings, (list, tuple)):
        raw = settings
    elif isinstance(settings, dict):
        raw = settings.get("lists")
        if raw is None and ("path" in settings or "kind" in settings):
            raw = [settings]
    else:
        raw = []
    if isinstance(raw, dict):
        raw = [raw]
    return [s for s in raw if isinstance(s, dict)] if isinstance(raw, (list, tuple)) else []

def _read_settings(settings, spec):
    board = settings.get("board") if isinstance(settings, dict) and isinstance(settings.get("board"), dict) else {}
    deny = []
    if isinstance(settings, dict):
        deny = settings.get("denyPaths") if settings.get("denyPaths") is not None else board.get("denyPaths")
    deny = [deny] if isinstance(deny, str) else list(deny) if isinstance(deny, (list, tuple)) else []
    if spec.get("ref"):
        return {"readRefs": [{"ref": str(spec["ref"])}], "denyPaths": deny}
    if isinstance(settings, dict):
        refs = settings.get("readRefs")
        if refs is None:
            refs = board.get("readRefs")
        if refs:
            return {"readRefs": refs, "denyPaths": deny}
        main = settings.get("mainRef") or board.get("mainRef")
        if main:
            return {"readRefs": [main], "denyPaths": deny}
    return {"readRefs": ["main"], "denyPaths": deny}

def _read_file(project, settings, spec):
    tree = mdtext.Tree(project, _read_settings(settings, spec))
    entry = tree().get(str(spec.get("path") or ""))
    if not entry or entry["mode"] == "120000" or entry["type"] != "blob" or not entry["mode"].startswith("100"):
        return None
    text = mdtext.text_of(tree.blobs([entry]).get(entry["blob"]))
    return text

def _label(entry, spec):
    if not isinstance(entry, dict):
        return None
    column = spec.get("idColumn")
    keys = [column] if column else ["name", "title", "id", "label"]
    for key in keys:
        if key in entry and entry[key] is not None and not isinstance(entry[key], (dict, list)):
            value = mdtext.collapse(mdtext.strip_marks(str(entry[key])))
            if value:
                return value
    return None

def _checklist(text):
    items = mdtext.checkboxes(text)
    done = sum(1 for checked, _ in items if checked)
    nxt = next((label or None for checked, label in items if not checked), None)
    return len(items), done, nxt

def _table(text, spec):
    total, done, nxt = 0, 0, None
    id_column = str(spec.get("idColumn") or "").strip().lower()
    for table in mdtext.tables(text):
        header = [mdtext.collapse(mdtext.strip_marks(cell)).lower() for cell in table["header"]]
        box_idx = next((i for i, h in enumerate(header) if h == "box"), None)
        if box_idx is None:
            continue
        if id_column:
            label_idx = next((i for i, h in enumerate(header) if h == id_column), None)
        else:
            label_idx = next((i for i, h in enumerate(header) if h in ("name", "title", "id", "label")), None)
        for cells in table["rows"]:
            if box_idx >= len(cells):
                continue
            box = mdtext.strip_marks(cells[box_idx]).strip().lower()
            match = re.match(r"^\[([ x])\]", box)
            if not match:
                continue
            total += 1
            if match.group(1) == "x":
                done += 1
            elif nxt is None:
                label = mdtext.collapse(mdtext.strip_marks(cells[label_idx])) if label_idx is not None and label_idx < len(cells) else ""
                nxt = label or None
    return total, done, nxt

def _entries(data):
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        for key in ("items", "entries", "tasks", "list", "lists", "rows"):
            if isinstance(data.get(key), list):
                return [item for item in data[key] if isinstance(item, dict)]
        if data and all(isinstance(value, dict) for value in data.values()):
            return list(data.values())
        if any(not isinstance(value, (dict, list)) for value in data.values()):
            return [data]
    return []

def _json(text, spec):
    try:
        data = json.loads(text)
    except ValueError:
        return None
    entries = _entries(data)
    key, value, done_value = spec.get("key"), spec.get("value"), spec.get("done")
    total, done, nxt = 0, 0, None
    for entry in entries:
        if key is not None:
            current = entry.get(key)
            if current == value:
                total += 1
                if nxt is None:
                    nxt = _label(entry, spec)
                continue
            if done_value is not None:
                if current == done_value:
                    total += 1
                    done += 1
                continue
        if done_value is None:
            total += 1
            done += 1
    if done_value is None and total == 0:
        total = len(entries)
    return total, done, nxt

def _one(project, settings, spec):
    path = spec.get("path")
    if not path:
        return None
    text = _read_file(project, settings, spec)
    if text is None:
        return None
    kind = str(spec.get("kind") or "checklist").lower()
    if kind == "checklist":
        total, done, nxt = _checklist(text)
    elif kind == "table":
        total, done, nxt = _table(text, spec)
    elif kind == "json":
        result = _json(text, spec)
        if result is None:
            return None
        total, done, nxt = result
    else:
        return None
    return {"name": spec.get("name") or str(path), "total": total, "done": done, "next": nxt, "url": safe.no_login(spec.get("url"))}

def detect(project, settings):
    for spec in _specs(settings):
        if spec.get("path") and _read_file(project, settings, spec) is not None:
            return True
    return False

def collect(project, settings, before):
    out = []
    for spec in _specs(settings):
        item = _one(project, settings, spec)
        if item is not None:
            out.append(item)
    return {"lists": out}
