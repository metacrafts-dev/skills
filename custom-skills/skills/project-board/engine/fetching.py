"""The fetch of the git source: its own step of the refresh, before the adapters, at most 60 s
(guides/design.md, section 5). A failed or timed-out fetch marks the source "remote" as failed (20 s are
its limit while the project has no page) and the next tries wait 5 minutes, 30 minutes, 2 hours, then every 6 hours, until one works. git keeps its
default unpack limits; no repository filter or hook runs here, and no inherited GIT_* is kept."""
import datetime, os, shutil, signal, subprocess, time

from . import clock, gitrun, project as pj

FETCH_SECONDS = 60
FIRST_FETCH_SECONDS = 20             # while there is no page: it must not wait long for a hung remote
FETCH_EVERY = 300                    # a successful fetch is repeated after five minutes
BACKOFF = (300, 1800, 7200, 21600)   # 5 min, 30 min, 2 h, then every 6 h
HEADS = "refs/project-board/heads/*"
FAILED_TEXT = "Branches on the remote could not be read since %s"
JSON_NAME = "fetch.json"
STATE_NAME = "fetch-state.json"


def _state_dir(project):
    folder = getattr(project, "state_dir", None) or os.path.join(
        pj.paths()["home"], "state", getattr(project, "id", "unknown"))
    os.makedirs(folder, mode=0o700, exist_ok=True)
    return folder


def json_path(project):
    return os.path.join(_state_dir(project), JSON_NAME)


def state_path(project):
    return os.path.join(_state_dir(project), STATE_NAME)


def stamp_path(project):
    return os.path.join(_state_dir(project), ".git-fetch-at")


def _read(path):
    data = pj.read_json(path, None)
    return data if isinstance(data, dict) else {}


def _answer(project, ok, note, at, write=True):
    result = {"ok": bool(ok), "note": str(note or ""), "at": str(at or pj.now())}
    if write:
        pj.write_json(json_path(project), result)
    return result


def _kept(project):
    """The last answer written to fetch.json, as the run's own return value."""
    data = _read(json_path(project))
    return {key: data.get(key) for key in ("ok", "note", "at")}


def _waiting(now_text, stamp):
    """True while the next try lies ahead; further ahead than the longest wait means the clock jumped."""
    try:
        ahead = (datetime.datetime.fromisoformat(stamp) - datetime.datetime.fromisoformat(now_text)).total_seconds()
    except (TypeError, ValueError):
        return False
    return 0 < ahead <= BACKOFF[-1]


def _stamp_text(project):
    try:
        with open(stamp_path(project), "r", encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return None


def _mark(project):
    try:
        with open(stamp_path(project), "w", encoding="utf-8") as handle:
            handle.write(pj.now())
    except OSError:
        pass


def _remote(project):
    names = pj.git(project, "remote", check=False).split()
    if not names:
        return None
    return "origin" if "origin" in names else sorted(names)[0]


def _cwd(project):
    return project.repo if project.repo and os.path.isdir(project.repo) else (project.common or project.repo or ".")


def _tmp_names(common):
    """The temporary names a fetch may leave: objects/pack/tmp_* and objects/incoming-*, objects/tmp_objdir-*."""
    objects = os.path.join(common, "objects")
    found = []
    for folder, prefix in ((os.path.join(objects, "pack"), "tmp_"), (objects, "incoming-"), (objects, "tmp_objdir-")):
        try:
            found += [os.path.join(folder, name) for name in sorted(os.listdir(folder)) if name.startswith(prefix)]
        except OSError:
            continue
    return sorted(set(found))


def _open_paths():
    """Every path a process of this computer holds open, read from /proc/*/fd."""
    out = set()
    try:
        names = os.listdir("/proc")
    except OSError:
        return out
    for name in names:
        if not name.isdigit():
            continue
        folder = "/proc/%s/fd" % name
        try:
            fds = os.listdir(folder)
        except OSError:
            continue
        for fd in fds:
            try:
                out.add(os.path.normpath(os.readlink(os.path.join(folder, fd))))
            except OSError:
                continue
    return out


def _last_written_before(path, ended):
    """Was this name last written before our fetch ended? A later write belongs to someone else."""
    try:
        newest = os.lstat(path).st_mtime
    except OSError:
        return False
    if os.path.isdir(path) and not os.path.islink(path):
        try:
            for name in os.listdir(path):
                try:
                    newest = max(newest, os.lstat(os.path.join(path, name)).st_mtime)
                except OSError:
                    continue
        except OSError:
            return False
    return newest <= ended


def _remove(path):
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            os.unlink(path)
    except OSError:
        pass


def _sweep(common, before, ended):
    """After our own fetch failed or was killed, delete only the temporary names that are new since
    the snapshot taken before it, were last written before it ended, and are open in no process."""
    if not common or not os.path.isdir(common):
        return
    opens, known = _open_paths(), set(before)
    for path in _tmp_names(common):
        if path in known or not _last_written_before(path, ended):
            continue
        if any(target == path or target.startswith(path + os.sep) for target in opens):
            continue
        _remove(path)


def _stop(proc, graceful=True):
    """A timed-out fetch ends: SIGTERM to its process group, three seconds, then SIGKILL to the group.
    A run that is only out of budget ends without the three seconds."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        pass
    try:
        proc.wait(timeout=3 if graceful else 0.2)
    except Exception:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        proc.wait(timeout=5)
    except Exception:
        pass
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        try:
            if stream is not None:
                stream.close()
        except (OSError, ValueError):
            pass


def _start(project, remote, limit):
    cwd = _cwd(project)
    command = ["git", "-C", cwd] + list(gitrun.GIT_SAFE) + [
        "fetch", "--no-write-fetch-head", "--no-tags", "--no-recurse-submodules", "--refmap=", "--prune",
        remote, "+refs/heads/*:" + HEADS]
    return subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=gitrun.clean_env(), start_new_session=True)


def _why(text):
    from . import safe
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    line = " ".join(str(text or "").split())
    return safe.no_login(line)[:200]


def _fail(project, state, why, now_text, before, ended):
    """One failure more: the temporary names of this fetch are swept, the source is marked failed
    and the next try waits 5 minutes, 30 minutes, 2 hours, then every 6 hours."""
    _sweep(project.common or _cwd(project), before, ended)
    failures = int(state.get("failures") or 0) + 1
    since = state.get("since") if isinstance(state.get("since"), str) and state.get("since") else now_text
    delay = BACKOFF[min(failures - 1, len(BACKOFF) - 1)]
    try:
        wait_until = (datetime.datetime.fromisoformat(now_text)
                      + datetime.timedelta(seconds=delay)).isoformat(timespec="seconds")
    except ValueError:
        wait_until = now_text
    data = {"failures": failures, "since": since, "next": wait_until, "why": _why(why), "at": now_text}
    pj.write_json(state_path(project), data)
    return _answer(project, False, FAILED_TEXT % since, now_text)


def run(project, settings, seconds):
    """Fetch the remote's branches for the git adapter, write <state dir>/fetch.json and return
    {ok, note, at}. `seconds` bounds this step; the fetch itself may take FETCH_SECONDS."""
    now = pj.now()
    remote = _remote(project)
    if not remote:
        return _answer(project, True, "", now)
    state = _read(state_path(project))
    if state.get("failures") and _waiting(now, state.get("next")):
        return _answer(project, False, FAILED_TEXT % state.get("since"), state.get("at") or now)
    if not state.get("failures") and clock.age(_stamp_text(project), now) < FETCH_EVERY:
        if os.path.exists(json_path(project)):
            values = _kept(project)
            return _answer(project, values.get("ok") is not False, values.get("note"),
                           values.get("at") or now, write=False)
        return _answer(project, True, "", now)
    own = float(FETCH_SECONDS)
    if not os.path.isfile(os.path.join(project.site_dir, "data", "meta.js")):
        own = min(own, float(FIRST_FETCH_SECONDS))
    try:
        limit = min(own, max(0.05, float(seconds)))
    except (TypeError, ValueError):
        limit = own
    before = _tmp_names(project.common or _cwd(project))
    try:
        proc = _start(project, remote, limit)
    except OSError as exc:
        return _fail(project, state, str(exc), now, before, time.time())
    try:
        _out, err = proc.communicate(timeout=limit)
        code, ended = proc.returncode, time.time()
    except subprocess.TimeoutExpired:
        _stop(proc, graceful=limit >= own)
        if limit < own:
            # out of budget, not a fetch failure: the next refresh tries again
            _sweep(project.common or _cwd(project), before, time.time())
            if os.path.exists(json_path(project)):
                values = _kept(project)
                return _answer(project, values.get("ok") is not False, values.get("note"),
                               values.get("at") or now, write=False)
            return _answer(project, True, "", pj.now(), write=False)
        return _fail(project, state, "the fetch did not finish in %d s" % own, pj.now(), before, time.time())
    if code == 0:
        pj.write_json(state_path(project), {"failures": 0, "since": None, "next": None, "why": None, "at": pj.now()})
        _mark(project)
        return _answer(project, True, "", pj.now())
    return _fail(project, state, err, now, before, ended)
