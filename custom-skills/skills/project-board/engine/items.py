"""Pure item records for the project board."""
import copy
import hashlib
import re
from . import safe
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")
EVERYDAY = {w.casefold() for w in ("OK", "PC", "URL", "API", "ID", "PDF", "AI", "UTC", "GB", "MB")}
CODE_RES = (
    re.compile(r"(?<![A-Za-z0-9])[A-Z]{2,}[0-9]*(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])[A-Z][0-9]+(?:\.[0-9]+)?(?![A-Za-z0-9])"),
    re.compile(r"#[0-9]+"),
)
DECISION_STATES = ("waiting", "answered", "done", "dismissed")
PART_STATES = ("idea", "researched", "planned", "approved")
UNDO = ("easy", "hard", "never")
PREFIXES = {"decision": "decisions/", "part": "parts/", "note": "notes/"}
def check_text(value):
    if isinstance(value, str):
        hit = safe.looks_secret(value)
        if hit: raise ValueError("Refused: text looks like a secret (%s)." % hit)
    elif isinstance(value, dict):
        for key, item in value.items():
            check_text(key)
            check_text(item)
    elif isinstance(value, (list, tuple)):
        for item in value: check_text(item)
    return value
def make_id(text, prefix="item"):
    slug = safe.ident(text or "")
    if len(slug) < 2:
        slug = "%s-%s" % (prefix, hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()[:6])
    slug = slug[:48].strip("-")
    return slug if len(slug) >= 2 else (prefix or "item")[:48]
def unique_id(base, taken):
    if base not in taken: return base
    n = 2
    while base[:44].rstrip("-") + "-" + str(n) in taken: n += 1
    return base[:44].rstrip("-") + "-" + str(n)
def _text(value): return value.strip() if isinstance(value, str) else ""
def _list(value): return list(value) if isinstance(value, (list, tuple)) else []
def _about(value):
    if isinstance(value, list):
        return [x for x in value if isinstance(x, (str, dict)) and x not in ("", {})]
    if isinstance(value, str) and value.strip(): return [value.strip()]
    return []
def _id_from(raw, text, prefix):
    value = raw.get("id")
    if value not in (None, ""):
        if not isinstance(value, str) or not ID_RE.match(value):
            raise ValueError("Bad id: %s." % (value,))
        return value
    return make_id(text, prefix)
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
def ask(raw, known_terms, now, by):
    if not isinstance(raw, dict): raise ValueError("The form must be a JSON object.")
    check_text(raw)
    kind = raw.get("kind") if isinstance(raw.get("kind"), str) else "decision"
    kind = kind.strip().lower()
    if kind not in ("decision", "action"): raise ValueError("Kind must be decision or action.")
    ask_text = _text(raw.get("ask"))
    item_id = _id_from(raw, ask_text, "question")
    terms = {}
    if isinstance(raw.get("terms"), dict):
        for word, meaning in raw["terms"].items():
            if isinstance(word, str) and word.strip(): terms[word.strip()] = _text(meaning)
    options = []
    for index, opt in enumerate(_list(raw.get("options"))):
        if not isinstance(opt, dict):
            options.append({"id": chr(97 + index), "do": str(opt), "gain": "", "cost": ""})
        else:
            options.append({"id": str(opt.get("id") or chr(97 + index)), "do": _text(opt.get("do")),
                            "gain": _text(opt.get("gain")), "cost": _text(opt.get("cost"))})
    steps = []
    for step in _list(raw.get("steps")):
        name = step.get("name") if isinstance(step, dict) else step
        if isinstance(name, str) and name.strip(): steps.append(name.strip())
    again = raw.get("again")
    home = raw.get("home")
    item = {
        "id": item_id, "kind": kind, "ask": ask_text, "explain": _text(raw.get("explain")),
        "terms": terms, "options": options if kind == "decision" else [], "steps": steps if kind == "action" else [],
        "pick": _text(raw.get("pick")), "because": _text(raw.get("because")),
        "adviceFrom": raw.get("adviceFrom") if isinstance(raw.get("adviceFrom"), (dict, str)) else None,
        "undo": raw.get("undo") if raw.get("undo") in UNDO else None,
        "blocks": [str(x) for x in _list(raw.get("blocks"))],
        "about": _about(raw.get("about")), "asked": now, "by": by, "state": "waiting", "answer": None,
        "home": home.strip() if isinstance(home, str) and home.strip() else None,
        "doneAt": None, "why": _text(again) or None,
    }
    item["missing"] = missing(item, known_terms)
    return item, item["missing"]
def answer(item, option, words, home, now, by):
    if not isinstance(item, dict): raise ValueError("No such question.")
    if item.get("kind") not in ("decision", "action"): raise ValueError("This is not a question.")
    if item.get("state") in ("answered", "done"): raise ValueError("This question is already answered.")
    if not isinstance(words, str) or not words.strip(): raise ValueError("The exact words are required.")
    check_text(words); check_text(home)
    new = copy.deepcopy(item)
    chosen = None
    if option not in ("-", None, ""):
        match = next((o.get("id") for o in _list(item.get("options"))
                      if isinstance(o, dict) and str(o.get("id")) == str(option)), None)
        if match is None: raise ValueError("No option %s." % option)
        chosen = match
    new["answer"] = {"option": chosen, "words": words, "at": now, "by": by}
    new["state"] = "answered"
    if home is not None: new["home"] = home
    return new
def _part_steps(value):
    steps = []
    for entry in _list(value):
        if isinstance(entry, str):
            if entry.strip(): steps.append({"name": entry.strip()})
        elif isinstance(entry, dict):
            step = {"name": _text(entry.get("name")) or "step"}
            if entry.get("ticket") not in (None, ""): step["ticket"] = entry.get("ticket")
            if isinstance(entry.get("done"), str) and entry["done"].strip(): step["done"] = entry["done"]
            steps.append(step)
    return steps
def part(raw, now, by):
    if not isinstance(raw, dict): raise ValueError("The form must be a JSON object.")
    check_text(raw)
    name = _text(raw.get("name"))
    item_id = _id_from(raw, name or _text(raw.get("goal")), "part")
    state = raw.get("state") if raw.get("state") is not None else "idea"
    if not isinstance(state, str) or state.strip().lower() not in PART_STATES:
        raise ValueError("State must be idea, researched, planned or approved.")
    order = raw.get("order", 0)
    if isinstance(order, bool): order = 0
    elif isinstance(order, str) and order.strip().lstrip("-").isdigit(): order = int(order.strip())
    elif not isinstance(order, int): order = 0
    plan = raw.get("plan")
    item = dict(raw)
    item.update({
        "id": item_id, "name": name or item_id, "lane": raw.get("lane"), "order": order,
        "after": [str(x) for x in _list(raw.get("after"))], "goal": _text(raw.get("goal")),
        "state": state.strip().lower(), "steps": _part_steps(raw.get("steps")),
        "tickets": _list(raw.get("tickets")),
        "branches": [str(x) for x in _list(raw.get("branches")) if str(x).strip()],
        "plan": plan if isinstance(plan, str) and plan.strip() else None,
        "bug": raw.get("bug") if isinstance(raw.get("bug"), dict) else None,
        "note": _text(raw.get("note")), "at": now, "by": by,
    })
    item.pop("again", None)
    return item
def set_field(item, field, value, known_terms=None):
    if not isinstance(item, dict): raise ValueError("No such record.")
    if not isinstance(field, str) or not field.strip(): raise ValueError("The field name is empty.")
    field = field.strip()
    if field == "id": raise ValueError("The id cannot be changed.")
    check_text(field); check_text(value)
    new = copy.deepcopy(item)
    if field.startswith("terms."):
        word = field[6:].strip()
        if not word: raise ValueError("The term word is empty.")
        terms = dict(new.get("terms")) if isinstance(new.get("terms"), dict) else {}
        if value is None: terms.pop(word, None)
        else: terms[word] = _text(value) if isinstance(value, str) else str(value)
        new["terms"] = terms
    elif field == "state":
        if not isinstance(value, str): raise ValueError("The state must be a word.")
        word = value.strip().lower()
        if new.get("kind") in ("decision", "action"):
            if word not in DECISION_STATES: raise ValueError("State must be waiting, answered, done or dismissed.")
        elif "name" in new or "steps" in new:
            if word not in PART_STATES: raise ValueError("State must be idea, researched, planned or approved.")
        new["state"] = word
    elif field == "terms":
        if not isinstance(value, dict): raise ValueError("terms must be an object word -> meaning.")
        new["terms"] = {str(k).strip(): (v if isinstance(v, str) else str(v)) for k, v in value.items() if str(k).strip()}
    elif field in ("after", "blocks", "about", "tickets", "branches"):
        if isinstance(value, str) and value.strip(): value = [value.strip()]
        if not isinstance(value, list): raise ValueError("%s must be a list." % field)
        new[field] = _about(value) if field == "about" else value
    elif field == "steps":
        if not isinstance(value, list): raise ValueError("steps must be a list.")
        if new.get("kind") in ("decision", "action"):
            new["steps"] = [s if isinstance(s, str) else _text(s.get("name")) for s in value if isinstance(s, (str, dict))]
        else: new["steps"] = _part_steps(value)
    elif field == "options":
        if not isinstance(value, list): raise ValueError("options must be a list.")
        options = []
        for index, opt in enumerate(value):
            if not isinstance(opt, dict): raise ValueError("Each option must be an object.")
            options.append({"id": str(opt.get("id") or chr(97 + index)), "do": _text(opt.get("do")),
                            "gain": _text(opt.get("gain")), "cost": _text(opt.get("cost"))})
        new["options"] = options
    elif field == "order":
        if isinstance(value, str) and value.strip().lstrip("-").isdigit(): value = int(value.strip())
        if not isinstance(value, int) or isinstance(value, bool): raise ValueError("order must be a number.")
        new["order"] = value
    elif field == "undo":
        if value not in UNDO and value is not None: raise ValueError("undo must be easy, hard or never.")
        new["undo"] = value
    elif field == "plan":
        if value is not None and not isinstance(value, str): raise ValueError("plan must be text or null.")
        new["plan"] = value
    else: new[field] = value
    if new.get("kind") in ("decision", "action"): new["missing"] = missing(new, known_terms)
    return new
def note(raw, now, by):
    if isinstance(raw, str): raw = {"text": raw}
    if not isinstance(raw, dict): raise ValueError("The form must be a JSON object.")
    check_text(raw)
    kind = str(raw.get("kind") or "note").strip().lower()
    if kind not in ("note", "task"): raise ValueError("Kind must be note or task.")
    text = _text(raw.get("text") if "text" in raw else raw.get("note"))
    if not text: raise ValueError("The note is empty.")
    return {"id": _id_from(raw, text, "note"), "kind": kind, "text": text, "at": now, "by": by, "done": None}
def done(item, selector, now, by):
    if not isinstance(item, dict): raise ValueError("No such record.")
    new = copy.deepcopy(item)
    if item.get("kind") in ("decision", "action"):
        if selector not in (None, ""): raise ValueError("A question has no steps.")
        if item.get("state") == "done": raise ValueError("Already done.")
        if item.get("state") != "answered": raise ValueError("Not answered yet.")
        new["state"] = "done"; new["doneAt"] = now
        return new
    steps = _list(new.get("steps"))
    if selector in (None, ""): raise ValueError("Name the step.")
    text = str(selector).strip()
    if text.startswith("#") and text[1:].isdigit(): text = text[1:]
    index = None
    if text.isdigit():
        index = int(text) - 1
        if index < 0 or index >= len(steps): raise ValueError("No step %s." % selector)
    else:
        low = text.casefold()
        exact = [i for i, s in enumerate(steps) if isinstance(s, dict) and _text(s.get("name")).casefold() == low]
        if len(exact) == 1: index = exact[0]
        else:
            pref = [i for i, s in enumerate(steps) if isinstance(s, dict) and _text(s.get("name")).casefold().startswith(low)]
            if len(pref) == 1: index = pref[0]
            elif len(pref) > 1:
                names = ", ".join(_text(steps[i].get("name")) for i in pref[:3])
                raise ValueError("Ambiguous step %s: matches %d steps (%s)." % (text, len(pref), names))
            else: raise ValueError("No step starts with %s." % text if steps else "This part has no steps.")
    step = steps[index]
    if not isinstance(step, dict): raise ValueError("No step.")
    if step.get("done"): raise ValueError("That step is already done.")
    step["done"] = now; new["steps"] = steps; new["at"] = now; new["by"] = by
    return new
