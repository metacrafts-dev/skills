"""Project discovery, registration and process helpers."""
import datetime, fcntl, hashlib, json, os, re, subprocess, tempfile
from dataclasses import dataclass

from . import safe

_TOOL_NAMES = ("claude", "codex", "opencode", "agy", "minimax-code", "cmd", "zcode", "cursor")
_TOOL_PATTERNS = [(n, re.compile(r"(?<![a-z0-9_.])" + re.escape(n) + r"(?![a-z0-9_])")) for n in _TOOL_NAMES]
_PROGRAMS = ("systemctl", "tailscale", "curl", "gh")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")


class GitError(RuntimeError):
    def __init__(self, stderr, returncode=None):
        self.stderr = stderr
        self.returncode = returncode
        text = stderr.strip() if isinstance(stderr, str) else str(stderr)
        super().__init__(text or "git failed")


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


def _clean_env(extra=None):
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"
    if extra: env.update({str(key): str(value) for key, value in extra.items()})
    return env


def _kwargs(timeout=20, input=None, env=None):
    kwargs = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": timeout}
    if env is not None: kwargs["env"] = env
    if input is None: kwargs["stdin"] = subprocess.DEVNULL
    else: kwargs["input"] = input
    return kwargs


def _run_git(cwd, args, input=None, env=None, timeout=20):
    command = ["git", "-C", cwd, "-c", "gc.auto=0", "-c", "maintenance.auto=false"] + [str(a) for a in args]
    return subprocess.run(command, **_kwargs(timeout, input, _clean_env(env)))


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
                  "addedAt": old.get("addedAt") or now(), "addedBy": old.get("addedBy") or by}
        write_json(path, record)
        project.slug, project.home = slug, home
        project.state_dir = os.path.join(home, "state", project.id)
        project.site_dir = os.path.join(home, "site", slug)
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


def remove(pid):
    if not isinstance(pid, str) or not _ID_RE.match(pid): return False
    try: os.unlink(os.path.join(paths()["home"], "projects", pid + ".json")); return True
    except OSError: return False


def _read_proc(path, mode="r"):
    try:
        with open(path, mode) as handle: return handle.read()
    except OSError: return None


def _tool_in_parents():
    pid, seen = os.getppid(), set()
    while pid and pid > 1 and pid not in seen:
        seen.add(pid)
        comm = _read_proc("/proc/%d/comm" % pid)
        cmdline = _read_proc("/proc/%d/cmdline" % pid, "rb")
        status = _read_proc("/proc/%d/status" % pid)
        if comm is None or cmdline is None or status is None: break
        comm = comm.strip().lower()
        cmdline = cmdline.replace(b"\0", b" ").decode("utf-8", "replace").lower()
        text = comm + " " + cmdline
        for name, pattern in _TOOL_PATTERNS:
            if comm == name or pattern.search(text): return name
        match = re.search(r"^PPid:\s+(\d+)", status, re.MULTILINE)
        pid = int(match.group(1)) if match else 0
    return None


def tool(): return _tool_in_parents() or os.environ.get("PROJECT_BOARD_BY") or "terminal"


def _dry_log(home, program, arguments):
    with open(os.path.join(home, "dry.log"), "a", encoding="utf-8") as handle:
        handle.write(" ".join([program] + arguments) + "\n")


def _dry_answer(home, program):
    answer = os.path.join(home, "dry", program + ".json")
    try:
        with open(answer, "r", encoding="utf-8") as handle: raw = handle.read()
    except OSError: return ""
    try: value = json.loads(raw)
    except ValueError: return raw
    if isinstance(value, str): return value
    if isinstance(value, dict):
        return next((value[k] for k in ("stdout", "out", "output", "result")
                     if isinstance(value.get(k), str)), raw)
    return raw


def run(program, args, input=None, timeout=20):
    if program not in _PROGRAMS: raise ValueError("program not allowed: %s" % program)
    arguments = [str(arg) for arg in args]
    if os.environ.get("PROJECT_BOARD_DRY") == "1":
        home = _ensure_home()
        _dry_log(home, program, arguments)
        return _dry_answer(home, program)
    result = subprocess.run([program] + arguments, **_kwargs(timeout, input))
    return result.stdout or ""
