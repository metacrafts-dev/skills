"""Which sources run in a refresh, with which settings, and what they answered (guides/design.md, section 5)."""
import importlib, importlib.util, json, os, queue, signal, subprocess, sys, threading, time
from datetime import datetime, timezone
from . import project as P

ADAPTER_TIMEOUT, MAX_WORKERS = 25, 4
BOARD_FIELDS = ("mainRef", "readRefs", "denyPaths", "limits")


def _when(text):
    if not isinstance(text, str): return None
    try: moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError: return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def adapters():
    """Every adapter module of the folder that can detect and collect."""
    folder = os.path.join(os.path.dirname(os.path.realpath(__file__)), "adapters")
    out = []
    try: names = sorted(os.listdir(folder))
    except OSError: return out
    for filename in names:
        if not filename.endswith(".py") or filename.startswith("_"): continue
        try: mod = importlib.import_module("engine.adapters." + filename[:-3])
        except Exception: continue
        if hasattr(mod, "collect") and hasattr(mod, "detect"): out.append(mod)
    return out


def _name(mod):
    raw = str(getattr(mod, "NAME", None) or getattr(mod, "__name__", "adapter").rsplit(".", 1)[-1] or "adapter")
    return "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in raw) or "adapter"


def _source_path(found, name): return os.path.join(found.state_dir, "sources", name + ".json")


def _read_source(found, name):
    data = P.read_json(_source_path(found, name), None)
    if not isinstance(data, dict): return None
    facts = data.get("facts")
    note = data.get("note") if isinstance(data.get("note"), str) else ""
    return {"facts": facts if isinstance(facts, dict) else {}, "at": data.get("at"), "ok": data.get("ok") is not False, "note": note}


def _write_source(found, name, data):
    path = _source_path(found, name)
    if P.read_json(path, None) != data: P.write_json(path, data)


def _drop_source(found, name):
    try: os.unlink(_source_path(found, name))
    except OSError: pass


def forget(found, name):
    """Drop the saved answer of one source so the next refresh asks it again."""
    _drop_source(found, name)


def settings(board, raw, name, parts):
    """What an adapter gets: the fields of board.json it reads, its own settings, and for github the record's parts."""
    out = {key: board[key] for key in BOARD_FIELDS if key in board}
    out.update(raw)
    if name == "github": out["parts"] = parts
    return out


def _plan(found, board, parts, force, now_text):
    """The adapters of this project, and those that are due."""
    cfg = board.get("adapters") if isinstance(board.get("adapters"), dict) else {}
    now_dt = _when(now_text) or datetime.now(timezone.utc)
    entries, tasks = [], []
    for mod in adapters():
        name = _name(mod)
        raw = cfg.get(name) if isinstance(cfg.get(name), dict) else {}
        explicit = bool(raw["on"]) if "on" in raw and raw["on"] is not None else None
        old = _read_source(found, name)
        if explicit is False:
            _drop_source(found, name); continue
        try: every = float(getattr(mod, "EVERY", 600))
        except (TypeError, ValueError): every = 600
        at = _when(old.get("at")) if old else None
        due = bool(force or old is None or at is None or (now_dt - at).total_seconds() >= every)
        entry = {"name": name, "mod": mod, "settings": settings(board, raw, name, parts), "explicit": explicit, "old": old}
        entries.append(entry)
        if due: tasks.append(entry)
    return entries, tasks


def _board_path():
    return os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "board")


def _kill(proc):
    """Kill a process and every child in its process group."""
    if proc is None: return
    try: os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except OSError:
        try: proc.kill()
        except OSError: pass
    try: proc.wait(timeout=1)
    except Exception: pass


def _inline(found, task):
    mod = task["mod"]
    try:
        if task["explicit"] is None and not bool(mod.detect(found, task["settings"])):
            return {"active": False}
        before = task["old"].get("facts") if task["old"] else None
        facts = mod.collect(found, task["settings"], before)
        if not isinstance(facts, dict): raise ValueError("facts must be a dict")
        return {"active": True, "facts": facts}
    except BaseException as exc:
        return {"error": str(exc) or exc.__class__.__name__}


def _subprocess(found, task, deadline, slot):
    remaining = deadline - time.monotonic()
    if remaining <= 0: return {"error": "out of time"}
    limit = min(float(ADAPTER_TIMEOUT), remaining)
    payload = dict(task["settings"])
    payload["_adapter_protocol"] = 1
    payload["_before"] = task["old"].get("facts") if task["old"] else None
    payload["_detect"] = task["explicit"] is None
    path = getattr(task["mod"], "__file__", None)
    if path: payload["_module_path"] = path
    cwd = found.repo if found.repo and os.path.isdir(found.repo) else found.common
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.Popen([sys.executable, _board_path(), "_adapter", task["name"]],
                                cwd=cwd or None, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=env, start_new_session=True)
    except OSError as exc:
        return {"error": str(exc)}
    slot["proc"] = proc
    try:
        out, err = proc.communicate(json.dumps(payload), timeout=max(0.05, limit))
    except subprocess.TimeoutExpired:
        _kill(proc)
        timed = remaining >= float(ADAPTER_TIMEOUT)
        return {"error": ("timed out after %s s" % ADAPTER_TIMEOUT) if timed else "out of time"}
    except Exception as exc:
        _kill(proc)
        return {"error": str(exc) or exc.__class__.__name__}
    if not out or not out.strip():
        return {"error": (err or "").strip().splitlines()[-1][:300] if (err or "").strip() else "adapter gave no answer"}
    try:
        result = json.loads(out)
    except ValueError:
        return {"error": "adapter gave invalid JSON"}
    if not isinstance(result, dict): return {"error": "adapter gave no object"}
    if "error" in result: return {"error": str(result.get("error"))}
    if result.get("active") is False: return {"active": False}
    facts = result.get("facts")
    if not isinstance(facts, dict): return {"error": "facts must be a dict"}
    return {"active": True, "facts": facts}


def _run_tasks(found, tasks, deadline):
    """Run the due adapters in their own processes, a few at a time; each is killed at 25 s or the deadline."""
    results, pending, active, inbox = {}, list(tasks), [], queue.Queue()
    def work(task, slot):
        if getattr(task["mod"], "__file__", None):
            payload = _subprocess(found, task, deadline, slot)
        else:
            payload = _inline(found, task)
        inbox.put((task["name"], payload))
    while pending or active:
        moment = time.monotonic()
        while pending and len(active) < MAX_WORKERS and moment < deadline:
            task = pending.pop(0)
            task["start"] = moment
            task["slot"] = {}
            task["thread"] = threading.Thread(target=work, args=(task, task["slot"]), daemon=True)
            task["thread"].start()
            active.append(task)
        while True:
            try: name, payload = inbox.get_nowait()
            except queue.Empty: break
            if name not in results: results[name] = payload
        moment = time.monotonic()
        for task in list(active):
            name = task["name"]
            if name in results:
                # kill children that might still live in the process group
                proc = task["slot"].get("proc")
                if proc is not None and proc.poll() is not None:
                    try: os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    except OSError: pass
                active.remove(task); continue
            if moment >= min(task["start"] + ADAPTER_TIMEOUT, deadline):
                timed = moment - task["start"] >= ADAPTER_TIMEOUT
                results[name] = {"error": ("timed out after %s s" % ADAPTER_TIMEOUT) if timed else "out of time"}
                _kill(task["slot"].get("proc"))
                active.remove(task)
        if not active and pending and time.monotonic() >= deadline:
            for task in pending: results[task["name"]] = {"error": "out of time"}
            pending = []; break
        if active or (pending and time.monotonic() < deadline): time.sleep(0.02)
    return results


def collect(found, board, parts, force, now_text, deadline):
    """{name: {"facts", "at", "ok", "note"}} for every source that is on; a source that fails keeps its last good facts."""
    entries, tasks = _plan(found, board, parts, force, now_text)
    finished = _run_tasks(found, tasks, deadline)
    active = {}
    task_names = {task["name"] for task in tasks}
    for entry in entries:
        name, old = entry["name"], entry["old"]
        if name in task_names:
            result = finished.get(name, {"error": "no answer"})
            if result.get("active") is False:
                _drop_source(found, name); continue
            if "error" in result:
                source = {"facts": old.get("facts") if old else {}, "at": old.get("at") if old else None,
                          "ok": False, "note": result["error"]}
            else:
                source = {"facts": result["facts"], "at": now_text, "ok": True, "note": ""}
            _write_source(found, name, source)
            active[name] = dict(source, _fresh=True) if source.get("ok", True) else source
            continue
        else:
            if old is None: continue
            source = old
        active[name] = source
    return active
