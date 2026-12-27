"""What a merge lays over the other side's tree: our changes, key by key where both sides changed a file."""
import json

from . import merge_versions
from .merge_keys import merge_item
from .store import load


def values(store, spec, paths):
    found = store._cat(spec, paths) if spec else {}
    out = {}
    for path, raw in found.items():
        value = load(raw)
        if value is not None:
            out[path] = value
    return out


def changed_paths(store, base, side):
    if not base:
        base = store._ok(["hash-object", "-t", "tree", "--stdin"], input=b"", binary=True).decode().strip()
    out = store._ok(["diff-tree", "-r", "--no-renames", "--name-only", "-z", base, side], binary=True)
    return [name.decode("utf-8") for name in out.split(b"\0") if name]


def union(path, before, mine, other):
    """requests.json and merge-notes.json are lists of facts, not opinions: what any side knows stays.
    requests.json keeps the newest 500 requests, merge-notes.json the newest 50 conflicts."""
    if path == "requests.json":
        rows = {}
        for side in (before, mine, other):
            if isinstance(side, dict):
                rows.update({key: value for key, value in side.items() if isinstance(value, dict)})
        ordered = sorted(rows.items(), key=lambda pair: (str(pair[1].get("at") or ""), pair[0]))
        return dict(ordered[-500:])
    rows, seen = [], set()
    for side in (before, mine, other):
        for row in (side.get("conflicts") if isinstance(side, dict) and isinstance(side.get("conflicts"), list) else []):
            key = json.dumps(row, sort_keys=True, ensure_ascii=False, default=str)
            if isinstance(row, dict) and key not in seen:
                seen.add(key)
                rows.append(row)
    rows.sort(key=lambda row: str(row.get("at") or ""))
    return {"conflicts": rows[-50:]}


def merge_changes(store, base, local, other):
    """What to lay over the other side's tree: our changes, merged key by key where both sides changed a file.
    Returns (changes, notes, rows): the notes name what a merge left out, the rows say the same for merge-notes.json."""
    ours = set(changed_paths(store, base, local))
    theirs = set(changed_paths(store, base, other))
    paths = sorted(ours | theirs)
    mine, other_side, before = values(store, local, paths), values(store, other, paths), values(store, base, paths)
    taken = set(store._ls_tree(local)) | set(store._ls_tree(other)) | (set(store._ls_tree(base)) if base else set())
    known = {}

    def versions():
        if not known:
            rows = [name for name in sorted(taken) if name.startswith("decisions/") and name.endswith(".json")]
            known.update(values(store, local, rows))
            known.update(values(store, other, rows))
        return known

    def exists(item):
        body = {key: value for key, value in item.items() if key != "id"}
        return any(isinstance(row, dict) and name != path and {key: value for key, value in row.items() if key != "id"} == body
                   for name, row in versions().items())

    notes, rows, out = [], [], {}
    for path in paths:
        if path not in ours:
            continue
        if path not in theirs:
            out[path] = mine.get(path)
        elif path == "board.json" and not base:
            continue
        elif path in ("requests.json", "merge-notes.json"):
            out[path] = union(path, before.get(path), mine.get(path), other_side.get(path))
        elif path not in other_side:
            out[path] = mine.get(path)
        elif path not in mine:
            continue
        else:
            split = None
            if path.startswith("decisions/"):
                split = merge_versions.split(path, mine[path], other_side[path],
                                             lambda name: "decisions/%s.json" % name in taken, exists)
            if split:
                keeper, loser, ident = split
                out[path] = keeper
                if loser is not None:
                    taken.add("decisions/%s.json" % ident)
                    out["decisions/%s.json" % ident] = merge_versions.whole(loser, ident)
            else:
                merged = merge_item(before.get(path), mine[path], other_side[path], notes, path, rows)
                if path.startswith("decisions/"):
                    both = merge_versions.both_answers(mine[path], other_side[path], merged)
                    if both:
                        merged = both
                out[path] = merged
    return out, notes, rows


