"""Small pure helpers every rule of the page uses: times, numbers, lists, short texts."""

import re
from datetime import datetime, timezone
from urllib.parse import quote

try:
    from engine import clock
except ImportError:  # the engine started from inside its own folder
    import clock

TICKET = re.compile(r"^#?(\d+)$")
OLD = datetime.min.replace(tzinfo=timezone.utc)

def when(text):
    """ISO text -> a datetime that can be compared; anything unreadable -> None."""
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)

def newest(*texts):
    """The newest of several ISO texts, as it was written; None when there is none."""
    best, best_at = None, None
    for text in texts:
        moment = when(text)
        if moment and (best_at is None or moment > best_at):
            best, best_at = text, moment
    return best

def newest_first(rows, key="at"):
    """Rows newest first; rows without a time stay last, in their own order."""
    return sorted(rows, key=lambda row: -(when(row.get(key)) or OLD).timestamp())

def age(text, now):
    """Minutes since a time through clock.age; None when the time or now is unknown; the future is very old."""
    if when(text) is None or now is None:
        return None
    return clock.age(text, now) / 60

def fresh(text, now, minutes):
    """Is this time within the last minutes? A time in the future or an unknown one is not."""
    minutes_ago = age(text, now)
    return minutes_ago is not None and minutes_ago <= minutes

def latest(items, key="at"):
    """The item with the newest time; None when no item has one."""
    at = newest(*[item.get(key) for item in items])
    return next((item for item in items if item.get(key) == at), None) if at else None

def cut(text, limit=90):
    """Plain text on one line, cut at a limit on a word boundary."""
    flat = " ".join(str(text if text is not None else "").split())
    if len(flat) <= limit:
        return flat
    return (flat[:limit - 1].rsplit(" ", 1)[0].rstrip(",;:.") or flat[:limit - 1]) + "…"

def base(path):
    """The file name of a path."""
    return str(path or "").rsplit("/", 1)[-1]

def number(value):
    """12, "12" and "#12" -> 12; anything else -> None."""
    if isinstance(value, bool) or value is None:
        return None
    found = TICKET.match(str(value).strip())
    return int(found.group(1)) if found and int(found.group(1)) > 0 else None

def seq(value):
    """A list out of whatever the record or the facts hold."""
    return list(value) if isinstance(value, (list, tuple)) else []

def listing(value):
    """The dicts of a list; anything else -> nothing."""
    return [item for item in seq(value) if isinstance(item, dict)]

def whole(value):
    """A count out of whatever the facts hold."""
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else 0

def _commit_fits(commit, sha):
    a, b = str(commit or "").strip().lower(), str(sha or "").strip().lower()
    return len(a) >= 7 and len(b) >= 7 and (a.startswith(b) or b.startswith(a))

def run_head(commit, ctx):
    """The one branch or worktree of the project whose head commit matches commit by prefix."""
    seen, hits = set(), []
    for item in list(ctx.get("git_branches") or []) + list(ctx.get("worktrees") or []):
        if not isinstance(item, dict) or not _commit_fits(commit, item.get("sha")):
            continue
        branch = str(item.get("branch") or item.get("name") or "")
        key = (str(item.get("sha")).lower(), branch)
        if key in seen:
            continue
        seen.add(key)
        hits.append(item)
    return hits[0] if len(hits) == 1 else None

def blob_url(repo, ref, path):
    """The address of a file on GitHub, which knows the branch without the name of the remote."""
    return "%s/blob/%s/%s" % (repo, quote(ref[len("origin/"):] if ref.startswith("origin/") else ref), quote(path))
