"""What a queued request carries: the values it found when it was made, and the id it told the agent."""
from . import items

ABSENT = "absent"
MISSING = object()
KINDS = {"ask": "decision", "part": "part", "note": "note"}
def at(item, field):
    """The value of a field of a record (dotted for board.json), or MISSING."""
    if not isinstance(item, dict):
        return MISSING
    if "." not in field:
        return item.get(field, MISSING)
    head, _, rest = field.partition(".")
    node = item.get(head, MISSING)
    return node.get(rest, MISSING) if isinstance(node, dict) else MISSING
def expected(read, op, args, changes):
    """What a queued request found when it was made: every field it changes, or "absent"."""
    out = {}
    for path, new in (changes or {}).items():
        old = read(path)
        if not isinstance(new, dict):
            continue
        if not isinstance(old, dict):
            out[path] = {"id": ABSENT}
        elif op == "set" and path == "board.json":
            out[path] = {field: (ABSENT if at(old, field) is MISSING else at(old, field)) for field, _ in args.get("fields") or []}
        else:
            out[path] = {field: old.get(field, ABSENT) for field in new
                         if field != "id" and old.get(field, MISSING) != new[field]}
    return out
def check_expected(read, wanted, skip=()):
    """A field that has another value now is not overwritten: the request is refused."""
    for path, fields in (wanted or {}).items():
        if not isinstance(fields, dict):
            continue
        item = read(path)
        for field, value in fields.items():
            if field in skip:
                continue
            now = at(item, field)
            if value == ABSENT:
                if now is not MISSING:
                    raise ValueError("the id is taken" if field == "id" else "changed meanwhile: %s" % field)
            elif now is MISSING or now != value:
                raise ValueError("changed meanwhile: %s" % field)
def told_id(op, changes):
    """The id a command told the agent, taken from what it saved."""
    prefix = items.PREFIXES.get(KINDS.get(op))
    if not prefix:
        return None
    for path in changes or {}:
        if path.startswith(prefix) and path.endswith(".json"):
            return path[len(prefix):-5]
    return None
