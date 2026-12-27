"""Two versions of one question: which stays under the id, which is kept whole under a name of its own."""
import json

from . import items
from .merge_keys import stamp, when


def _key(item):
    return json.dumps(item, sort_keys=True, ensure_ascii=False, default=str)


def _newer(mine, other):
    """The record with the later time; when there is no time to tell, the one that is greater. Both sides of a
    merge have to choose the same one, so the choice never depends on which side is which."""
    a, b = stamp(mine), stamp(other)
    if a is not None and b is not None and a != b:
        return mine if a > b else other
    return mine if _key(mine) >= _key(other) else other


def fits(item):
    """True when the answer was given for this very revision, False when it was not, None when there is none.
    An answer from before revisions were stored counts as fitting."""
    answer = item.get("answer") if isinstance(item, dict) else None
    if not isinstance(answer, dict):
        return None
    rev = answer.get("rev")
    return True if rev is None else rev == items.revision(item)


def split(path, mine, other, taken, exists):
    """Two versions of one question that must not be mixed field by field.

    None when they may be merged. Else (the version that stays under the id, the other version or None when
    it is already kept whole somewhere else, its new id or None). taken(name) says whether a name is used on
    either side, exists(item) whether that version is already kept whole under another name.
    """
    if not path.startswith("decisions/") or not path.endswith(".json"):
        return None
    if not isinstance(mine, dict) or not isinstance(other, dict) or mine == other:
        return None
    if items.revision(mine) == items.revision(other) and fits(mine) is not False and fits(other) is not False:
        return None  # one and the same question: the fields may be merged key by key
    fit_mine, fit_other = fits(mine), fits(other)
    if fit_mine and not fit_other:
        keeper, loser = mine, other
    elif fit_other and not fit_mine:
        keeper, loser = other, mine
    else:
        keeper = _newer(mine, other)
        loser = other if keeper is mine else mine
    if exists(loser):
        return keeper, None, None
    return keeper, loser, items.version_id(path[len("decisions/"):-5], "old" if items.answered(loser) else "new", taken)


def whole(item, ident):
    """A version under its new id: an answered one stays as it is, a waiting one waits."""
    new = dict(item, id=ident)
    if not items.answered(item):
        new.update({"state": "waiting", "answer": None, "doneAt": None})
        new.pop("otherAnswers", None)
        new.pop("conflict", None)
    return new


def _later_answer(first, second):
    a, b = when(first.get("at")), when(second.get("at"))
    if a is not None and b is not None and a != b:
        return first if a > b else second
    return first if _key(first) >= _key(second) else second


def both_answers(mine, other, merged):
    """Both sides answered the same revision differently: both answers are kept. None when that is not the case."""
    if not (items.answered(mine) and items.answered(other)):
        return None
    first, second = mine.get("answer"), other.get("answer")
    if not isinstance(first, dict) or not isinstance(second, dict) or first == second:
        return None
    if fits(mine) is not True or fits(other) is not True:
        return None
    winner, loser = (mine, other) if _later_answer(first, second) is first else (other, mine)
    rows, seen = [], set()
    for row in list(winner.get("otherAnswers") or []) + list(loser.get("otherAnswers") or []) + [loser["answer"]]:
        if not isinstance(row, dict) or row == winner["answer"]:
            continue
        key = _key(row)
        if key not in seen:
            seen.add(key)
            rows.append(row)
    item = dict(merged, answer=winner["answer"], otherAnswers=rows, conflict="two different answers")
    if item.get("state") not in ("answered", "done"):
        item["state"] = "answered"
    return item
