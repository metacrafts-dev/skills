"""What a question leaves unexplained, and the small helpers the item records share. Pure."""
import re

EVERYDAY = {w.casefold() for w in ("OK", "PC", "URL", "API", "ID", "PDF", "AI", "UTC", "GB", "MB")}
CODE_RES = (
    re.compile(r"(?<![A-Za-z0-9])[A-Z]{2,}[0-9]*(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])[A-Z][0-9]+(?:\.[0-9]+)?(?![A-Za-z0-9])"),
    re.compile(r"#[0-9]+"),
)
UNDO = ("easy", "hard", "never")
def _text(value): return value.strip() if isinstance(value, str) else ""
def _list(value): return list(value) if isinstance(value, (list, tuple)) else []
def _known(known_terms, own_terms=None):
    found = set()
    def add(word):
        if isinstance(word, str) and word.strip(): found.add(word.strip().casefold())
    if isinstance(known_terms, dict):
        for word in known_terms: add(word)
    elif isinstance(known_terms, (list, tuple, set)):
        for row in known_terms:
            if isinstance(row, dict):
                add(row.get("word")); add(row.get("key"))
            else: add(row)
    if isinstance(own_terms, dict):
        for word in own_terms: add(word)
    return found
def _visible(item):
    texts = [item.get("ask"), item.get("explain"), item.get("pick"), item.get("because")]
    for opt in _list(item.get("options")):
        if isinstance(opt, dict): texts.extend([opt.get("do"), opt.get("gain"), opt.get("cost")])
    for step in _list(item.get("steps")):
        texts.append(step.get("name") if isinstance(step, dict) else step)
    if isinstance(item.get("terms"), dict): texts.extend(item["terms"].values())
    return [t for t in texts if isinstance(t, str)]
def missing(item, known_terms=None):
    out = []
    if not _text(item.get("ask")): out.append("ask")
    if len(_text(item.get("explain"))) < 40: out.append("explain")
    kind = item.get("kind") or "decision"
    if kind == "decision":
        options = _list(item.get("options"))
        if len(options) < 2: out.append("options")
        for index, opt in enumerate(options):
            label = opt.get("id") if isinstance(opt, dict) and opt.get("id") else chr(97 + index)
            if not isinstance(opt, dict) or not _text(opt.get("gain")): out.append("option %s gain" % label)
            if not isinstance(opt, dict) or not _text(opt.get("cost")): out.append("option %s cost" % label)
        if not _text(item.get("pick")): out.append("pick")
        if not _text(item.get("because")): out.append("because")
    else:
        steps = _list(item.get("steps"))
        if not any((isinstance(s, str) and s.strip()) or (isinstance(s, dict) and _text(s.get("name"))) for s in steps):
            out.append("steps")
    if item.get("undo") not in UNDO: out.append("undo")
    known = _known(known_terms, item.get("terms"))
    seen = set()
    for text in _visible(item):
        for pattern in CODE_RES:
            for code in pattern.findall(text):
                if code.casefold() in known or code.casefold() in EVERYDAY or code in seen: continue
                seen.add(code); out.append(code)
    return out
