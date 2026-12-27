"""Checks that need attention, and stamps of what was looked at."""
import datetime
import difflib
import json
import os
import re
from . import cli_check_state as state
from . import clock, items, project as project_mod
from .cli_check_state import cut as _cut, inbox_lines, parse as _parse
def snapshot(store, prefix):
    try:
        data = store.all(prefix)
    except Exception:
        data = {}
    return data if isinstance(data, dict) else {}
def record_ids(store, kinds=None):
    found = []
    for kind in (kinds or list(items.PREFIXES)):
        prefix = items.PREFIXES.get(kind)
        if not prefix:
            continue
        for path, value in snapshot(store, prefix).items():
            pid = value.get("id") if isinstance(value, dict) and isinstance(value.get("id"), str) else None
            if not pid and path.startswith(prefix) and path.endswith(".json"):
                pid = path[len(prefix):-5]
            if isinstance(pid, str) and pid and pid not in found:
                found.append(pid)
    return found
def locate(read, item_id, kinds):
    for kind in kinds:
        prefix = items.PREFIXES.get(kind)
        if not prefix:
            continue
        path = prefix + item_id + ".json"
        value = read(path)
        if isinstance(value, dict):
            return kind, path, value
    return None
def near(store, item_id, kinds=None):
    names = record_ids(store, kinds)
    found = difflib.get_close_matches(item_id, names, n=3, cutoff=0.3)
    for name in names:
        if len(found) >= 3:
            break
        if name not in found and (name.startswith(item_id) or item_id.startswith(name)):
            found.append(name)
    return found[:3]
def unknown_message(store, item_id, kinds=None):
    found = near(store, item_id, kinds)
    tail = (" Near: %s." % ", ".join(found)) if found else ""
    return "Unknown id: %s.%s" % (item_id, tail)
def load_checks(project):
    """checks.json in its one shape: {"<id>": {"at", "by"}, "*": {"at", "by"}}; anything else is not a stamp."""
    data = project_mod.read_json(os.path.join(project.state_dir, "checks.json"), {})
    if not isinstance(data, dict): return {}
    return {key: value for key, value in data.items()
            if isinstance(key, str) and isinstance(value, dict) and isinstance(value.get("at"), str)}
def stamp(project, ids, now, by):
    """I looked: these ids are still right. "*" stands for everything a whole check found right."""
    data = load_checks(project)
    for item_id in ids or []:
        if isinstance(item_id, str) and item_id:
            data[item_id] = {"at": now, "by": by}
    project_mod.write_json(os.path.join(project.state_dir, "checks.json"), data)
def _stamp_at(checks, item_id):
    """The newest time this id was confirmed, as written: its own stamp or the stamp of a whole check."""
    times = [text for text in (checks[key].get("at") for key in (item_id, "*") if isinstance(checks.get(key), dict))
             if _parse(text)]
    return max(times, key=_parse) if times else None
def _minutes(text, now_dt):
    """Minutes since a time through clock.age: a time in the future counts as very old; None without a time."""
    if _parse(text) is None or now_dt is None:
        return None
    return clock.age(text, now_dt) / 60.0
def lock_line(project, store):
    """The message for a lock file on the record branch: check says it while no git command runs."""
    try:
        name = store.branch()
        if not name:
            return None
        common = project_mod.git(project, "rev-parse", "--git-common-dir", check=False).strip() or ".git"
        root = project.repo if project.repo and os.path.isdir(project.repo) else os.getcwd()
        if not os.path.isabs(common):
            common = os.path.join(root, common)
        path = os.path.join(common, "refs", "heads", name + ".lock")
        moment = datetime.datetime.fromtimestamp(os.stat(path).st_mtime).astimezone().replace(microsecond=0)
    except Exception:
        return None
    return "The record is locked by %s (since %s). If no git command runs, remove it." % (path, moment.isoformat(timespec="seconds"))
def _newest(*texts):
    times = [text for text in texts if _parse(text)]
    return max(times, key=_parse) if times else None
def _timer_lines(sync_data=None, now_dt=None):
    """The timer: what sync.json says about its last tick when it says anything, else what the system says."""
    if isinstance(sync_data, dict) and isinstance(sync_data.get("lastTimer"), str):
        return state.timer_lines(sync_data, now_dt)
    try:
        from . import timer
        running = timer.state()
    except Exception:
        try: active = project_mod.run("systemctl", ["is-active", "project-board.timer"]).strip() == "active"
        except Exception: active = False
        return [] if active else ["The timer is stopped. Run: board setup"]
    if isinstance(running, dict) and not running.get("active"):
        return ["The timer is stopped. Run: board setup"]
    return []
def _data_times(data):
    times = []
    def add(value):
        if isinstance(value, str) and _parse(value):
            times.append(value)
    if isinstance(data, dict):
        for key, value in data.items():
            low = str(key).lower()
            if any(word in low for word in ("at", "time", "generated", "finished", "last", "updated")):
                add(value)
        for key in ("branches", "worktrees", "tags", "issues", "prs", "runs", "agents"):
            rows = data.get(key)
            if isinstance(rows, list):
                for row in rows:
                    if isinstance(row, dict):
                        for field in ("at", "movedAt", "updatedAt", "closedAt", "mergedAt"):
                            add(row.get(field))
    return times
def _state_facts(project):
    sync_data = project_mod.read_json(os.path.join(project.state_dir, "sync.json"), None)
    sources = []
    folder = os.path.join(project.state_dir, "sources")
    try:
        names = os.listdir(folder)
    except OSError:
        names = []
    for name in sorted(names):
        if not name.endswith(".json") or name.startswith("."):
            continue
        data = project_mod.read_json(os.path.join(folder, name), None)
        if isinstance(data, dict):
            sources.append({"name": name[:-5], "data": data})
    return sync_data, sources
def _newest_fact_time(sync_data, sources):
    times = []
    if isinstance(sync_data, dict):
        times.extend(_data_times(sync_data))
    for source in sources:
        times.extend(_data_times(source["data"]))
    timed = [(text, _parse(text)) for text in times]
    timed = [(text, moment) for text, moment in timed if moment]
    if not timed:
        return None
    return max(timed, key=lambda pair: pair[1])[0]
def _branch_times(sources):
    found = {}
    def put(name, text):
        if isinstance(name, str) and name and _parse(text):
            moment = _parse(text)
            old = _parse(found.get(name))
            if old is None or moment > old:
                found[name] = text
    for source in sources:
        data = source["data"]
        facts = data.get("facts") if isinstance(data.get("facts"), dict) else data
        if not isinstance(facts, dict):
            continue
        for branch in facts.get("branches") or []:
            if isinstance(branch, dict):
                put(branch.get("name"), branch.get("at") or branch.get("movedAt"))
        for tree in facts.get("worktrees") or []:
            if isinstance(tree, dict):
                put(tree.get("branch"), tree.get("movedAt") or tree.get("at"))
    return found
def _moved_parts(parts, sources, checks):
    """Parts whose branch or worktree moved after the part was last written or last confirmed."""
    branch_times = _branch_times(sources)
    moved, seen = [], set()
    for part in parts:
        pid = part.get("id")
        if not pid or pid in seen:
            continue
        since = _parse(_newest(part.get("at"), _stamp_at(checks, pid)))
        for name in part.get("branches") or []:
            moment = _parse(branch_times.get(str(name)))
            if moment and (since is None or moment > since):
                moved.append(part)
                seen.add(pid)
                break
    return moved
def _row_time(row, store):
    """When a question was saved: its asked time, else savedAt, else the commit that saved it."""
    for key in ("asked", "savedAt"):
        value = row.get(key)
        if _parse(value):
            return value
    item_id, committed = row.get("id"), getattr(store, "committed_at", None)
    if isinstance(item_id, str) and item_id and callable(committed):
        try: value = committed("decisions/%s.json" % item_id)
        except Exception: value = None
        if _parse(value):
            return value
    return None

def _can_wait(row, checks, now_dt, store):
    """A question marked later can wait: check does not nag about it for 7 days."""
    if row.get("later") is not True:
        return False
    age = _minutes(_newest(_stamp_at(checks, row.get("id")), _row_time(row, store)), now_dt)
    return age is not None and age <= 7 * 24 * 60

def _allow_lines(sources):
    """The board allow command for a source that was refused on this computer."""
    from . import combine_changes as C
    lines, seen = [], set()
    for source in sources:
        data = source.get("data") if isinstance(source.get("data"), dict) else {}
        if data.get("ok") is not False or not isinstance(data.get("note"), str):
            continue
        hit = re.search(r"board allow '([^']+)'", data.get("note"))
        if not hit:
            continue
        pattern = hit.group(1)
        if pattern in seen:
            continue
        seen.add(pattern)
        label = C.friendly(source.get("name"))
        lines.append(_cut("%s: not allowed on this computer yet. Run: board allow '%s'"
                          % (label[:1].upper() + label[1:], pattern)))
    return lines
def run(project, store, now=None, by=None):
    now, by = now or project_mod.now(), by or project_mod.tool()
    now_dt = _parse(now)
    lines = []
    sync_data, sources = _state_facts(project)
    lines.extend(state.sending_lines(project, sync_data))  # sending, saves that wait, saves that were refused
    lines.extend(_timer_lines(sync_data, now_dt))
    if isinstance(sync_data, dict) and sync_data.get("ok") is False and sync_data.get("note"):
        lines.append(_cut("The last refresh failed: %s" % sync_data.get("note")))
    locked = lock_line(project, store)
    if locked:
        lines.append(locked)
    newest = _newest_fact_time(sync_data, sources)
    if newest is None:
        lines.append("The refresh has not run yet.")
    elif (_minutes(newest, now_dt) or 0) > 10: lines.append("The refresh stopped: the facts are older than 10 minutes.")
    lines.extend(_allow_lines(sources))
    lines.extend(state.merge_lines(store, now_dt))
    decisions = [v for v in snapshot(store, "decisions/").values() if isinstance(v, dict) and v.get("id")]
    parts = [v for v in snapshot(store, "parts/").values() if isinstance(v, dict) and v.get("id")]
    board = store.read("board.json")
    limits = board.get("limits") if isinstance(board, dict) and isinstance(board.get("limits"), dict) else {}
    try:
        hours = float(limits.get("questionHours", 24))
    except (TypeError, ValueError):
        hours = 24.0
    checks = load_checks(project)
    waiting = sorted([d for d in decisions if d.get("state") == "waiting"],
                     key=lambda d: (bool(d.get("later")) and not bool(d.get("urgent")), not bool(d.get("urgent")),
                                    str(_row_time(d, store) or "")))
    listed = set()
    for row in waiting:
        if _can_wait(row, checks, now_dt, store):
            continue
        miss = row.get("missing") if isinstance(row.get("missing"), list) else []
        miss = [str(word) for word in miss if str(word).strip()]
        if miss:
            lines.append(_cut("Question %s is not fully explained: %s. Run: board set %s ..."
                              % (row["id"], ", ".join(miss), row["id"])))
            listed.add(row["id"])
    for row in waiting:
        if row["id"] in listed or _can_wait(row, checks, now_dt, store):
            continue
        age = _minutes(_newest(_stamp_at(checks, row["id"]), _row_time(row, store)), now_dt)
        if age is not None and age > hours * 60:
            shown = int(hours) if hours == int(hours) else ("%g" % hours)
            lines.append(_cut("Question %s is not confirmed for %s hours. Run: board ok %s"
                              % (row["id"], shown, row["id"])))
    answered = sorted([d for d in decisions if d.get("state") == "answered"],
                      key=lambda d: str((d.get("answer") or {}).get("at") or ""))
    for row in answered:
        answer = row.get("answer") if isinstance(row.get("answer"), dict) else {}
        suffix = (" (%s)" % _cut(answer.get("words"), 50)) if answer.get("words") else ""
        lines.append(_cut("Answer %s is not carried out%s. Run: board done %s"
                          % (row["id"], suffix, row["id"])))
    for part in _moved_parts(parts, sources, checks):
        lines.append(_cut("Part %s (%s) has newer facts. Check it, then: board ok %s"
                          % (part["id"], part.get("name") or part["id"], part["id"])))
    if len(lines) > 10:
        lines = lines[:9] + ["... and %d more." % (len(lines) - 9)]
    if not lines:
        lines = ["Nothing is due."]
        writable = True
        try:
            writable = bool(store.writable())
        except Exception:
            pass
        if writable:
            stamp(project, ["*"], now, by)
        else:
            try: from . import inbox; inbox.put(project.id, project.repo, "ok", {"id": "*", "now": now}, by)
            except Exception: stamp(project, ["*"], now, by)
    return lines
