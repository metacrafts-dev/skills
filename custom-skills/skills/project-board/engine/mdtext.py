"""Shared markdown and git-tree helpers for the adapters."""
import fnmatch, html, os, re, subprocess
from . import project as _project, safe
SKIP_DIRS = ("node_modules", "vendor", "dist")
_BOILER = re.compile(r"(?i)^(?:draft\b|not approved\b|copy (?:the|these)\b|for the owner\b|to be (?:approved|reviewed)\b|wip\b|status\s*:)")
_STATUS_QUOTE = re.compile(r"(?i)^(?:draft\b|not approved\b|status\b|wip\b|todo\b|tbd\b|for the owner\b|copy the\b|under review\b)")
_FENCE = re.compile(r"^\s{0,3}(\x60{3,}|~{3,})(.*)$")
_CLOSE = re.compile(r"^\s{0,3}(\x60{3,}|~{3,})\s*$")
def settings_deny(settings):
    if isinstance(settings, dict):
        raw = settings.get("denyPaths")
        if raw is None and isinstance(settings.get("board"), dict):
            raw = settings["board"].get("denyPaths")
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
def collapse(text): return " ".join(str(text if text is not None else "").split())
def split_front_matter(text):
    text = str(text if text is not None else "").lstrip("\ufeff")
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---": return {}, text
    fields = {}
    for i in range(1, len(lines)):
        if lines[i].strip() in ("---", "..."): return fields, "\n".join(lines[i + 1:])
        m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", lines[i].strip())
        if m:
            v = m.group(2).strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'): v = v[1:-1]
            fields[m.group(1).lower()] = v
    return {}, text
def strip_marks(text):
    s = re.sub(r"<!--.*?-->", " ", str(text if text is not None else ""), flags=re.S)
    s = re.sub(r"\\([\\\x60*_{}\[\]()#+\-.!|>~])", r"\1", s)
    s = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"\[([^\]]+)\]\[[^\]]*\]", r"\1", s)
    s = re.sub(r"<((?:https?|mailto):[^>\s]+)>", r"\1", s)
    s = re.sub(r"</?[A-Za-z][^>]*>", "", s).replace("\x60", "")
    for pat in (r"\*\*\*(.+?)\*\*\*", r"\*\*(.+?)\*\*", r"__(.+?)__", r"~~(.+?)~~"): s = re.sub(pat, r"\1", s, flags=re.S)
    s = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"\1", s, flags=re.S)
    s = re.sub(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)", r"\1", s, flags=re.S)
    out = []
    for line in s.split("\n"):
        line = re.sub(r"^\s*(?:>\s*)+", "", line)
        line = re.sub(r"^\s*#{1,6}\s+", "", line)
        out.append(re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line))
    return html.unescape("\n".join(out)).strip()
def cut(text, limit=140):
    flat = collapse(strip_marks(text))
    if len(flat) <= limit: return flat
    head = flat[:limit]
    if " " in head: head = head.rsplit(" ", 1)[0]
    head = head.rstrip(" ,;:") or flat[:limit]
    return head + "\u2026" if len(head) < limit else head
def title(text, fallback=None):
    if text is None: return fallback
    fields, body = split_front_matter(text)
    for value in (fields.get("title"), fields.get("name")):
        if value and collapse(strip_marks(value)): return collapse(strip_marks(value))
    in_fence = None
    for line in body.split("\n"):
        m = _FENCE.match(line)
        if m:
            if in_fence is None: in_fence = (m.group(1)[0], len(m.group(1)))
            elif in_fence[0] == m.group(1)[0] and len(m.group(1)) >= in_fence[1]: in_fence = None
            continue
        m = None if in_fence is not None else re.match(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$", line)
        if m and collapse(strip_marks(m.group(1))): return collapse(strip_marks(m.group(1)))
    for line in body.split("\n"):
        plain = collapse(strip_marks(line))
        if plain and not line.strip().startswith("|"): return plain
    return fallback
def fenced_blocks(text):
    lines, blocks, i = str(text if text is not None else "").split("\n"), [], 0
    while i < len(lines):
        m = _FENCE.match(lines[i])
        if not m: i += 1; continue
        char, length, j, content = m.group(1)[0], len(m.group(1)), i + 1, []
        while j < len(lines):
            close = _CLOSE.match(lines[j])
            if close and close.group(1)[0] == char and len(close.group(1)) >= length: break
            content.append(lines[j]); j += 1
        info = m.group(2).strip()
        blocks.append((info.split()[0].lower() if info else "", "\n".join(content))); i = j + 1
    return blocks
def _is_nav(s):
    if re.match(r"^\s*\[!\[", s): return True
    plain = collapse(strip_marks(s)).strip(" #*_:")
    if re.fullmatch(r"(?i)table of contents|contents|toc", plain): return True
    links = re.findall(r"!?\[[^\]]*\]\([^)]*\)", s)
    if links:
        rest = re.sub(r"!?\[[^\]]*\]\([^)]*\)", "", s)
        if not re.search(r"[A-Za-z0-9\u0600-\u06FF]", rest): return True
        if len(links) >= 2 and not re.search(r"[.!?\u061f]", plain): return True
    return bool(re.match(r"(?i)^(?:\u2190|\u2192|\u00ab|\u00bb|<|>)?\s*(?:previous|next|back|up|home|index)\b", plain) and len(plain) < 60)
def split_sentences(text): return re.split(r"(?<=[.!?\u061f\u3002])\s+(?=[A-Z0-9\"'\u201c\u00ab(\u0600-\u06FF])", text)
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
            close = _CLOSE.match(line)
            if close and close.group(1)[0] == in_fence[0] and len(close.group(1)) >= in_fence[1]: in_fence = None
            continue
        m = _FENCE.match(line)
        if m: flush(); in_fence = (m.group(1)[0], len(m.group(1))); continue
        s = line.strip()
        if not s: flush(); continue
        if s.startswith("<!--"): flush(); skip_comment = "-->" not in s; continue
        if re.match(r"^\s{0,3}#{1,6}\s+", line): flush(); continue
        if s.startswith("|") or (re.fullmatch(r"\s*[-:| ]{3,}\s*", line) and "-" in s and "|" in s) or re.fullmatch(r"(?:[-*_]\s*){3,}", s):
            flush(); continue
        lm = re.match(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$", line)
        if lm: flush(); para.append(lm.group(1)); flush(); continue
        if s.startswith(">"):
            flush(); qtext = re.sub(r"^\s*(?:>\s*)+", "", line)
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
def _split_row(line):
    s = line.strip()
    if s.startswith("|"): s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"): s = s[:-1]
    cells, cur, i = [], [], 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s) and s[i + 1] == "|": cur.append("|"); i += 2; continue
        if s[i] == "|": cells.append("".join(cur).strip()); cur = []
        else: cur.append(s[i])
        i += 1
    cells.append("".join(cur).strip()); return cells
def _sep_row(cells): return bool(cells) and all(re.fullmatch(r":?-{1,}:?", cell.strip()) for cell in cells)
def tables(text):
    lines, found, i, in_fence = str(text if text is not None else "").split("\n"), [], 0, None
    while i < len(lines):
        m = _FENCE.match(lines[i])
        if m:
            if in_fence is None: in_fence = (m.group(1)[0], len(m.group(1)))
            elif in_fence[0] == m.group(1)[0] and len(m.group(1)) >= in_fence[1]: in_fence = None
            i += 1; continue
        if in_fence is not None or "|" not in lines[i]: i += 1; continue
        block, j = [], i
        while j < len(lines) and "|" in lines[j] and lines[j].strip(): block.append(lines[j]); j += 1
        if len(block) >= 2 and _sep_row(_split_row(block[1])):
            rows = [_split_row(row) for row in block[2:] if not _sep_row(_split_row(row))]
            found.append({"header": _split_row(block[0]), "rows": rows}); i = j; continue
        i += 1
    return found
def checkboxes(text):
    out, in_fence = [], None
    for line in str(text if text is not None else "").split("\n"):
        m = _FENCE.match(line)
        if m:
            if in_fence is None: in_fence = (m.group(1)[0], len(m.group(1)))
            elif in_fence[0] == m.group(1)[0] and len(m.group(1)) >= in_fence[1]: in_fence = None
            continue
        if in_fence is not None: continue
        item = re.match(r"^\s*(?:[-*+]|\d+[.)])\s+\[([ xX])\]\s+(.*)$", line)
        if item: out.append((item.group(1).lower() == "x", collapse(strip_marks(item.group(2)))))
    return out
