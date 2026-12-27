"""Guesses adapter: question-like lines in configured files."""
import datetime, os, re, time
from .. import filecap, mdtext, safe
NAME, EVERY = "guesses", 300
DEFAULT_MINUTES = 7 * 24 * 60
_ISO = re.compile(r"\b(\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?)\b")
_ANSWER = re.compile(r"(?i)\b(answered|typed|done|removed)\b")

def _now():
    return datetime.datetime.now(datetime.timezone.utc)

def _parse_time(raw):
    text = raw.strip()
    if " " in text and "T" not in text: text = text.replace(" ", "T", 1)
    if text.endswith("Z"): text = text[:-1] + "+00:00"
    text = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", text)
    try: moment = datetime.datetime.fromisoformat(text)
    except ValueError: return None
    if moment.tzinfo is None: moment = moment.replace(tzinfo=datetime.timezone.utc)
    return moment.astimezone(datetime.timezone.utc)

def _line_time(line):
    for match in _ISO.finditer(line):
        moment = _parse_time(match.group(1))
        if moment is not None: return moment
    return None

def _words(text):
    return re.findall(r"[^\W_]+", str(text).lower(), flags=re.UNICODE)

def _mentions(later, first):
    if not first: return False
    words = _words(later)
    width = len(first)
    return any(words[i:i + width] == first for i in range(len(words) - width + 1))

def _read_settings(settings):
    board = settings.get("board") if isinstance(settings, dict) and isinstance(settings.get("board"), dict) else {}
    deny = []
    if isinstance(settings, dict):
        raw_deny = settings.get("denyPaths") if settings.get("denyPaths") is not None else board.get("denyPaths")
        deny = [raw_deny] if isinstance(raw_deny, str) else list(raw_deny) if isinstance(raw_deny, (list, tuple)) else []
    if isinstance(settings, dict):
        refs = settings.get("readRefs")
        if refs is None: refs = board.get("readRefs")
        if refs: return {"readRefs": refs, "denyPaths": deny}
        main = settings.get("mainRef") or board.get("mainRef")
        if main: return {"readRefs": [main], "denyPaths": deny}
    return {"readRefs": ["main"], "denyPaths": deny}

def _specs(settings):
    if isinstance(settings, (list, tuple)):
        raw = settings
    elif isinstance(settings, dict):
        raw = settings.get("guesses")
        if raw is None and "file" in settings: raw = [settings]
    else:
        raw = []
    if isinstance(raw, dict): raw = [raw]
    return [s for s in raw if isinstance(s, dict)] if isinstance(raw, (list, tuple)) else []

def _load(project, settings, spec, tree_cache):
    name = spec.get("file")
    if not isinstance(name, str) or not name: return None
    if os.path.isabs(name):
        data = filecap.open_read(project, name, _read_settings(settings)["denyPaths"])
        return mdtext.text_of(data)
    if "tree" not in tree_cache:
        tree_cache["tree"] = mdtext.Tree(project, _read_settings(settings))
        tree_cache["map"] = tree_cache["tree"]()
    entry = tree_cache["map"].get(name)
    if not entry or entry["mode"] == "120000" or entry["type"] != "blob" or not entry["mode"].startswith("100"):
        return None
    data = tree_cache["tree"].blobs([entry]).get(entry["blob"])
    if data is not None and len(data) > filecap.TAIL:
        data = data[-filecap.TAIL:]
    return mdtext.text_of(data)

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

def _for_spec(project, settings, spec, tree_cache):
    text = _load(project, settings, spec, tree_cache)
    if text is None: return []
    pattern = filecap.compile_pattern(str(spec.get("pattern") or ""))
    if pattern is None:
        return []
    minutes = spec.get("minutes")
    if not isinstance(minutes, (int, float)) or isinstance(minutes, bool) or minutes <= 0:
        minutes = DEFAULT_MINUTES
    now = _now()
    lines = [line[:filecap.LINE_CUT] for line in text.splitlines()[-200:]]
    label = spec.get("title") or spec.get("file")
    url = safe.no_login(spec.get("url"))
    found = []
    started = time.monotonic()
    for index, line in enumerate(lines):
        if time.monotonic() - started > filecap.PATTERN_SECONDS:
            raise RuntimeError(filecap.TOO_SLOW)
        match = pattern.search(line)
        if not match: continue
        try:
            raw_title = match.group(1) if pattern.groups >= 1 else match.group(0)
        except IndexError:
            raw_title = match.group(0)
        title_full = mdtext.collapse(mdtext.strip_marks(raw_title or ""))
        if not title_full: continue
        moment = _line_time(line)
        if moment is None: continue
        if (now - moment).total_seconds() > minutes * 60: continue
        first = _words(title_full)[:5]
        dropped = False
        for later in lines[index + 1:]:
            if _ANSWER.search(later) and _mentions(later, first):
                dropped = True
                break
        if dropped: continue
        found.append({"moment": moment, "title": mdtext.cut(title_full, 140),
                      "why": mdtext.collapse(mdtext.strip_marks(line)), "label": label, "url": url})
    return found

def detect(project, settings):
    tree_cache = {}
    for spec in _specs(settings):
        name = spec.get("file")
        if not isinstance(name, str) or not name: continue
        if os.path.isabs(name):
            if filecap.open_read(project, name, _read_settings(settings)["denyPaths"]) is not None:
                return True
        else:
            if mdtext.Tree(project, _read_settings(settings))().get(name): return True
    return False

def collect(project, settings, before):
    tree_cache, used, rows = {}, set(), []
    for spec in _specs(settings):
        rows.extend(_for_spec(project, settings, spec, tree_cache))
    rows.sort(key=lambda row: row["moment"], reverse=True)
    guesses = []
    for row in rows:
        base = safe.ident(row["title"]) or safe.ident(os.path.basename(str(row.get("label") or "guess"))) or "guess"
        guesses.append({"key": _unique(base, used), "title": row["title"], "why": row["why"],
                        "label": row["label"], "url": row["url"]})
    return {"guesses": guesses}
