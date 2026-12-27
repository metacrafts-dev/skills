"""Checks that need attention, and stamps of what was looked at."""
import difflib
import json
import os
from datetime import datetime, timezone
from . import items, project as project_mod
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
    data = project_mod.read_json(os.path.join(project.state_dir, "checks.json"), {})
    if not isinstance(data, dict):
        data = {}
    for key in ("items", "checks"):
        if isinstance(data.get(key), dict):
            merged = dict(data); merged.update(data[key]); data = merged
    return data
def stamp(project, ids, now, by):
    data = load_checks(project)
    for item_id in ids or []:
        if isinstance(item_id, str) and item_id:
            data[item_id] = {"at": now, "by": by}
    data["_checked"] = now
    project_mod.write_json(os.path.join(project.state_dir, "checks.json"), data)
def _parse(text):
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
def _age_minutes(text, now):
    moment = _parse(text)
    if not moment or not now:
        return None
    return (now - moment).total_seconds() / 60.0
def _cut(text, limit=240):
    flat = " ".join(str(text if text is not None else "").split())
    return flat if len(flat) <= limit else flat[:limit - 4].rstrip() + "..."
def _timer_lines():
    try:
        from . import timer
        state = timer.state()
    except Exception:
        try:
            active = project_mod.run("systemctl", ["is-active", "project-board.timer"]).strip() == "active"
        except Exception:
            active = False
        return [] if active else ["The timer is stopped."]
    if isinstance(state, dict) and not state.get("active"):
        return ["The timer is stopped."]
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
def _moved_parts(parts, sources, sync_data):
    branch_times = _branch_times(sources)
    moved = []
    seen = set()
    moved_ids = set()
    since = None
    if isinstance(sync_data, dict):
        behind = sync_data.get("recordBehind")
        if isinstance(behind, dict):
            since = behind.get("since")
        elif isinstance(behind, str):
            since = behind
        raw_moved = sync_data.get("movedParts") or sync_data.get("moved")
        if isinstance(raw_moved, list):
            for entry in raw_moved:
                if isinstance(entry, dict):
                    moved_ids.add(str(entry.get("part") or entry.get("id") or ""))
                elif isinstance(entry, str):
                    moved_ids.add(entry)
    since_dt = _parse(since)
    def add(part):
        pid = part.get("id")
        if pid and pid not in seen:
            seen.add(pid)
            moved.append(part)
    for part in parts:
        pid = part.get("id")
        if not pid:
            continue
        at_dt = _parse(part.get("at"))
        if pid in moved_ids:
            add(part)
            continue
        if since_dt and (at_dt is None or at_dt < since_dt):
            add(part)
            continue
        for name in part.get("branches") or []:
            text = branch_times.get(str(name))
            moment = _parse(text)
            if moment and (at_dt is None or moment > at_dt):
                add(part)
                break
    return moved
def run(project, store, now=None, by=None):
    now = now or project_mod.now()
    by = by or project_mod.tool()
    now_dt = _parse(now)
    lines = []
    lines.extend(_timer_lines())
    sync_data, sources = _state_facts(project)
    newest = _newest_fact_time(sync_data, sources)
    if newest is None or (_age_minutes(newest, now_dt) or 0) > 10:
        lines.append("Facts are older than 10 minutes.")
    decisions = [v for v in snapshot(store, "decisions/").values() if isinstance(v, dict) and v.get("id")]
    parts = [v for v in snapshot(store, "parts/").values() if isinstance(v, dict) and v.get("id")]
    board = store.read("board.json")
    limits = board.get("limits") if isinstance(board, dict) and isinstance(board.get("limits"), dict) else {}
    try:
        hours = float(limits.get("questionHours", 24))
    except (TypeError, ValueError):
        hours = 24.0
    checks = load_checks(project)
    waiting = sorted([d for d in decisions if d.get("state") == "waiting"], key=lambda d: str(d.get("asked") or ""))
    listed = set()
    for row in waiting:
        miss = row.get("missing") if isinstance(row.get("missing"), list) else []
        miss = [str(word) for word in miss if str(word).strip()]
        if miss:
            lines.append(_cut("Question %s is not fully explained: %s. Run: board set %s ..."
                              % (row["id"], ", ".join(miss), row["id"])))
            listed.add(row["id"])
    for row in waiting:
        if row["id"] in listed:
            continue
        entry = checks.get(row["id"])
        last = entry.get("at") if isinstance(entry, dict) else entry
        last = last or row.get("asked")
        age = _age_minutes(last, now_dt)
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
    for part in _moved_parts(parts, sources, sync_data):
        lines.append(_cut("Part %s (%s) has newer facts. Check it, then: board ok %s"
                          % (part["id"], part.get("name") or part["id"], part["id"])))
    if len(lines) > 10:
        lines = lines[:9] + ["... and %d more." % (len(lines) - 9)]
    if not lines:
        lines = ["Nothing is due."]
        ids = [d["id"] for d in waiting] + [p["id"] for p in parts]
        writable = True
        try:
            writable = bool(store.writable())
        except Exception:
            pass
        if writable:
            stamp(project, ids, now, by)
        else:
            try:
                from . import inbox
                inbox.put(project.id, project.repo, "ok", {"ids": ids, "now": now}, by)
            except Exception:
                stamp(project, ids, now, by)
    return lines
