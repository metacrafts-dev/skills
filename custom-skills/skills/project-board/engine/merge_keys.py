"""Three-way merge of one record, key by key (guides/design.md, section 5)."""
import datetime
import json

from . import items

MISSING = object()
DICTS = ("limits", "adapters", "terms")
SETS = ("after", "tickets", "branches", "about", "blocks")


def when(text):
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=datetime.timezone.utc)


def stamp(item):
    """The newest of at, asked and answer.at of a record; None when it carries none."""
    if not isinstance(item, dict):
        return None
    answer = item.get("answer")
    texts = [item.get("at"), item.get("asked"), answer.get("at") if isinstance(answer, dict) else None]
    moments = [moment for moment in map(when, texts) if moment]
    return max(moments) if moments else None


def theirs_win(ours, theirs):
    """Both sides changed the same value: the later record wins; without times the remote one."""
    mine, other = stamp(ours), stamp(theirs)
    if mine is None:
        return True
    if other is None:
        return False
    return other > mine


def _key(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False) if isinstance(value, (dict, list)) else value


def _show(value):
    text = json.dumps(value, sort_keys=True, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
    return text if len(text) <= 80 else text[:77] + "..."


def _changed(base, side):
    return {key: side.get(key, MISSING) for key in set(base) | set(side)
            if base.get(key, MISSING) != side.get(key, MISSING)}


def _merge_mapping(base, ours, theirs, pick, notes, where):
    """A dict by key: one side's change stays, a key both changed goes to the later record."""
    base = base if isinstance(base, dict) else {}
    ours = ours if isinstance(ours, dict) else {}
    theirs = theirs if isinstance(theirs, dict) else {}
    out = {}
    for key in list(ours) + [k for k in theirs if k not in ours]:
        before, mine, other = base.get(key, MISSING), ours.get(key, MISSING), theirs.get(key, MISSING)
        if mine == other:
            value = mine
        elif mine == before:
            value = other
        elif other == before:
            value = mine
        else:
            value = other if pick else mine
            notes.append("%s %s=%s" % (where, key, _show(mine if pick else other)))
        if value is not MISSING:
            out[key] = value
    return out


def _step_name(step):
    return step.get("name") if isinstance(step, dict) else step


def _by_name(rows):
    out = {}
    for row in rows if isinstance(rows, list) else []:
        name = _step_name(row)
        if isinstance(name, str):
            out.setdefault(name, row)
    return out


def _merge_steps(base, ours, theirs, pick, notes, where):
    """Steps by name: two agents finishing different steps keep both."""
    before, mine, other = _by_name(base), _by_name(ours), _by_name(theirs)
    out = []
    for name in list(mine) + [n for n in other if n not in mine]:
        was, one, two = before.get(name, MISSING), mine.get(name, MISSING), other.get(name, MISSING)
        if one == two:
            value = one
        elif one == was:
            value = two
        elif two == was:
            value = one
        else:
            value = two if pick else one
            notes.append("%s step %s" % (where, name))
        if value is not MISSING:
            out.append(value)
    return out


def _merge_set(base, ours, theirs):
    """A list as a set: what one side added stays, what one side removed goes."""
    before = {_key(x): x for x in base} if isinstance(base, list) else {}
    mine = {_key(x): x for x in ours} if isinstance(ours, list) else {}
    other = {_key(x): x for x in theirs} if isinstance(theirs, list) else {}
    gone = {key for key in before if key not in mine or key not in other}
    return [mine.get(key, other.get(key)) for key in list(mine) + [k for k in other if k not in mine] if key not in gone]


def _lists(*values):
    return all(isinstance(value, list) for value in values if value is not MISSING)


def _dicts(*values):
    return all(isinstance(value, dict) for value in values if value is not MISSING)


def merge_item(base, ours, theirs, notes=None, where=""):
    """Three-way, key by key: our change, then theirs; a value both changed goes to the later record."""
    notes = notes if notes is not None else []
    if not isinstance(ours, dict) or not isinstance(theirs, dict):
        pick = theirs_win(ours, theirs)
        if ours != theirs:
            notes.append(where)
        return theirs if pick else ours
    base = base if isinstance(base, dict) else {}
    mine, other, out = _changed(base, ours), _changed(base, theirs), dict(base)
    pick = theirs_win(ours, theirs)
    for key, value in mine.items():
        if value is MISSING:
            out.pop(key, None)
        else:
            out[key] = value
    for key, value in other.items():
        if key in mine and mine[key] != value:
            before = base.get(key, MISSING)
            label = ("%s %s" % (where, key)).strip()
            if key in DICTS and _dicts(before, mine[key], value):
                out[key] = _merge_mapping(before, mine[key], value, pick, notes, label)
                continue
            if key == "steps" and _lists(before, mine[key], value):
                out[key] = _merge_steps(before, mine[key], value, pick, notes, where)
                continue
            if key in SETS and _lists(before, mine[key], value):
                out[key] = _merge_set(before, mine[key], value)
                continue
            notes.append("%s=%s" % (label, _show(mine[key] if pick else value)))
            value = value if pick else mine[key]
        if value is MISSING:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def _answered(item):
    return item.get("state") in ("answered", "done") or isinstance(item.get("answer"), dict)


def split_question(path, before, mine, other, taken):
    """One side answered, the other changed the question: the answered item stays whole as it was answered,
    the changed version becomes a new waiting question <id>-2 (the next free number)."""
    if not path.startswith("decisions/") or not path.endswith(".json"):
        return None
    base = before if isinstance(before, dict) else {}
    if not isinstance(mine, dict) or not isinstance(other, dict) or mine == other:
        return None
    for answered, changed in ((mine, other), (other, mine)):
        if not _answered(answered) or _answered(changed):
            continue
        if items.revision(base) == items.revision(changed) or items.revision(base) != items.revision(answered):
            continue
        ident, number = path[len("decisions/"):-5], 2
        while "decisions/%s-%d.json" % (ident, number) in taken:
            number += 1
        new_path = "decisions/%s-%d.json" % (ident, number)
        taken.add(new_path)
        item = dict(changed)
        item.update({"id": "%s-%d" % (ident, number), "state": "waiting", "answer": None, "doneAt": None})
        return answered, new_path, item
    return None