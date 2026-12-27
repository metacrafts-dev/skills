"""Markdown text helpers: strip marks, read structure; no git, no folders."""
import html, re
_LETTER = re.compile(r"[A-Za-z0-9\u0600-\u06FF]")
_NAV = re.compile(r"(?i)^(?:\u2190|\u2192|\u00ab|\u00bb|<|>)?\s*(?:previous|next|back|up|home|index)\b")
_CHECK = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\[([ xX])\]\s+(.*)$")
def collapse(text): return " ".join(str(text if text is not None else "").split())
def split_front_matter(text):
    text = str(text if text is not None else "").lstrip("\ufeff")
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---": return {}, text
    fields = {}
    for i in range(1, len(lines)):
        s = lines[i].strip()
        if s in ("---", "..."): return fields, "\n".join(lines[i + 1:])
        if ":" not in s: continue
        key, raw = s.split(":", 1); name = key.rstrip()
        if not name or not re.fullmatch(r"[A-Za-z0-9_-]+", name) or key[len(name):].strip(): continue
        v = raw.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'): v = v[1:-1]
        fields[name.lower()] = v
    return {}, text
def _comment_free(s):
    out, i, n = [], 0, len(s)
    while i < n:
        j = s.find("<!--", i)
        if j < 0: out.append(s[i:]); break
        out.append(s[i:j]); k = s.find("-->", j + 4)
        if k < 0: out.append(s[j:]); break
        out.append(" "); i = k + 3
    return "".join(out)
def _links(s, image=False, ref=False):
    out, i, n = [], 0, len(s)
    marker = "![" if image else "["
    while i < n:
        j = s.find(marker, i)
        if j < 0: out.append(s[i:]); break
        out.append(s[i:j]); k = s.find("]", j + (2 if image else 1))
        if k < 0: out.append(s[j:]); break
        need = "[" if ref else "("
        if (image or k > j + 1) and k + 1 < n and s[k + 1] == need:
            e = s.find("]" if ref else ")", k + 2)
            if e >= 0: out.append(s[j + (2 if image else 1):k]); i = e + 1; continue
        out.append(s[j:k + 1]); i = k + 1
    return "".join(out)
def _angles(s):
    out, i, n = [], 0, len(s)
    while i < n:
        j = s.find("<", i)
        if j < 0: out.append(s[i:]); break
        out.append(s[i:j]); k = j + 1
        if not s.startswith(("http:", "https:", "mailto:"), k):
            out.append("<"); i = j + 1; continue
        while k < n and s[k] != ">" and not s[k].isspace(): k += 1
        if k < n and s[k] == ">":
            inner = s[j + 1:k]
            out.append(inner if len(inner) > inner.find(":") + 1 else "<")
            i = k + 1 if len(inner) > inner.find(":") + 1 else j + 1
        elif k >= n:
            out.append(s[j:]); break
        else:
            out.append(s[j:k]); i = k
    return "".join(out)
def _tags(s):
    out, i, n = [], 0, len(s)
    while i < n:
        j = s.find("<", i)
        if j < 0: out.append(s[i:]); break
        out.append(s[i:j]); k = j + 1
        if k < n and s[k] == "/": k += 1
        if k >= n or not s[k].isalpha():
            out.append("<"); i = j + 1; continue
        e = s.find(">", k + 1)
        if e < 0: out.append(s[j:]); break
        i = e + 1
    return "".join(out)
def strip_marks(text):
    s = _comment_free(str(text if text is not None else ""))
    s = re.sub(r"\\([\\\x60*_{}\[\]()#+\-.!|>~])", r"\1", s)
    s = _links(s, image=True); s = _links(s); s = _links(s, ref=True)
    s = _angles(s); s = _tags(s).replace("\x60", "")
    for pat in (r"\*\*\*(.+?)\*\*\*", r"\*\*(.+?)\*\*", r"__(.+?)__", r"~~(.+?)~~"):
        s = re.sub(pat, r"\1", s, flags=re.S)
    # the two single-mark patterns take quadratic time on texts like "_a _a _a ": they only run on a bounded head
    head, tail = s[:2000], s[2000:]
    head = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"\1", head, flags=re.S)
    head = re.sub(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)", r"\1", head, flags=re.S)
    s = head + tail
    out = []
    for line in s.split("\n"):
        t = line.lstrip()
        if t.startswith(">"):
            i, n = 0, len(line)
            while i < n and line[i].isspace(): i += 1
            while i < n and line[i] == ">":
                i += 1
                while i < n and line[i].isspace(): i += 1
            line = line[i:]; t = line.lstrip()
        if t.startswith("#"):
            i, n = 0, len(line)
            while i < n and line[i].isspace(): i += 1
            j = i
            while j < n and line[j] == "#" and j - i < 6: j += 1
            if j > i and j < n and line[j].isspace():
                j += 1
                while j < n and line[j].isspace(): j += 1
                line = line[j:]; t = line.lstrip()
        if t and (t[0] in "-*+" or t[0].isdigit()):
            i, n = 0, len(line)
            while i < n and line[i].isspace(): i += 1
            if i < n and line[i] in "-*+":
                j = i + 1
                if j < n and line[j].isspace():
                    j += 1
                    while j < n and line[j].isspace(): j += 1
                    line = line[j:]
            elif i < n and line[i].isdigit():
                j = i
                while j < n and line[j].isdigit(): j += 1
                if j + 1 < n and line[j] in ".)" and line[j + 1].isspace():
                    j += 2
                    while j < n and line[j].isspace(): j += 1
                    line = line[j:]
        out.append(line)
    s = "\n".join(out)
    if "&" in s: s = html.unescape(s)
    return s.strip()
def _fence(line, closing=False):
    i = 0
    while i < len(line) and i < 3 and line[i].isspace(): i += 1
    if i >= len(line) or line[i] not in "\x60~": return None
    char, j = line[i], i
    while j < len(line) and line[j] == char: j += 1
    if j - i < 3: return None
    rest = line[j:]
    if closing: return (char, j - i) if not rest.strip() else None
    return char, j - i, rest
def _heading(line):
    i = 0
    while i < len(line) and i < 3 and line[i].isspace(): i += 1
    start = i
    while i < len(line) and line[i] == "#" and i - start < 6: i += 1
    if i == start or i >= len(line) or not line[i].isspace(): return None
    i += 1
    while i < len(line) and line[i].isspace(): i += 1
    return line[i:].rstrip().rstrip("#").rstrip()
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
        m = _fence(line)
        if m:
            if in_fence is None: in_fence = (m[0], m[1])
            elif in_fence[0] == m[0] and m[1] >= in_fence[1]: in_fence = None
            continue
        if in_fence is None:
            value = _heading(line)
            if value is not None and collapse(strip_marks(value)): return collapse(strip_marks(value))
    for line in body.split("\n"):
        s = line.strip()
        if not s or s.startswith("|"): continue
        plain = collapse(strip_marks(line))
        if plain: return plain
    return fallback
def fenced_blocks(text):
    lines, blocks, i = str(text if text is not None else "").split("\n"), [], 0
    while i < len(lines):
        m = _fence(lines[i])
        if not m: i += 1; continue
        char, length, info = m; j, content = i + 1, []
        while j < len(lines):
            close = _fence(lines[j], True)
            if close and close[0] == char and close[1] >= length: break
            content.append(lines[j]); j += 1
        info = info.strip()
        blocks.append((info.split()[0].lower() if info else "", "\n".join(content))); i = j + 1
    return blocks
def _nav_links(s):
    out, count, i, n = [], 0, 0, len(s)
    while i < n:
        j = s.find("[", i)
        if j < 0: out.append(s[i:]); break
        bang = j > i and s[j - 1] == "!"
        out.append(s[i:j - 1] if bang else s[i:j])
        k = s.find("]", j + 1)
        if k < 0:
            if bang: out.append("!")
            out.append(s[j:]); break
        if k + 1 < n and s[k + 1] == "(":
            e = s.find(")", k + 2)
            if e >= 0:
                count += 1; i = e + 1; continue
        if bang: out.append("!")
        out.append(s[j:k + 1]); i = k + 1
    return count, "".join(out)
def _is_nav(s):
    t = s.strip()
    if t.startswith("[!["): return True
    if t.strip("#*_: \t").lower() in ("table of contents", "contents", "toc"): return True
    plain = None
    if "[" in t:
        count, rest = _nav_links(s)
        if count:
            if not _LETTER.search(rest): return True
            plain = collapse(strip_marks(s)).strip(" #*_:")
            if count >= 2 and not re.search(r"[.!?\u061f]", plain): return True
            return bool(_NAV.match(plain) and len(plain) < 60)
    if "previous" not in t.lower() and "next" not in t.lower() and "back" not in t.lower() and \
            "up" not in t.lower() and "home" not in t.lower() and "index" not in t.lower():
        return False
    if plain is None: plain = collapse(strip_marks(s)).strip(" #*_:")
    return bool(_NAV.match(plain) and len(plain) < 60)
def split_sentences(text): return re.split(r"(?<=[.!?\u061f\u3002])\s+(?=[A-Z0-9\"'\u201c\u00ab(\u0600-\u06FF])", text)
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
def _sep_cell(cell):
    c = cell.strip()
    if c.startswith(":"): c = c[1:]
    if c.endswith(":"): c = c[:-1]
    return bool(c) and not c.strip("-")
def _sep_row(cells): return bool(cells) and all(_sep_cell(cell) for cell in cells)
def tables(text):
    lines, found, i, in_fence = str(text if text is not None else "").split("\n"), [], 0, None
    while i < len(lines):
        m = _fence(lines[i])
        if m:
            if in_fence is None: in_fence = (m[0], m[1])
            elif in_fence[0] == m[0] and m[1] >= in_fence[1]: in_fence = None
            i += 1; continue
        if in_fence is not None or "|" not in lines[i]: i += 1; continue
        block, j = [], i
        while j < len(lines) and "|" in lines[j] and lines[j].strip(): block.append(lines[j]); j += 1
        if len(block) >= 2 and _sep_row(_split_row(block[1])):
            rows = []
            for row in block[2:]:
                cells = _split_row(row)
                if not _sep_row(cells): rows.append(cells)
            found.append({"header": _split_row(block[0]), "rows": rows}); i = j; continue
        i += 1
    return found
def checkboxes(text):
    out, in_fence = [], None
    for line in str(text if text is not None else "").split("\n"):
        m = _fence(line)
        if m:
            if in_fence is None: in_fence = (m[0], m[1])
            elif in_fence[0] == m[0] and m[1] >= in_fence[1]: in_fence = None
            continue
        if in_fence is not None or "[" not in line: continue
        item = _CHECK.match(line)
        if item: out.append((item.group(1).lower() == "x", collapse(strip_marks(item.group(2)))))
    return out
