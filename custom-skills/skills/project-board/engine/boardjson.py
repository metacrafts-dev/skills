"""board.json: which fields may be changed and what they may hold (guides/settings.md; design.md, section 4)."""
import os
import re

ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")
FIELDS = ("mainRef", "readRefs", "denyPaths", "lanes", "limits", "push", "name", "adapters")
LIMITS = ("recordBehindMinutes", "questionHours", "silentMinutes")


def sources():
    """The names of the sources that exist."""
    folder = os.path.join(os.path.dirname(os.path.realpath(__file__)), "adapters")
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return sorted(name[:-3] for name in names if name.endswith(".py") and not name.startswith("_"))


def _text(value, what):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("%s must be a text that is not empty." % what)
    return value.strip()


def _texts(value, what):
    if not isinstance(value, list):
        raise ValueError("%s must be a list." % what)
    return [_text(item, "every entry of %s" % what) for item in value]


def _number(value, what):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ValueError("%s must be a number that is not negative." % what)
    return value


def _bool(value, what):
    if not isinstance(value, bool):
        raise ValueError("%s must be true or false." % what)
    return value


def _read_refs(value):
    if not isinstance(value, list):
        raise ValueError("readRefs must be a list.")
    out = []
    for entry in value:
        if isinstance(entry, str):
            out.append(_text(entry, "every readRefs entry"))
        elif isinstance(entry, dict):
            ref = _text(entry.get("ref"), "the ref of every readRefs entry")
            paths = entry.get("paths")
            out.append({"ref": ref} if paths is None else {"ref": ref, "paths": _texts(paths, "the paths of a readRefs entry")})
        else:
            raise ValueError('every readRefs entry is a branch name or {"ref": ..., "paths": [...]}.')
    return out


def _lanes(value):
    if not isinstance(value, list) or not value:
        raise ValueError("lanes must be a list with at least one lane.")
    out, seen = [], set()
    for lane in value:
        if not isinstance(lane, dict):
            raise ValueError("every lane is an object with id, name and serial.")
        lane_id = lane.get("id")
        if not isinstance(lane_id, str) or not ID.fullmatch(lane_id):
            raise ValueError("a lane id matches %s; got %r." % (ID.pattern, lane_id))
        if lane_id in seen:
            raise ValueError("the lane %s is listed twice." % lane_id)
        seen.add(lane_id)
        out.append({"id": lane_id, "name": _text(lane.get("name"), "the name of lane %s" % lane_id),
                    "serial": _bool(lane.get("serial", True), "serial of lane %s" % lane_id)})
    return out


def _limits(old, value):
    if not isinstance(value, dict):
        raise ValueError("limits must be an object.")
    unknown = sorted(set(value) - set(LIMITS))
    if unknown:
        raise ValueError("unknown limit %s; the limits are %s." % (", ".join(unknown), ", ".join(LIMITS)))
    new = dict(old) if isinstance(old, dict) else {}
    for name, number in value.items():
        new[name] = _number(number, name)
    return new


def _adapter(name, old, value):
    known = sources()
    if name not in known:
        raise ValueError("there is no source %s; the sources are %s." % (name, ", ".join(known)))
    if not isinstance(value, dict):
        raise ValueError('adapters.%s must be an object, for example {"on": false}.' % name)
    new = dict(old) if isinstance(old, dict) else {}
    for key, item in value.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError("the settings of %s are named by texts." % name)
        if item is None:
            new.pop(key, None)
        else:
            new[key] = item
    if "on" in new:
        _bool(new["on"], "adapters.%s.on" % name)
    return new


def _adapters(old, value):
    if not isinstance(value, dict):
        raise ValueError("adapters must be an object: source name -> settings.")
    new = dict(old) if isinstance(old, dict) else {}
    for name, settings in value.items():
        new[name] = _adapter(name, new.get(name), settings)
    return new


def apply(board, field, value):
    """A copy of board.json with one field changed; ValueError says why a field or a value is refused.

    adapters.<name> and limits.<name> change one source or one limit and leave the other settings of
    that source as they are; a setting given as null is taken away.
    """
    board = dict(board) if isinstance(board, dict) else {"projectBoard": 1}
    name = str(field).strip()
    if "." in name:
        head, _, rest = name.partition(".")
        if head == "limits" and rest in LIMITS:
            board["limits"] = _limits(board.get("limits"), {rest: value})
        elif head == "adapters" and rest:
            old = board.get("adapters") if isinstance(board.get("adapters"), dict) else {}
            board["adapters"] = _adapters(old, {rest: value})
        else:
            raise ValueError("%s is not a setting; use adapters.<source> or limits.<name>." % name)
        return board
    if name == "mainRef":
        board[name] = _text(value, "mainRef")
    elif name == "readRefs":
        board[name] = _read_refs(value)
    elif name == "denyPaths":
        board[name] = _texts(value, "denyPaths")
    elif name == "lanes":
        board[name] = _lanes(value)
    elif name == "limits":
        board[name] = _limits(board.get("limits"), value)
    elif name == "push":
        board[name] = _bool(value, "push")
    elif name == "name":
        board[name] = _text(value, "name")
    elif name == "adapters":
        board[name] = _adapters(board.get("adapters"), value)
    else:
        raise ValueError("%s is not a setting of board.json; use %s, adapters.<source> or limits.<name>."
                         % (name, ", ".join(FIELDS[:-1])))
    return board
