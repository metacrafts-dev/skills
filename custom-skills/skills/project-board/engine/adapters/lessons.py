"""Lessons adapter: front matter under .trail/learnings."""
import os
from .. import mdtext, safe
NAME, EVERY = "lessons", 600
_PREFIX = ".trail/learnings/"

def _board_value(settings, key, default=None):
    if isinstance(settings, dict):
        if key in settings: return settings[key]
        board = settings.get("board")
        if isinstance(board, dict) and key in board: return board[key]
    return default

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

def _candidates(tree, deny):
    out = []
    for path in sorted(tree()):
        entry = tree()[path]
        if not path.startswith(_PREFIX) or not path.lower().endswith(".md"): continue
        if mdtext.skip_path(path) or safe.denied(path, deny): continue
        if entry["mode"] == "120000" or entry["type"] != "blob" or not entry["mode"].startswith("100"): continue
        out.append(entry)
    return out

def detect(project, settings):
    deny = _board_value(settings, "denyPaths", []) or []
    return bool(_candidates(mdtext.Tree(project, settings), deny))

def collect(project, settings, before):
    deny = _board_value(settings, "denyPaths", []) or []
    tree = mdtext.Tree(project, settings)
    entries = _candidates(tree, deny)
    blobs = tree.blobs(entries)
    used, rows, times = set(), [], {}
    for entry in entries:
        text = mdtext.text_of(blobs.get(entry["blob"]))
        if text is None: continue
        if entry["ref"] not in times: times[entry["ref"]] = tree.commits(entry["ref"])
        fields, _ = mdtext.split_front_matter(text)
        if not fields: continue
        fallback = os.path.basename(entry["path"])[:-3].replace("-", " ").replace("_", " ")
        title = mdtext.collapse(mdtext.strip_marks(fields.get("title") or "")) or mdtext.title(text, fallback=fallback) or fallback
        at = None
        for key in ("at", "date", "created", "updated", "when", "time", "timestamp"):
            if fields.get(key):
                at = fields[key].strip()
                break
        rows.append({"id": _unique(safe.ident(entry["path"]) or "lesson", used),
                     "title": title, "at": at, "url": None, "line": mdtext.first_useful_sentence(text),
                     "path": entry["path"], "ref": entry.get("ref"), "blob": entry.get("blob"),
                     "updated": times[entry["ref"]].get(entry["path"])})
    rows.sort(key=lambda row: row.get("at") or "", reverse=True)
    return {"lessons": rows[:30]}
