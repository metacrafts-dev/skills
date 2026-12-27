"""Filing inbox requests one by one, keeping a request until its operation succeeds."""
import hashlib, inspect, json, os, time
from datetime import datetime, timedelta, timezone
from . import project as P

RETRY_SECONDS, SLOW_SECONDS, SLOW_AFTER = 120, 30 * 60, 10

def _take(project_id):
    from . import inbox
    if hasattr(inbox, "take"):
        return list(inbox.take(project_id) or [])
    return [dict(data, _fallback_name=name) for name, data in inbox.entries(project_id)]

def _entry_name(entry):
    for key in ("_fallback_name", "_name", "name"):
        if isinstance(entry.get(key), str) and entry.get(key):
            return entry[key]
    return None

def _finish(project_id, entry):
    from . import inbox
    if hasattr(inbox, "finish"):
        return inbox.finish(entry)
    return inbox.forget(project_id, _entry_name(entry))

def _reject(project_id, entry, why):
    from . import inbox
    try:
        params = list(inspect.signature(inbox.reject).parameters)
    except (TypeError, ValueError):
        params = ["entry", "why"]
    if params and params[0] == "entry":
        return inbox.reject(entry, why)
    return inbox.reject(project_id, _entry_name(entry), entry, why)

def _key(entry):
    name = _entry_name(entry)
    if name:
        return name
    if "project" in entry and isinstance(entry.get("id"), str):
        return entry["id"]
    raw = json.dumps(entry, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

def _now_text():
    return P.now()

def _parse(text):
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)

def _load(path):
    data = P.read_json(path, None)
    if not isinstance(data, dict):
        return {}
    out = {}
    for key, value in data.items():
        if isinstance(value, int) and not isinstance(value, bool):
            out[str(key)] = {"n": value, "next": None}
        elif isinstance(value, dict):
            n = value.get("n") if isinstance(value.get("n"), int) and not isinstance(value.get("n"), bool) else 0
            out[str(key)] = {"n": max(0, n), "next": value.get("next") if isinstance(value.get("next"), str) else None}
    return out

def _save(path, tries):
    try:
        if tries: P.write_json(path, tries)
        elif os.path.exists(path): os.unlink(path)
    except OSError: pass

def _refusal(exc):
    return isinstance(exc, ValueError) or exc.__class__.__name__ == "UsageError"

def _due(tries, key):
    state = tries.get(key)
    if not isinstance(state, dict) or not state.get("next"):
        return True
    now, moment = _parse(_now_text()), _parse(state.get("next"))
    if now is None or moment is None:
        return True
    ahead = (moment - now).total_seconds()
    return not 0 < ahead <= SLOW_SECONDS  # further ahead than the longest wait: the clock jumped

def _retry(tries, key):
    old = tries.get(key) if isinstance(tries.get(key), dict) else {}
    count = int(old.get("n") or 0) + 1
    moment = _parse(_now_text()) or datetime.now(timezone.utc)
    wait = SLOW_SECONDS if count >= SLOW_AFTER else RETRY_SECONDS
    tries[key] = {"n": count, "next": (moment + timedelta(seconds=wait)).isoformat(timespec="seconds")}
    return count

def _failure(project_id, tries, entry, exc, problems):
    why = str(exc) or exc.__class__.__name__
    key = _key(entry)
    if _refusal(exc):
        try:
            _reject(project_id, entry, why)
        except Exception:
            pass
        tries.pop(key, None)
        problems.append(why)
        return False
    _retry(tries, key)
    return True

def _registered(found):
    return os.path.isfile(os.path.join(found.home, "projects", found.id + ".json"))

def _has_marker(found):
    from . import store as store_mod
    try:
        return bool(store_mod.Store(found).head())
    except Exception:
        return False

def _setup_done(found, path):
    from . import setup
    if not (_registered(found) and _has_marker(found)):
        setup.run(path)
        found = P.find(path) or found
    if not (_registered(found) and _has_marker(found)):
        raise RuntimeError("the setup did not finish: the registration or the record branch is missing")
    return found

def apply(found, by, deadline=None):
    """File every waiting request of this project; return the reasons of the ones refused for good."""
    from . import cli
    try:
        from . import inbox
        inbox.prune(found.id)  # refused requests older than 30 days go for good
    except Exception:
        pass
    problems = []
    tries_path = os.path.join(found.state_dir, "inbox-tries.json")
    tries = _load(tries_path)
    try:
        entries = _take(found.id)
    except Exception:
        return problems
    for entry in entries:
        if deadline is not None and time.monotonic() >= deadline:
            break
        op = entry.get("op")
        args = entry.get("args") if isinstance(entry.get("args"), dict) else {}
        key = _key(entry)
        if not _due(tries, key):
            continue
        try:
            if op == "setup":
                path = args.get("path") or args.get("repo") or entry.get("repo")
                if not path:
                    raise ValueError("the request names no folder")
                _setup_done(found, path)
            else:
                call = dict(entry)
                if not call.get("by"):
                    call["by"] = by
                cli.apply(found, call)
        except Exception as exc:
            _failure(found.id, tries, entry, exc, problems)
            continue
        try:
            _finish(found.id, entry)
        except Exception:
            pass
        tries.pop(key, None)
    _save(tries_path, tries)
    return problems

def _valid_setup(repo):
    if not isinstance(repo, str) or not repo.strip() or repo.rstrip("/") in ("", "/"):
        return None
    try:
        info = os.stat(repo)
    except OSError:
        return None
    if not os.path.isdir(repo) or info.st_uid != os.geteuid():
        return None
    return P.find(repo)

def _write_state(pid):
    pending, rows = status(pid)
    if not pending and not rows:
        return
    path = os.path.join(P.paths()["home"], "state", pid, "sync.json")
    data = P.read_json(path, None)
    data = dict(data) if isinstance(data, dict) else {"at": _now_text(), "ok": True}
    data["pending"], data["quarantined"] = pending, rows
    try:
        P.write_json(path, data)
    except OSError:
        pass

def setup_requests(registered):
    """Run valid unregistered setup requests; keep them until registration and branch exist."""
    from . import inbox, setup
    results = []
    try:
        ids = inbox.ids()
    except Exception:
        return results
    home = P.paths()["home"]
    for pid in ids:
        if pid in registered:
            continue
        tries_path = os.path.join(home, "state", pid, "inbox-tries.json")
        tries = _load(tries_path)
        try:
            entries = _take(pid)
        except Exception:
            continue
        for entry in entries:
            if entry.get("op") != "setup":
                continue
            args = entry.get("args") if isinstance(entry.get("args"), dict) else {}
            repo = args.get("repo") or args.get("path") or entry.get("repo")
            found = _valid_setup(repo)
            key = _key(entry)
            if found is None:
                try:
                    _reject(pid, entry, "the request names no git repository owned by this user")
                except Exception:
                    pass
                tries.pop(key, None)
                results.append({"id": pid, "ok": False, "note": "not a repository"})
                continue
            if not _due(tries, key):
                continue
            if _registered(found) and _has_marker(found):
                try:
                    _finish(pid, entry)
                except Exception:
                    pass
                tries.pop(key, None)
                registered.add(found.id)
                continue
            try:
                found = _setup_done(found, repo) if _registered(found) else _run_setup(found, setup, repo)
                registered.add(found.id)
            except Exception as exc:
                why = str(exc) or exc.__class__.__name__
                if _refusal(exc):
                    try:
                        _reject(pid, entry, why)
                    except Exception:
                        pass
                    tries.pop(key, None)
                else:
                    _retry(tries, key)
                results.append({"id": pid, "ok": False, "note": why})
                continue
            try:
                _finish(pid, entry)
            except Exception:
                pass
            tries.pop(key, None)
            results.append({"id": found.id, "ok": True, "setup": repo})
        _save(tries_path, tries)
        _write_state(pid)
    return results

def _run_setup(found, setup, repo):
    setup.run(repo)
    found = P.find(repo) or found
    if not (_registered(found) and _has_marker(found)):
        raise RuntimeError("the setup did not finish: the registration or the record branch is missing")
    return found

def status(project_id):
    """(waiting count, quarantined rows) for sync.json and the page risks."""
    try:
        count = len(_take(project_id))
    except Exception:
        count = 0
    rows = []
    try:
        folder = os.path.join(P.paths()["inbox"], project_id, "bad")
        names = sorted(os.listdir(folder))
    except Exception:
        names = []
    for name in names:
        if not name.endswith(".json") or name.startswith("."):
            continue
        path = os.path.join(P.paths()["inbox"], project_id, "bad", name)
        data = P.read_json(path, None)
        data = data if isinstance(data, dict) else {}
        try:
            stamp = datetime.fromtimestamp(os.stat(path).st_mtime).astimezone().replace(microsecond=0).isoformat()
        except OSError:
            stamp = None
        rows.append({"id": data.get("id") or name, "op": data.get("op"), "why": data.get("why") or "",
                     "at": data.get("rejectedAt") or stamp})
    return count, rows
