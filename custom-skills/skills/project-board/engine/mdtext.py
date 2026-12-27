"""Shared git-tree helpers for the adapters; text helpers live in mdstrip and are re-exported."""
import fnmatch, os, re, subprocess
from . import project as _project, safe
from .mdstrip import (collapse, cut, fenced_blocks, split_front_matter, split_sentences,  # re-exported
                      strip_marks, tables, title, checkboxes, _fence, _heading, _is_nav)
SKIP_DIRS = ("node_modules", "vendor", "dist")
_BOILER = re.compile(r"(?i)^(?:draft\b|not approved\b|copy (?:the|these)\b|for the owner\b|to be (?:approved|reviewed)\b|wip\b|status\s*:)")
_STATUS_QUOTE = re.compile(r"(?i)^(?:draft\b|not approved\b|status\b|wip\b|todo\b|tbd\b|for the owner\b|copy the\b|under review\b)")
def settings_deny(settings):
    if isinstance(settings, dict):
        raw = settings.get("denyPaths")
        if raw is None and isinstance(settings.get("board"), dict): raw = settings["board"].get("denyPaths")
        if isinstance(raw, str): return [raw]
        if isinstance(raw, (list, tuple)): return [str(x) for x in raw]
    return []
def settings_refs(settings):
    board = settings.get("board") if isinstance(settings, dict) and isinstance(settings.get("board"), dict) else {}
    raw = settings if isinstance(settings, (list, tuple)) else (settings.get("readRefs") if isinstance(settings, dict) else settings)
    if isinstance(settings, dict) and raw is None: raw = board.get("readRefs")
    if isinstance(settings, dict) and not raw: raw = [settings.get("mainRef") or board.get("mainRef") or "main"]
    if isinstance(raw, str) or not isinstance(raw, (list, tuple)): raw = [raw] if raw else ["main"]
    out = []
    for e in raw:
        if isinstance(e, str) and e.strip(): out.append({"ref": e.strip(), "paths": None})
        elif isinstance(e, dict) and str(e.get("ref") or "").strip():
            p = e.get("paths"); p = [p] if isinstance(p, str) else p
            out.append({"ref": str(e["ref"]).strip(), "paths": [str(x) for x in p] if isinstance(p, (list, tuple)) else None})
    return out or [{"ref": "main", "paths": None}]
def resolve_ref(project, ref):
    names = (["refs/project-board/heads/" + ref[7:]] if ref.startswith("origin/") else []) + [ref]
    for name in names:
        out = _project.git(project, "rev-parse", "--verify", "--quiet", name + "^{commit}", check=False)
        sha = out.strip().splitlines()[0].strip() if out and out.strip() else ""
        if re.match(r"^[0-9a-fA-F]{7,40}$", sha): return sha
    return None
def _git_raw(project, args, input=None, timeout=40):
    cwd = getattr(project, "repo", "") or ""
    if not cwd or not os.path.isdir(cwd): cwd = getattr(project, "common", "")
    if not cwd or not os.path.isdir(cwd): raise RuntimeError("repository folder not found")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = env["GIT_TERMINAL_PROMPT"] = "0"
    cmd = ["git", "-C", cwd] + list(_project.GIT_SAFE) + [str(a) for a in args]
    try: return subprocess.run(cmd, input=input, stdin=None if input is not None else subprocess.DEVNULL, capture_output=True, timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc: raise RuntimeError("git failed: %s" % exc)
def ls_tree(project, sha):
    entries = []
    for item in _project.git(project, "ls-tree", "-r", "-l", "-z", sha, timeout=40).split("\0"):
        if not item or "\t" not in item: continue
        head, path = item.split("\t", 1); bits = head.split()
        if len(bits) >= 4: entries.append({"path": path, "mode": bits[0], "type": bits[1], "blob": bits[2], "size": int(bits[3]) if bits[3].isdigit() else None})
    return entries
def read_blobs(project, shas, timeout=40):
    need = []
    for sha in shas:
        if sha and sha not in need: need.append(sha)
    if not need: return {}
    res = _git_raw(project, ["cat-file", "--batch"], input="".join(s + "\n" for s in need).encode("ascii"), timeout=timeout)
    if res.returncode != 0: raise RuntimeError("git cat-file failed: %s" % res.stderr.decode("utf-8", "replace").strip())
    data, pos, out = res.stdout, 0, {}
    for sha in need:
        end = data.find(b"\n", pos)
        if end < 0: break
        header = data[pos:end].decode("utf-8", "replace").split(); pos = end + 1
        if len(header) < 3 or not header[2].isdigit(): out[sha] = None; continue
        size = int(header[2]); out[sha] = data[pos:pos + size]
        pos += size + (1 if data[pos + size:pos + size + 1] == b"\n" else 0)
    return out
class Tree:
    def __init__(self, project, settings):
        self.project, self.refs, self._sha, self._trees, self._winners = project, settings_refs(settings), {}, {}, None
        self.deny, self._raw_winners = settings_deny(settings), {}
    def sha(self, ref):
        if ref not in self._sha: self._sha[ref] = resolve_ref(self.project, ref)
        return self._sha[ref]
    def _raw(self, ref):
        sha = self.sha(ref)
        if not sha: return []
        key = ("raw", sha)
        if key not in self._trees: self._trees[key] = ls_tree(self.project, sha)
        return self._trees[key]
    def entries_for(self, ref):
        return [e for e in self._raw(ref) if not safe.denied(e["path"], self.deny) and e["mode"] != "120000"]
    def __call__(self):
        if self._winners is None:
            raw = {}
            for spec in self.refs:
                for entry in self._raw(spec["ref"]):
                    path = entry["path"]
                    if path in raw or (spec["paths"] and not any(fnmatch.fnmatch(path, p) for p in spec["paths"])): continue
                    item = dict(entry); item["ref"] = spec["ref"]; raw[path] = item
            self._raw_winners = raw
            self._winners = {p: e for p, e in raw.items() if not safe.denied(p, self.deny) and e["mode"] != "120000"}
        return self._winners
    def denied_paths(self, predicate=None):
        self()
        return [p for p in self._raw_winners if safe.denied(p, self.deny) and (predicate is None or predicate(p))]
    def symlink_paths(self, predicate=None):
        self()
        return [p for p, e in self._raw_winners.items() if e.get("mode") == "120000" and not safe.denied(p, self.deny) and (predicate is None or predicate(p))]
    def commits(self, ref, limit=5000):
        key = "commits:%s:%d" % (ref, limit)
        if key not in self._trees:
            times, current, sha = {}, None, self.sha(ref)
            if sha:
                out = _project.git(self.project, "log", "-n", str(limit), "--name-only", "--no-renames", "--format=%x1f%cI", sha, timeout=60)
                for line in out.splitlines():
                    if line.startswith("\x1f"): current = line[1:].strip()
                    elif line and current and line not in times: times[line] = current
            self._trees[key] = times
        return self._trees[key]
    def blobs(self, entries):
        allowed = [e for e in entries if isinstance(e, dict) and e.get("mode") != "120000"
                   and not safe.denied(str(e.get("path") or ""), self.deny)]
        return read_blobs(self.project, [e.get("blob") for e in allowed])
def skip_path(path):
    parts = str(path).split("/")
    return any(p in SKIP_DIRS for p in parts[:-1]) or any(parts[i] == ".trail" and parts[i + 1] == "cache" for i in range(len(parts) - 1))
def docs_skip(path):
    parts = str(path).split("/")
    if any(part.startswith(".") or part in SKIP_DIRS for part in parts[:-1]): return True
    return skip_path(path)
def text_of(data):
    try: return data.decode("utf-8") if data is not None else None
    except UnicodeDecodeError: return None
def _list_item(line):
    i, n = 0, len(line)
    while i < n and line[i].isspace(): i += 1
    if i >= n: return None
    if line[i] in "-*+": j = i + 1
    elif line[i].isdigit():
        j = i
        while j < n and line[j].isdigit(): j += 1
        if j >= n or line[j] not in ".)": return None
        j += 1
    else: return None
    if j >= n or not line[j].isspace(): return None
    while j < n and line[j].isspace(): j += 1
    return line[j:]
def _strip_quote(line):
    i, n = 0, len(line)
    while i < n and line[i].isspace(): i += 1
    while i < n and line[i] == ">":
        i += 1
        while i < n and line[i].isspace(): i += 1
    return line[i:]
def first_useful_sentence(text):
    if not isinstance(text, str): return None
    _, body = split_front_matter(text)
    paragraphs, para, in_fence, skip_comment = [], [], None, False
    def flush():
        if para: paragraphs.append(" ".join(para)); del para[:]
    for raw in body.split("\n"):
        line = raw.rstrip("\r")
        if skip_comment: skip_comment = "-->" not in line; continue
        if in_fence is not None:
            close = _fence(line, True)
            if close and close[0] == in_fence[0] and close[1] >= in_fence[1]: in_fence = None
            continue
        m = _fence(line)
        if m: flush(); in_fence = (m[0], m[1]); continue
        s = line.strip()
        if not s: flush(); continue
        if s.startswith("<!--"): flush(); skip_comment = "-->" not in s; continue
        if _heading(line) is not None: flush(); continue
        if s.startswith("|") or (re.fullmatch(r"\s*[-:| ]{3,}\s*", line) and "-" in s and "|" in s) or re.fullmatch(r"(?:[-*_]\s*){3,}", s):
            flush(); continue
        item = _list_item(line)
        if item is not None: flush(); para.append(item); flush(); continue
        if s.startswith(">"):
            flush(); qtext = _strip_quote(line)
            if not _STATUS_QUOTE.match(collapse(strip_marks(qtext))): para.append(qtext); flush()
            continue
        if _is_nav(line): flush(); continue
        para.append(line)
    flush()
    for paragraph in paragraphs:
        plain = collapse(strip_marks(paragraph))
        if len(plain) < 25: continue
        for sentence in split_sentences(plain):
            sent = sentence.strip()
            if len(sent) >= 25 and not _BOILER.match(sent): return cut(sent, 140)
    return None
