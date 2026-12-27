"""Documents adapter: markdown files read from git at readRefs."""
import fnmatch, os, re
from .. import mdtext, safe
NAME, EVERY = "docs", 600
MAX_BYTES, MAX_DOCS = 400 * 1024, 600
SHELL_LANGS = {"", "sh", "bash", "zsh", "shell", "console", "shellsession", "ash", "dash", "ksh", "fish"}
_PLACEHOLDER = re.compile(r"<[A-Za-z0-9_][^<>\n]*>")
_DANGER_SCRIPT = re.compile(r"(?:deploy|restore|reset)", re.I)

def _board_value(settings, key, default=None):
    if isinstance(settings, dict):
        if key in settings: return settings[key]
        board = settings.get("board")
        if isinstance(board, dict) and key in board: return board[key]
    return default

def _norm(text):
    return " ".join(re.split(r"[^a-z0-9]+", str(text or "").lower()))

def _has_words(hay, words):
    padded = " " + hay + " "
    if any((" " + w + " ") in padded for w in words): return True
    for w in words:
        if "-" in w and (" " + w.replace("-", " ") + " ") in padded: return True
    return False

def purpose(path, title, settings):
    purposes = _board_value(settings, "purposes", {}) or {}
    if isinstance(purposes, dict):
        base = os.path.basename(path)
        for pattern, value in purposes.items():
            if fnmatch.fnmatch(path, str(pattern)) or fnmatch.fnmatch(base, str(pattern)):
                return str(value)
    parts = str(path).split("/")
    dirs = [p.lower() for p in parts[:-1]]
    stem = parts[-1].rsplit(".", 1)[0].lower()
    hay = _norm(path + " " + str(title or ""))
    if any(d in {"ops", "runbooks", "operations", "deploy"} for d in dirs) or _has_words(hay, ("runbook", "checklist", "how to run", "restore", "backup")):
        return "runbook"
    if any(d in {"adr", "adrs", "decision", "decisions"} for d in dirs) or stem.startswith(("adr", "decision")) or _has_words(hay, ("adr", "adrs", "decision", "decisions")):
        return "decision"
    design_modules = any(dirs[i] == "design" and dirs[i + 1] == "modules" for i in range(len(dirs) - 1))
    if design_modules or any(d in {"plan", "plans", "specs", "roadmap"} for d in dirs) or _has_words(hay, ("plan", "plans", "spec", "specs", "roadmap")):
        return "plan"
    if any(d in {"architecture", "design"} for d in dirs) or _has_words(hay, ("architecture", "design")):
        return "architecture"
    if any(d in {"research", "prior-art", "reports", "report"} for d in dirs) or _has_words(hay, ("research", "prior-art", "reports", "report")):
        return "research"
    return "guide"

def _unique_id(base, used):
    base = base or "doc"
    cand, number = base, 2
    while cand in used:
        suffix = "-%d" % number
        cand = base[:48 - len(suffix)].rstrip("-") + suffix
        number += 1
    used.add(cand)
    return cand

def _dangerous_command(command):
    cmd = re.sub(r"^(?:\$|>|%)\s+", "", command.strip())
    cmd = re.sub(r"^(?:sudo|command|time)\s+", "", cmd, flags=re.I)
    cmd = re.sub(r"^env(?:\s+[A-Za-z_][A-Za-z0-9_]*=\S+)*\s+", "", cmd)
    low = " ".join(cmd.split()).lower()
    if not low: return False
    tokens = low.split()
    head = tokens[0]
    if head == "rm" and any((t.startswith("-") and not t.startswith("--") and "r" in t) or t == "--recursive" for t in tokens[1:]):
        return True
    if low.startswith("drop table"): return True
    if head == "docker" and (any(t in ("prune", "rm") for t in tokens[1:]) or ("down" in tokens[1:] and any(t in ("-v", "--volumes") for t in tokens[1:]))):
        return True
    if head == "git" and len(tokens) > 1 and tokens[1] == "push" and any(t in ("--force", "-f") for t in tokens[2:]):
        return True
    if head == "git" and len(tokens) > 1 and tokens[1] == "reset" and "--hard" in tokens[2:]:
        return True
    if head == "kubectl" and len(tokens) > 1 and tokens[1] == "delete":
        return True
    candidate = tokens[1] if head in ("bash", "sh", "zsh", "source", ".", "python", "python3", "node", "ruby", "perl") and len(tokens) > 1 else tokens[0]
    base = candidate.rsplit("/", 1)[-1]
    if "/" in candidate or "." in base:
        if _DANGER_SCRIPT.search(base):
            return True
    return False

def risky(text):
    for lang, body in mdtext.fenced_blocks(text):
        if lang not in SHELL_LANGS: continue
        if _PLACEHOLDER.search(body): return True
        for raw in body.split("\n"):
            line = raw.strip()
            if not line or line.startswith("#"): continue
            for piece in re.split(r"&&|\|\||;", line):
                if piece.strip() and _dangerous_command(piece):
                    return True
    return False

def detect(project, settings):
    tree = mdtext.Tree(project, settings)
    for path in tree():
        if path.lower().endswith(".md") and not mdtext.docs_skip(path):
            return True
    return False

def collect(project, settings, before):
    tree = mdtext.Tree(project, settings)
    entries, hidden = [], []
    def is_doc(path): return path.lower().endswith(".md") and not mdtext.docs_skip(path)
    denied = tree.denied_paths(is_doc)
    secret_denied = [path for path in denied if safe.denied(path, None)]
    for path in secret_denied:
        hidden.append({"path": path, "why": "denied path"})
    denied_count = len(denied) - len(secret_denied)
    for path in tree.symlink_paths(is_doc):
        hidden.append({"path": path, "why": "symlink"})
    for path in sorted(tree()):
        item = tree()[path]
        if not is_doc(path):
            continue
        if item["type"] != "blob" or not item["mode"].startswith("100"):
            hidden.append({"path": path, "why": "not a file"})
        elif item.get("size") is not None and item["size"] > MAX_BYTES:
            hidden.append({"path": path, "why": "too large"})
        else:
            entries.append(item)
    if len(entries) > MAX_DOCS:
        for item in entries[MAX_DOCS:]:
            hidden.append({"path": item["path"], "why": "over the limit"})
        entries = entries[:MAX_DOCS]
    blobs = tree.blobs(entries)
    times_cache, used, docs = {}, set(), []
    for item in entries:
        path = item["path"]
        data = blobs.get(item["blob"])
        if data is None:
            hidden.append({"path": path, "why": "unreadable"})
            continue
        text = mdtext.text_of(data)
        if text is None:
            hidden.append({"path": path, "why": "not UTF-8"})
            continue
        fallback = os.path.basename(path)[:-3].replace("-", " ").replace("_", " ")
        title = mdtext.title(text, fallback=fallback)
        ref = item["ref"]
        if ref not in times_cache:
            times_cache[ref] = tree.commits(ref)
        updated = times_cache[ref].get(path)
        docs.append({"id": _unique_id(safe.ident(path), used), "title": title,
                     "purpose": purpose(path, title, settings), "line": mdtext.first_useful_sentence(text),
                     "path": path, "ref": ref, "blob": item["blob"], "updated": updated, "risky": risky(text)})
    return {"docs": docs, "hidden": hidden, "deniedCount": denied_count}
