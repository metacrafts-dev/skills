"""Reports adapter: *_report.md and runs/ or reports/ files with Status lines."""
import os, re
from .. import mdtext, safe
NAME, EVERY = "reports", 600
_STATUS = re.compile(r"(?i)^\s*(?:[-*+]\s+)?(?:\*\*|__)?status(?:\*\*|__)?\s*:\s*(.+)$")
_SEVERITY = re.compile(r"(?i)\bseverity\s*:")
_RESOLVED = re.compile(r"(?i)\bresolved\b")

def _board_value(settings, key, default=None):
    if isinstance(settings, dict):
        if key in settings: return settings[key]
        board = settings.get("board")
        if isinstance(board, dict) and key in board: return board[key]
    return default

def _is_candidate(path):
    base = os.path.basename(path).lower()
    if base.endswith("_report.md"): return True
    parts = path.split("/")[:-1]
    return any(part in ("runs", "reports") for part in parts)

def _candidates(tree, deny):
    out = []
    for path in sorted(tree()):
        entry = tree()[path]
        if not _is_candidate(path) or mdtext.skip_path(path) or safe.denied(path, deny): continue
        if entry["mode"] == "120000" or entry["type"] != "blob" or not entry["mode"].startswith("100"): continue
        out.append(entry)
    return out

def _status_and_open(text):
    status, opened = None, 0
    for line in text.split("\n"):
        plain = re.sub(r"[*_\x60]", "", line)
        if status is None:
            m = _STATUS.match(line)
            if m:
                status = mdtext.collapse(mdtext.strip_marks(m.group(1)))
        if _SEVERITY.search(plain) and not _RESOLVED.search(line):
            opened += 1
    return status, opened

def detect(project, settings):
    deny = _board_value(settings, "denyPaths", []) or []
    return bool(_candidates(mdtext.Tree(project, settings), deny))

def collect(project, settings, before):
    deny = _board_value(settings, "denyPaths", []) or []
    tree = mdtext.Tree(project, settings)
    entries = _candidates(tree, deny)
    blobs = tree.blobs(entries)
    reports = []
    for entry in entries:
        path = entry["path"]
        text = mdtext.text_of(blobs.get(entry["blob"]))
        if text is None: continue
        status, opened = _status_and_open(text)
        if status is None: continue
        fallback = os.path.basename(path)
        if fallback.lower().endswith(".md"): fallback = fallback[:-3]
        title = mdtext.title(text, fallback=fallback) or fallback
        if title.lower().startswith("status:"): title = fallback
        reports.append({"path": path, "title": title, "status": status, "open": opened})
    return {"reports": reports}
