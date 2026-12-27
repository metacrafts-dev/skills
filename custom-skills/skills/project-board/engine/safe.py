"""Secret detection, denied paths and identifier slugs."""
import fnmatch
import math
import re
import unicodedata
from collections import Counter

HIDDEN = "[hidden: looks like a secret]"
RULES = 3
PIECE = 4000
OVERLAP = 300
MAX_TEXT = 64 * 1024
TOO_LONG = "too long"

_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")
_GITHUB = re.compile(r"\b(?:ghp_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{8,})\b")
_SK = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}")
_AWS = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_SLACK = re.compile(r"\bxox[bap]-[A-Za-z0-9-]{6,}\b")
_TELEGRAM = re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{20,}\b")
_JWT = re.compile(r"(?<!\w)eyJ[A-Za-z0-9_-]{2,}\.[A-Za-z0-9_-]{2,}\.[A-Za-z0-9_-]{2,}")
_CREDENTIAL = re.compile(r"(?i)(?:password|passwd|token|secret|api_key)\s*[:=]\s*(\S{16,})")
_QUOTED_KEY = re.compile(
    r"""(?ix)(["'])(?:password|passwd|token|secret|api[_-]?key|apikey|access[_-]?key|auth[_-]?token)\1
        \s*[:=]\s*(["'])([^"'\n]{8,})\2""")
_URL_LOGIN = re.compile(r"(?<!\w)[A-Za-z][A-Za-z0-9+.-]{0,30}://[^/\s:@'\"\x60()\[\]{}<>]+:[^/\s@'\"\x60()\[\]{}<>+]+@[^\s]+")
_AUTH = re.compile(r"(?i)\bAuthorization\s*:\s*(?:Bearer|Basic)\s+([A-Za-z0-9._~+/=-]{8,})")
_PLACEHOLDER = (
    re.compile(r"^sha256:[0-9a-fA-F]{64}$"),
    re.compile(r"^[0-9a-fA-F]{7,40}$"),
    re.compile(r"^\$\{[^}]+\}$"),
    re.compile(r"^<[^>]+>$"),
    re.compile(r"^\{\{[^}]+\}\}$"),
    re.compile(r"^%[^%]+%$"),
    re.compile(r"^\$[A-Za-z_][A-Za-z0-9_]*$"),
)
_DENY_WORDS = ("secret", "credential", "password", "id_rsa", ".pem", ".key", ".p12")


def _entropy(value):
    if not value:
        return 0.0
    total = len(value)
    return -sum((n / total) * math.log2(n / total) for n in Counter(value).values())


def _ordinary(value):
    value = str(value or "").strip()
    if not value or set(value) <= {"*"}:
        return True
    return any(pattern.match(value) for pattern in _PLACEHOLDER)


def _strict_secret(value):
    """A value that looks like a random secret: long, dense, no spaces, not a word, placeholder or path."""
    value = str(value or "").strip().strip("`")
    if len(value) < 16 or any(ch.isspace() for ch in value):
        return False
    if not re.search(r"[A-Za-z]", value) or not re.search(r"[0-9]", value):
        return False
    if _entropy(value) < 3.5 or _ordinary(value):
        return False
    if any(ch in value for ch in "<>$*{}'\"") or "..." in value:
        return False
    if any(ch in value for ch in "/\\") or value.startswith((".", "~")) or re.match(r"^[A-Za-z]:", value):
        return False
    digits = len(re.findall(r"[0-9]", value))
    if digits < 3 and re.fullmatch(r"[A-Za-z][A-Za-z0-9]*(?:[._-][A-Za-z0-9]+)+", value):
        return False
    if digits < 3 and (re.search(r"[a-z][A-Z]", value) or re.match(r"^[A-Z][a-z]+[A-Z]", value)):
        return False
    return True


def _table_cells(line):
    raw = line.strip()
    if raw.startswith("|"): raw = raw[1:]
    if raw.endswith("|") and not raw.endswith("\\|"): raw = raw[:-1]
    cells, current, i = [], [], 0
    while i < len(raw):
        if raw[i] == "\\" and i + 1 < len(raw) and raw[i + 1] == "|":
            current.append("|"); i += 2; continue
        if raw[i] == "|":
            cells.append("".join(current).strip()); current = []
        else:
            current.append(raw[i])
        i += 1
    cells.append("".join(current).strip())
    return cells


def _is_separator(cells):
    return bool(cells) and all(re.fullmatch(r":?-{1,}:?", cell.strip()) for cell in cells)


_CREDENTIAL_COLUMNS = ("password", "passwd", "secret", "token", "api key")
_LINK_CELL = re.compile(r"^(?:[a-z][a-z0-9+.-]*://|www\.|mailto:)\S+$", re.I)
_COMMIT_CELL = re.compile(r"^[0-9a-fA-F]{7,40}$")
_VERSION_CELL = re.compile(r"^v?[0-9]+(?:\.[0-9]+)+(?:[-+][0-9A-Za-z][0-9A-Za-z.-]*)?$", re.I)
_DATE_CELL = re.compile(r"^[0-9]{4}[-/][0-9]{1,2}[-/][0-9]{1,2}(?:[ T][0-9]{2}:[0-9]{2}(?::[0-9]{2})?(?:Z|[+-][0-9]{2}:?[0-9]{2})?)?$")
_TICKET_CELL = re.compile(r"^(?:#[0-9]+|[A-Z][A-Z0-9]{1,}-[0-9]+)$")
_FILE_LINE_CELL = re.compile(r"^[A-Za-z0-9_./-]+\.[A-Za-z0-9]+:[0-9]+(?:-[0-9]+)?$")


def _column_name(cell):
    name = re.sub(r"[*\x60]", "", str(cell or "")).strip().lower()
    name = re.sub(r"[_-]+", " ", name)
    return re.sub(r"\s+", " ", name).strip(" :")


def _credential_column(cell):
    name = _column_name(cell)
    if not name:
        return False
    if name in _CREDENTIAL_COLUMNS:
        return True
    words = name.split()
    if words and words[-1] in ("password", "passwd", "secret", "token"):
        return True
    return name.endswith("api key")


def _ordinary_cell(value):
    text = str(value or "").strip().strip("\x60").strip()
    if text.startswith("<") and text.endswith(">") and "://" in text:
        text = text[1:-1].strip()
    if re.fullmatch(r"\[[^\]]*\]\([^)]*\)", text):
        return True
    return any(pattern.match(text) for pattern in
               (_LINK_CELL, _COMMIT_CELL, _VERSION_CELL, _DATE_CELL, _TICKET_CELL, _FILE_LINE_CELL))


def _table_secret(lines):
    in_table, columns, pending = False, None, None
    for line in lines:
        if in_table:
            if "|" not in line or not line.strip():
                in_table = False
                pending = line if ("|" in line and line.strip()) else None
                continue
            if columns and any(columns):
                for position, cell in enumerate(_table_cells(line)):
                    if position >= len(columns) or not columns[position]:
                        continue
                    value = re.sub(r"[*`]", "", cell).strip()
                    if not _ordinary_cell(value) and _strict_secret(value):
                        return "table credential"
            continue
        if pending is not None and "|" in line and _is_separator(_table_cells(line)):
            columns = [_credential_column(cell) for cell in _table_cells(pending)]
            in_table, pending = True, None
            continue
        pending = line if ("|" in line and line.strip()) else None
    return None


def _pieces(lines, size=PIECE, overlap=OVERLAP):
    buf, used = [], 0
    for line in lines:
        if len(line) > size:
            if buf:
                yield "\n".join(buf); buf, used = [], 0
            start, step = 0, size - overlap
            while True:
                yield line[start:start + size]
                if start + size >= len(line):
                    break
                start += step
        else:
            add = len(line) + (1 if buf else 0)
            if buf and used + add > size:
                yield "\n".join(buf); buf, used = [], 0
                add = len(line)
            buf.append(line); used += add
    if buf:
        yield "\n".join(buf)


def _first(pattern, pieces, validate=None, group=0):
    for piece in pieces:
        for match in pattern.finditer(piece):
            value = match.group(group)
            if validate is None or validate(value):
                return True
    return False


def looks_secret(text):
    if not isinstance(text, str) or not text:
        return None
    lines = text.split("\n")
    pieces = list(_pieces(lines))
    for pattern, name in ((_PRIVATE_KEY, "private key header"), (_GITHUB, "github token"),
                          (_SK, "sk- token"), (_AWS, "aws key"), (_SLACK, "slack token"),
                          (_TELEGRAM, "telegram token"), (_JWT, "jwt"), (_URL_LOGIN, "url credentials")):
        if _first(pattern, pieces):
            return name
    if _first(_AUTH, pieces, lambda value: not _ordinary(value) and _entropy(value) >= 2.5, 1):
        return "authorization header"
    if _first(_QUOTED_KEY, pieces, _strict_secret, 3):
        return "quoted credential"
    if _first(_CREDENTIAL, pieces, _strict_secret, 1):
        return "credential"
    table = _table_secret(lines)
    if table:
        return table
    return None


def _cut(value, hits):
    if len(value) > MAX_TEXT:
        hits.append(TOO_LONG)
        return value[:MAX_TEXT]
    return value


def clean(obj):
    """Return a deep copy with every secret string replaced and the list of hits."""
    hits = []

    def walk(value):
        if isinstance(value, str):
            name = looks_secret(value)
            if name:
                hits.append(name)
                return HIDDEN
            return _cut(value, hits)
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, tuple):
            return tuple(walk(item) for item in value)
        if isinstance(value, dict):
            out = {}
            for key, item in value.items():
                if isinstance(key, str):
                    name = looks_secret(key)
                    if name:
                        hits.append(name)
                        key = HIDDEN
                    else:
                        key = _cut(key, hits)
                out[key] = walk(item)
            return out
        return value

    return walk(obj), hits


def no_login(url):
    """An address without user and password in front of the host."""
    if not isinstance(url, str):
        return url
    return re.sub(r"^([A-Za-z][A-Za-z0-9+.-]*://)[^/\s]*@", r"\1", url)


def denied(path, extra=None):
    raw = str(path).replace("\\", "/")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    for part in parts:
        low = part.lower()
        if low == ".env" or low.startswith(".env"):
            return True
        if any(word in low for word in _DENY_WORDS):
            return True
    if extra:
        if isinstance(extra, str):
            extra = [extra]
        candidates = [raw] + parts
        for pattern in extra:
            for candidate in candidates:
                if fnmatch.fnmatch(candidate, str(pattern)):
                    return True
    return False


def ident(text):
    normal = unicodedata.normalize("NFKD", str(text))
    ascii_text = normal.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return slug[:48].strip("-")
