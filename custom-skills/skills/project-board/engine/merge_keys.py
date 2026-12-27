"""Three-way merge of one record, key by key (guides/design.md, section 5)."""
import datetime
import json

MISSING = object()
# Lists that section "merge" of the guide names as sets; every other list is taken whole.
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
    if value is MISSING:
        return "absent"
    text = json.dumps(value, sort_keys=True, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
    return text if len(text) <= 80 else text[:77] + "..."


def _plain(value):
    return None if value is MISSING else value


def _changed(base, side):
    return {key: side.get(key, MISSING) for key in set(base) | set(side)
            if base.get(key, MISSING) != side.get(key, MISSING)}


def _conflict(path, key, kept, dropped, notes, rows):
    """A key both sides changed differently: the loser is named in the commit and kept in merge-notes.json."""
    notes.append(("%s %s=%s" % (path, key, _show(dropped))) if key else ("%s=%s" % (path, _show(dropped))))
    rows.append({"path": path, "key": key, "kept": _plain(kept), "dropped": _plain(dropped)})


def _lists(*values):
    return all(isinstance(value, list) for value in values if value is not MISSING)


def _dicts(*values):
    return all(isinstance(value, dict) for value in values if value is not MISSING)


def _step_name(step):
    return step.get("name") if isinstance(step, dict) else step


def keep_step_marks(new_steps, form, old_steps, objects_keep):
    """What a step keeps from the old step with the same name (stripped, case ignored), in place.

    An entry of the form that is only a text keeps done, ticket and plan of that old step. An object
    entry says everything itself; with objects_keep (saving a part again) it also keeps each mark it
    does not name, and a step that keeps its done by name also keeps the old ticket when it names none."""
    if not isinstance(old_steps, list):
        return new_steps
    old, forms = {}, {}
    for step in old_steps:
        if isinstance(step, dict) and isinstance(step.get("name"), str) and step["name"].strip():
            old.setdefault(step["name"].strip().casefold(), step)
    for entry in form if isinstance(form, list) else []:
        name = entry if isinstance(entry, str) else entry.get("name") if isinstance(entry, dict) else None
        if isinstance(name, str) and name.strip():
            forms.setdefault(name.strip().casefold(), entry)
    for step in new_steps:
        old_step, entry = old.get(step["name"].casefold()), forms.get(step["name"].casefold())
        if old_step is None or entry is None:
            continue
        text = isinstance(entry, str)
        keeps = text or objects_keep
        done_kept = keeps and not step.get("done") and bool(old_step.get("done"))
        if done_kept:
            step["done"] = old_step["done"]
        if (text and not objects_keep) or done_kept:
            if step.get("ticket") in (None, "") and old_step.get("ticket") not in (None, ""):
                step["ticket"] = old_step["ticket"]
        if keeps and (text or "plan" not in entry) and not step.get("plan") and old_step.get("plan") is True:
            step["plan"] = True
    return new_steps


def _by_name(rows):
    out = {}
    for row in rows if isinstance(rows, list) else []:
        name = _step_name(row)
        if isinstance(name, str):
            out.setdefault(name, row)
    return out


def _merge_steps(base, ours, theirs, pick, notes, rows, path):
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
            notes.append("%s step %s" % (path, name))
            rows.append({"path": path, "key": "steps.%s" % name, "kept": _plain(value),
                         "dropped": _plain(one if pick else two)})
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


def _merge_value(before, mine, other, pick, notes, rows, path, key):
    """One key both sides changed differently: dicts go key by key down to the deepest level, a list named as a
    set keeps both sides' changes, steps keep both; every other value goes to the later record."""
    if _dicts(before, mine, other):
        return _merge_mapping(before, mine, other, pick, notes, rows, path, key)
    if key == "steps" and _lists(before, mine, other):
        return _merge_steps(before, mine, other, pick, notes, rows, path)
    if key in SETS and _lists(before, mine, other):
        return _merge_set(before, mine, other)
    kept, dropped = (other, mine) if pick else (mine, other)
    _conflict(path, key, kept, dropped, notes, rows)
    return kept


def _merge_mapping(base, ours, theirs, pick, notes, rows, path, prefix=""):
    """A dict by key: one side's change stays, a key both changed goes on the same way, one level deeper."""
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
            dotted = "%s.%s" % (prefix, key) if prefix else str(key)
            value = _merge_value(before, mine, other, pick, notes, rows, path, dotted)
        if value is not MISSING:
            out[key] = value
    return out


def merge_item(base, ours, theirs, notes=None, where="", rows=None):
    """Three-way, key by key: our change, then theirs; a value both changed goes to the later record.

    notes are lines for the commit message, rows are the same conflicts for merge-notes.json.
    """
    notes = notes if notes is not None else []
    rows = rows if rows is not None else []
    if not isinstance(ours, dict) or not isinstance(theirs, dict):
        pick = theirs_win(ours, theirs)
        if ours != theirs:
            _conflict(where, "", theirs if pick else ours, ours if pick else theirs, notes, rows)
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
            value = _merge_value(base.get(key, MISSING), mine[key], value, pick, notes, rows, where, str(key))
        if value is MISSING:
            out.pop(key, None)
        else:
            out[key] = value
    return out
