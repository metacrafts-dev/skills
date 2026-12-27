"""Filing inbox requests one by one, keeping a request until its operation succeeds."""
import hashlib, inspect, json, os, stat, time
from . import project as P

MAX_TRIES = 5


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


def _load(path):
    data = P.read_json(path, None)
    if not isinstance(data, dict):
        return {}
    return {str(key): int(value) for key, value in data.items() if isinstance(value, int) and not isinstance(value, bool)}


def _save(path, tries):
    try:
        if tries:
            P.write_json(path, tries)
        elif os.path.exists(path):
            os.unlink(path)
    except OSError:
        pass


def _refusal(exc):
    return isinstance(exc, ValueError) or exc.__class__.__name__ == "UsageError"


def _failure(project_id, tries, entry, exc, problems):
    why = str(exc) or exc.__class__.__name__
    key = _key(entry)
    count = tries.get(key, 0) + 1
    if _refusal(exc) or count >= MAX_TRIES:
        try:
            _reject(project_id, entry, why)
        except Exception:
            pass
        tries.pop(key, None)
        problems.append(why)
        return False
    tries[key] = count
    return True


def _registered(found):
    path = os.path.join(found.home, "projects", found.id + ".json")
    return os.path.isfile(path)


def apply(found, by, deadline=None):
    """File every waiting request of this project; return the reasons of the ones refused for good."""
    from . import cli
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
        try:
            if op == "setup":
                if _registered(found):
                    pass  # this project is already set up: the request is finished without setup
                else:
                    path = args.get("path") or args.get("repo") or entry.get("repo")
                    if not path:
                        raise ValueError("the request names no folder")
                    from . import setup
                    setup.run(path)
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


def setup_requests(registered):
    """Run valid unregistered setup requests; return result rows. Requests stay until done, or are rejected."""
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
            if found is not None and found.id in registered:
                try:
                    _finish(pid, entry)
                except Exception:
                    pass
                tries.pop(key, None)
                continue
            if found is None:
                try:
                    _reject(pid, entry, "the request names no git repository owned by this user")
                except Exception:
                    pass
                tries.pop(key, None)
                results.append({"id": pid, "ok": False, "note": "not a repository"})
                continue
            try:
                setup.run(repo)
                registered.add(found.id)
            except Exception as exc:
                why = str(exc) or exc.__class__.__name__
                if _refusal(exc):
                    try:
                        _reject(pid, entry, why)
                    except Exception:
                        pass
                elif tries.get(key, 0) + 1 >= MAX_TRIES:
                    try:
                        _reject(pid, entry, why)
                    except Exception:
                        pass
                    tries.pop(key, None)
                else:
                    tries[key] = tries.get(key, 0) + 1
                results.append({"id": pid, "ok": False, "note": why})
                continue
            try:
                _finish(pid, entry)
            except Exception:
                pass
            tries.pop(key, None)
            results.append({"id": found.id, "ok": True, "setup": repo})
        _save(tries_path, tries)
    return results
