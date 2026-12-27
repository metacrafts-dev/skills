"""Project discovery, registration and process helpers."""
import datetime, fcntl, hashlib, json, os, re, shutil, subprocess, tempfile
from dataclasses import dataclass

from . import safe, toolname
from .gitrun import GIT_SAFE, clean_env as _clean_env, kwargs as _kwargs, run_git as _run_git
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")


class GitError(RuntimeError):
    def __init__(self, stderr, returncode=None):
        raw = stderr.strip() if isinstance(stderr, str) else str(stderr)
        raw = safe.no_login(raw)
        cleaned, _hits = safe.clean(raw)
        text = cleaned if isinstance(cleaned, str) else raw
        self.stderr = text
        self.returncode = returncode
        super().__init__(text or "git failed")


class RunError(RuntimeError):
    """A program that was started and failed: its exit code and the first line of its stderr, secrets hidden."""

    def __init__(self, program, code, line):
        self.program, self.code, self.line = program, code, line
        super().__init__("%s: %s" % (program, line) if line else "%s failed with code %s" % (program, code))


@dataclass
class Project:
    id: str
    slug: str
    name: str
    repo: str
    common: str
    home: str
    state_dir: str
    site_dir: str


def paths():
    user = os.path.expanduser("~")
    def pick(name, default):
        value = os.environ.get(name)
        return os.path.expanduser(value) if value else default
    units = "/etc/systemd/system" if os.geteuid() == 0 else os.path.join(user, ".config/systemd/user")
    return {"home": pick("PROJECT_BOARD_HOME", os.path.join(user, ".local/state/project-board")),
            "bin": pick("PROJECT_BOARD_BIN", os.path.join(user, ".local/bin")),
            "units": pick("PROJECT_BOARD_UNITS", units),
            "inbox": pick("PROJECT_BOARD_INBOX", "/tmp/project-board-%d" % os.getuid()),
            "config": pick("PROJECT_BOARD_CONFIG", os.path.join(user, ".config/project-board")),
            "user_home": pick("PROJECT_BOARD_USER_HOME", user)}


def now(): return datetime.datetime.now().astimezone().replace(microsecond=0).isoformat(timespec="seconds")


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as handle: return json.load(handle)
    except (OSError, ValueError): return default


def write_json(path, data):
    path = os.fspath(path)
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try: os.unlink(tmp)
        except OSError: pass
        raise


def git(project, *args, input=None, env=None, timeout=20, check=True):
    cwd = project.repo if project.repo and os.path.isdir(project.repo) else project.common
    try:
        result = _run_git(cwd, args, input=input, env=env, timeout=timeout)
    except OSError as exc:
        if check: raise GitError(str(exc))
        return ""
    if check and result.returncode != 0:
        raise GitError(result.stderr, result.returncode)
    return (result.stdout or "").rstrip("\n")


def remote_url(project): return push_url(project)


def push_url(project):
    from . import access
    return access.push_url(project)


def address_hash(project):
    from . import access
    return access.address_hash(project)

def roots(project):
    from . import access
    return access.roots(project)


def identity(project):
    from . import access
    return access.identity(project)


def allowed(project, path):
    from . import access
    return access.allowed(project, path)


def allows_pattern(project, pattern):
    from . import access
    return access.allows_pattern(project, pattern)


def allow(project, pattern=None):
    from . import access
    return access.allow(project, pattern)


def may_push(project):
    from . import access
    return access.may_push(project)


def _slug_taken(slug, pid, home):
    folder = os.path.join(home, "projects")
    try: names = os.listdir(folder)
    except OSError: names = []
    for name in names:
        if not name.endswith(".json") or name.startswith(".") or name[:-5] == pid: continue
        record = read_json(os.path.join(folder, name), None)
        if isinstance(record, dict) and record.get("slug") == slug: return True
    return os.path.exists(os.path.join(home, "site", slug))


def _allocate_slug(repo, pid, home, name=None):
    raw_name = name or os.path.basename(repo.rstrip("/")) or "project"
    base = safe.ident(raw_name) or "project"
    if not _slug_taken(base, pid, home): return base
    suffixed = base[:43].rstrip("-") + "-" + pid[:4]
    if not _slug_taken(suffixed, pid, home): return suffixed
    for number in range(1, 100):
        candidate = base[:40].rstrip("-") + "-" + pid[:4] + "-" + str(number)
        if not _slug_taken(candidate, pid, home): return candidate
    return suffixed


def _registered_by_path(cwd):
    if not cwd: return None
    path, real, matches = os.path.abspath(os.fspath(cwd)), os.path.realpath(os.fspath(cwd)), []
    for project in registered():
        for base in filter(None, (project.repo, project.common)):
            for root in (os.path.abspath(base), os.path.realpath(base)):
                for candidate in (path, real):
                    if candidate == root or candidate.startswith(root + os.sep):
                        matches.append((len(root), project))
    if not matches: return None
    matches.sort(key=lambda item: item[0], reverse=True)
    return matches[0][1]


def find(cwd=None):
    if cwd is None: return None
    path = os.path.abspath(os.fspath(cwd))
    if os.path.isdir(path):
        try:
            result = _run_git(path, ["rev-parse", "--git-common-dir"])
            listed = _run_git(path, ["worktree", "list", "--porcelain"]) if result.returncode == 0 else None
        except OSError:
            result = listed = None
        if result is not None and result.returncode == 0 and result.stdout.strip():
            raw = result.stdout.strip().splitlines()[0].strip()
            common = os.path.realpath(raw if os.path.isabs(raw) else os.path.join(path, raw))
            repo = None
            if listed is not None and listed.returncode == 0:
                for line in listed.stdout.splitlines():
                    if line.startswith("worktree "):
                        repo = os.path.realpath(line[9:].strip())
                        break
            if not repo:
                repo = os.path.dirname(common) if os.path.basename(common) == ".git" else common
            pid = hashlib.sha256(common.encode("utf-8")).hexdigest()[:12]
            home = paths()["home"]
            record = read_json(os.path.join(home, "projects", pid + ".json"), None)
            name = os.path.basename(repo) or repo
            if isinstance(record, dict) and record.get("slug"):
                slug, name = record["slug"], record.get("name") or name
            else: slug = _allocate_slug(repo, pid, home, name)
            return Project(pid, slug, name, repo, common, home,
                           os.path.join(home, "state", pid), os.path.join(home, "site", slug))
    return _registered_by_path(path)


def registered():
    home = paths()["home"]; folder = os.path.join(home, "projects")
    try: names = os.listdir(folder)
    except OSError: return []
    found = []
    for name in names:
        if not name.endswith(".json") or name.startswith("."): continue
        record = read_json(os.path.join(folder, name), None)
        if not isinstance(record, dict): continue
        pid = record.get("id") or name[:-5]
        slug = record.get("slug")
        if not isinstance(pid, str) or not isinstance(slug, str) or not slug: continue
        repo = record.get("repo") or record.get("commonDir") or ""
        common = record.get("commonDir") or record.get("common") or ""
        found.append(Project(pid, slug, record.get("name") or os.path.basename(repo), repo, common, home,
                             os.path.join(home, "state", pid), os.path.join(home, "site", slug)))
    found.sort(key=lambda project: project.id)
    return found


def _ensure_home():
    home = paths()["home"]
    os.makedirs(home, mode=0o700, exist_ok=True)
    try: os.chmod(home, 0o700)
    except OSError: pass
    return home


def register(project, by):
    home = _ensure_home()
    folder = os.path.join(home, "projects")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    lock_fd = os.open(os.path.join(folder, ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        path = os.path.join(folder, project.id + ".json")
        old = read_json(path, None)
        old = old if isinstance(old, dict) else {}
        if old.get("slug"):
            slug = old["slug"]
        else:
            slug = project.slug or ""
            if not slug or _slug_taken(slug, project.id, home):
                slug = _allocate_slug(project.repo, project.id, home, project.name)
        record = {"id": project.id, "slug": slug, "name": project.name,
                  "repo": project.repo, "commonDir": project.common,
                  "public": old.get("public") if "public" in old else None,
                  "publicFor": old.get("publicFor") if "publicFor" in old else None,
                  "roots": roots(project),
                  "addedAt": old.get("addedAt") or now(), "addedBy": old.get("addedBy") or by}
        write_json(path, record)
        project.slug, project.home = slug, home
        project.state_dir = os.path.join(home, "state", project.id)
        project.site_dir = os.path.join(home, "site", slug)
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


def remove(pid):
    """Forget a project: its registration and its state folder go; the branch in the repository stays.

    Raises RuntimeError while a refresh holds the lock, so that nothing is deleted under a running refresh.
    """
    if not isinstance(pid, str) or not _ID_RE.match(pid): return False
    home = paths()["home"]
    state = os.path.join(home, "state", pid)
    fd = None
    try: fd = os.open(os.path.join(state, "lock"), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError: fd = None
    if fd is not None:
        try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise RuntimeError("a refresh of this project is running; try again in a moment")
    try:
        os.unlink(os.path.join(home, "projects", pid + ".json"))
        shutil.rmtree(state, ignore_errors=True)
        return True
    except OSError:
        return False
    finally:
        if fd is not None: os.close(fd)


def _tool_in_parents(): return toolname.in_parents()


def tool(): return _tool_in_parents() or os.environ.get("PROJECT_BOARD_BY") or "terminal"


def run(program, args, input=None, timeout=20, check=True):
    """Start one of the few programs the board uses. A failing program raises RunError unless check is False."""
    from . import programs
    return programs.run(program, args, input=input, timeout=timeout, check=check)
