"""Set up a project: record branch, registration, link, timer and first refresh."""
import fcntl, os, re, shutil, time
from . import VERSION, project as P, safe, setup_extra, vtuple

LIMITS = {"recordBehindMinutes": 60, "questionHours": 24, "silentMinutes": 20}
BUSY = set()  # the projects whose setup runs in this process right now


def sweep_staging(home=None):
    """Staging folders (.new-*) that an interrupted setup left behind go after an hour."""
    parent = os.path.join(home or P.paths()["home"], "engine")
    try: names = os.listdir(parent)
    except OSError: return 0
    cutoff = time.time() - 3600
    gone = 0
    for name in names:
        path = os.path.join(parent, name)
        try:
            if name.startswith(".new-") and os.stat(path).st_mtime < cutoff:
                shutil.rmtree(path, ignore_errors=True)
                gone += 1
        except OSError:
            continue
    return gone

def _root():
    return os.path.dirname(os.path.dirname(os.path.realpath(__file__)))

def _version(root):
    for rel in ("engine/__init__.py", "engine/VERSION", "VERSION"):
        try:
            with open(os.path.join(root, rel), "r", encoding="utf-8") as handle:
                text = handle.read()
        except OSError:
            continue
        if rel.endswith("__init__.py"):
            found = re.search(r"VERSION\s*=\s*[\"']([^\"']+)[\"']", text)
            if found:
                return found.group(1)
        elif text.split(): return text.split()[0].lstrip("v")
    return None

def _by():
    try:
        return P.tool()
    except Exception:
        return "terminal"

def _sandbox(found, cwd):
    from . import inbox, timer
    inbox.put(found.id, found.repo, "setup", {"path": cwd, "repo": found.repo, "cwd": cwd}, _by())
    lines = ["made: left a setup request for the next refresh"]
    try: state = timer.state()
    except Exception: state = {}
    if not isinstance(state, dict) or not state.get("active"):
        lines.append("needs you: no timer is running; run board setup outside the sandbox")
    return lines

def _default_main(found):
    remote = None
    names = P.git(found, "remote", check=False).split()
    if names:
        remote = "origin" if "origin" in names else sorted(names)[0]
    default = None
    if remote:
        out = P.git(found, "ls-remote", "--symref", remote, "HEAD", check=False, timeout=20)
        for line in out.splitlines():
            if line.startswith("ref: refs/heads/") and line.endswith("\tHEAD"):
                default = line.split()[1][len("refs/heads/"):]
                break
    if not default:
        current = P.git(found, "symbolic-ref", "--short", "HEAD", check=False).strip()
        if current and current != "HEAD":
            default = current
        elif P.git(found, "rev-parse", "--verify", "--quiet", "refs/heads/main", check=False):
            default = "main"
        else:
            heads = P.git(found, "for-each-ref", "--format=%(refname:short)", "refs/heads", check=False).split()
            default = heads[0] if heads else "main"
    best, best_ahead = default, 0
    for name in ("dev", "develop"):
        if not P.git(found, "rev-parse", "--verify", "--quiet", "refs/heads/" + name, check=False):
            continue
        count = P.git(found, "rev-list", "--count", "%s..%s" % (default, name), check=False).strip()
        try: ahead = int(count)
        except ValueError: ahead = 0
        if ahead > best_ahead:
            best, best_ahead = name, ahead
    return best

def _settings(found):
    return {
        "projectBoard": 1, "name": found.name, "mainRef": _default_main(found),
        "readRefs": [], "denyPaths": [], "adapters": {},
        "lanes": [{"id": "core", "name": "Core", "serial": True}],
        "limits": dict(LIMITS), "push": True,
    }

def _target_ok(root):
    if os.path.isfile(os.path.join(root, "files.json")):
        return setup_extra.verify(root)[0]
    if os.path.basename(os.path.dirname(os.path.realpath(root))) == "engine":
        return False
    return os.path.isfile(os.path.join(root, "engine", "cli.py")) and os.path.isfile(os.path.join(root, "board"))


def _link(found):
    paths = P.paths()
    root = _root()
    installed = setup_extra.resolve_install(root)
    source = os.path.join(installed, "board")
    folder = paths["bin"]
    os.makedirs(folder, exist_ok=True)
    link = os.path.join(folder, "board")
    target = None
    if os.path.islink(link):
        raw = os.readlink(link)
        target = raw if os.path.isabs(raw) else os.path.abspath(os.path.join(folder, raw))
        if not os.path.isfile(target):
            target = None
        elif os.path.realpath(target) == os.path.realpath(source):
            return "already there: the board link"
    elif not os.path.exists(link):
        target = None
    else:
        target = link
    if target is not None:
        theirs_root = os.path.dirname(os.path.realpath(target))
        if _target_ok(theirs_root):
            theirs = vtuple(_version(theirs_root))
            ours = vtuple(_version(root) or VERSION)
            if theirs and ours < theirs:
                return "already there: the board link"
    temp = os.path.join(folder, ".board-link-%d" % os.getpid())
    try:
        if os.path.lexists(temp): os.unlink(temp)
        os.symlink(source, temp)
        os.replace(temp, link)
    finally:
        if os.path.lexists(temp):
            try: os.unlink(temp)
            except OSError: pass
    return "made the board link"

def _timer_line():
    from . import timer
    result = timer.install()
    kind = None
    if result != "none":
        try:
            kind = timer.state().get("kind") or ("system" if os.geteuid() == 0 else "user")
        except Exception:
            kind = "system" if os.geteuid() == 0 else "user"
    path = os.path.join(P.paths()["home"], "engine.json")
    old = P.read_json(path, None)
    old = old if isinstance(old, dict) else {}
    other = old.get("path")
    if not (isinstance(other, str) and vtuple(_version(other)) > vtuple(VERSION)):
        installed = setup_extra.previous_good(P.paths()["home"]) or os.path.join(P.paths()["home"], "engine", VERSION)
        data = {"version": VERSION, "path": installed if os.path.isdir(installed) else _root(), "timer": kind,
                "source": _root()}
        if old.get("timer") is not None and kind is None:
            data["timer"] = old.get("timer")
        if old != data:
            P.write_json(path, data)
    if result == "none":
        return "needs you: no systemd timer on this computer; start a timer that runs board sync --all"
    if result.startswith(("made", "already there", "repaired", "needs you")):
        return result
    return "made the timer: %s" % result

def _board_section(text):
    """The ## Project board section of a rules file, whatever its wording; "" when there is none."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == "## Project board"), None)
    if start is None: return ""
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return "\n".join(lines[start:end])

def _note(found, cwd):
    root = found.repo if found.repo and os.path.isdir(found.repo) else cwd
    agents = os.path.join(root, "AGENTS.md")
    claude = os.path.join(root, "CLAUDE.md")
    target = claude if os.path.isfile(claude) else agents
    try:
        with open(os.path.join(_root(), "forms", "note.md"), "r", encoding="utf-8") as handle:
            note = handle.read().strip()
    except OSError:
        return []
    name = os.path.basename(target)
    try:
        with open(target, "r", encoding="utf-8") as handle:
            existing = handle.read()
    except OSError:
        existing = ""
    there = "already there: the note in %s" % name
    if note and note in existing:
        return [there]
    section = _board_section(existing)
    if note and section and ("board help" in section or "board ask" in section):
        return [there]  # an older wording of the note still tells the agent about the board
    return ["needs you: add this note to %s:\n\n%s" % (name, note)]

def busy(pid):
    """Is the setup of this project running in this process right now? Its own first refresh must not start it again."""
    return pid in BUSY


def run(cwd):
    """Set up the project in cwd; every line starts with made, already there or needs you."""
    found = P.find(cwd)
    if found is None:
        raise ValueError("This folder is in no git repository.")
    try: sweep_staging()
    except Exception: pass
    if found.id in BUSY:
        return ["already there: the board branch"]  # asked for twice in one process: the first run is still at work
    from . import store as store_mod
    store = store_mod.Store(found)
    try:
        writable = store.writable()
    except Exception:
        writable = False
    if not writable:
        return _sandbox(found, cwd)
    home = P.paths()["home"]
    try:
        os.makedirs(home, mode=0o700, exist_ok=True)
        try:
            os.chmod(home, 0o700)
        except OSError:
            pass
        fd = os.open(os.path.join(home, "setup.lock"), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        return _sandbox(found, cwd)
    lines, refresh = [], False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        BUSY.add(found.id)
        try: lines, refresh = _work(found, cwd)
        finally: BUSY.discard(found.id)
    finally:
        try: fcntl.flock(fd, fcntl.LOCK_UN)
        finally: os.close(fd)
    if refresh:
        lines = list(lines) + _first_refresh(found)
    return lines


def _first_refresh(found):
    """The first refresh starts only after setup released setup.lock."""
    from . import sync
    try:
        result = sync.sync(found, _by(), force=True)
        if isinstance(result, dict) and result.get("ok") is False:
            return ["needs you: the first refresh failed: %s" % (result.get("note") or "unknown reason")]
        return ["made the first refresh"]
    except Exception as exc:
        return ["needs you: the first refresh failed: %s" % exc]


def _work(found, cwd):
    from . import store as store_mod
    lines = []
    store = store_mod.Store(found)
    exchange = store.exchange()
    existed = bool(store.branch())  # the record may have come from the remote in this very exchange
    if existed:
        lines.append("already there: the board branch")
    elif exchange.startswith("local only: the remote cannot be reached"):
        return ["needs you: the remote cannot be reached; a second record would appear"], False
    elif exchange not in ("local only: there is no remote", "local only: there is no record yet"):
        why = safe.no_login(exchange)  # the remote was not read to the end: it may hold the record
        return ["needs you: no record was made, a second one could appear: %s" % why], False
    else:
        try:
            store.create(_settings(found))
            lines.append("made the board branch")
            existed = True
        except Exception as exc:
            lines.append("needs you: could not make the board branch: %s" % exc)
    had_registration = os.path.isfile(os.path.join(P.paths()["home"], "projects", found.id + ".json"))
    P.register(found, _by())
    lines.append("already there: the project registration" if had_registration else "made the project registration")
    lines.append(_link(found))
    lines.append(_timer_line())
    refresh = False
    if existed:
        meta_path = os.path.join(found.site_dir, "data", "meta.js")
        if not os.path.isfile(meta_path):
            refresh = True
        else:
            lines.append("already there: the page")
        board = store.read("board.json")
        lines.extend(setup_extra.allowance_lines(found, board if isinstance(board, dict) else {}))
    else:
        lines.append("needs you: the first refresh waits for the board branch")
    lines.extend(_note(found, cwd))
    return lines, refresh
