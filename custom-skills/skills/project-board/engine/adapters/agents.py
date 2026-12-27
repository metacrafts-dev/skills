"""Agents facts: live processes and read-only tool sessions in this project's worktrees."""
import datetime, glob, json, os, re, sqlite3, time, urllib.parse
from .. import project as pj

NAME, EVERY, PROC = "agents", 120, "/proc"
_TOOLS = ("claude", "codex", "opencode", "agy", "minimax-code")

def _when(value):
    if value is None or isinstance(value, bool): return None
    if isinstance(value, datetime.datetime):
        return value.astimezone() if value.tzinfo else value.replace(tzinfo=datetime.timezone.utc).astimezone()
    if isinstance(value, (int, float)):
        number = float(value)
        if abs(number) > 1e15: number /= 1e6
        elif abs(number) > 1e11: number /= 1000
        try: return datetime.datetime.fromtimestamp(number, datetime.timezone.utc).astimezone()
        except (OverflowError, OSError, ValueError): return None
    if isinstance(value, bytes): value = value.decode("utf-8", "replace")
    if isinstance(value, str):
        text = value.strip()
        if not text: return None
        if re.match(r"^-?\d+(?:\.\d+)?$", text): return _when(float(text))
        try:
            clean = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", text.replace("Z", "+00:00"))
            moment = datetime.datetime.fromisoformat(clean)
        except ValueError: return None
        return moment.astimezone() if moment.tzinfo else moment.replace(tzinfo=datetime.timezone.utc).astimezone()
    return None

def _iso(moment): return moment.astimezone().replace(microsecond=0).isoformat() if moment else None
def _text(value): return value.decode("utf-8", "replace") if isinstance(value, bytes) else value if isinstance(value, str) else None

def _truthy(value):
    if value is None: return False
    if isinstance(value, str): return value.strip().lower() in ("1", "true", "yes", "t", "y", "on")
    return bool(value)

def _worktrees(project):
    out = pj.git(project, "worktree", "list", "--porcelain", check=False)
    entries, current = [], None
    for line in out.splitlines():
        if line.startswith("worktree "):
            if current: entries.append(current)
            current = {"path": os.path.realpath(line[9:].strip()), "branch": None, "bare": False}
        elif current is None: continue
        elif line.startswith("branch "):
            ref = line[7:].strip()
            current["branch"] = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
        elif line.strip() == "bare": current["bare"] = True
    if current: entries.append(current)
    return [entry for entry in entries if not entry["bare"]]

def detect(project, settings): return bool(_worktrees(project))

def _worktree_for(worktrees, folder):
    if not isinstance(folder, str) or not folder: return None
    real, best = os.path.realpath(folder), None
    for entry in worktrees:
        root = entry["path"]
        if (real == root or real.startswith(root + os.sep)) and (best is None or len(root) > len(best["path"])):
            best = entry
    return best

def _read(path, mode="r"):
    try:
        with open(path, mode) as handle: return handle.read()
    except OSError: return None

def _alive(pid):
    if pid <= 1: return False
    try: os.kill(pid, 0); return True
    except ProcessLookupError: return False
    except PermissionError: return True
    except (OSError, OverflowError): return False

def _boot_time():
    match = re.search(r"^btime\s+(\d+)", _read(os.path.join(PROC, "stat")) or "", re.M)
    return int(match.group(1)) if match else None

def _proc_start(pid):
    raw = _read(os.path.join(PROC, str(pid), "stat"))
    if not raw or ")" not in raw: return None, None
    fields = raw[raw.rfind(")") + 2:].split()
    if not fields: return None, None
    state = fields[0]
    try: ticks = int(fields[19])
    except (IndexError, ValueError): return state, None
    boot = _boot_time()
    if boot is None: return state, None
    try: hz = os.sysconf("SC_CLK_TCK")
    except (AttributeError, ValueError, OSError): hz = 100
    return state, boot + ticks / float(hz)

def _cmdline(pid):
    raw = _read(os.path.join(PROC, str(pid), "cmdline"), "rb")
    return [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part] if raw else []

def _proc_tool(pid, args):
    comm = (_read(os.path.join(PROC, str(pid), "comm")) or "").strip().lower()
    if comm in _TOOLS: return comm, None
    for arg in args:
        if os.path.basename(arg) == "relay.mjs":
            cd = None
            for pos, item in enumerate(args):
                if item == "--cd" and pos + 1 < len(args): cd = args[pos + 1]
                elif item.startswith("--cd="): cd = item[5:]
            return "relay", cd
    first = os.path.basename(args[0]).lower() if args else ""
    return (first, None) if first in _TOOLS else (None, None)

def _processes(worktrees):
    if not os.path.isdir(PROC): return []
    try: names = os.listdir(PROC)
    except OSError: return []
    out = []
    for name in names:
        if not name.isdigit() or int(name) <= 1: continue
        args = _cmdline(int(name))
        tool, cd = _proc_tool(int(name), args)
        if not tool: continue
        try: cwd = os.readlink(os.path.join(PROC, name, "cwd"))
        except OSError: cwd = None
        folder = cd or cwd
        if folder and cd and not os.path.isabs(folder) and cwd: folder = os.path.join(cwd, folder)
        worktree = _worktree_for(worktrees, folder)
        if not worktree: continue
        state, started = _proc_start(int(name))
        if state in ("Z", "X", "x"): continue
        status = "suspended" if state in ("T", "t") else "working"
        out.append({"tool": tool, "folder": folder, "root": worktree["path"], "branch": worktree["branch"],
                    "status": status, "when": _when(started)})
    return out

def _rows(path, sql, tool, notes):
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        notes.append(tool + ": file missing")
        return None
    uri = "file:%s?mode=ro" % urllib.parse.quote(path, safe="/")
    if not os.path.exists(path + "-shm"): uri += "&immutable=1"
    try: conn = sqlite3.connect(uri, uri=True, timeout=2.0)
    except sqlite3.Error as exc:
        notes.append(tool + ": " + " ".join(str(exc).split())[:160])
        return None
    try:
        deadline = time.monotonic() + 2.0
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 1000)
        return conn.execute(sql).fetchall()
    except sqlite3.Error as exc:
        notes.append(tool + ": " + " ".join(str(exc).split())[:160])
        return None
    finally: conn.close()

def _add(entries, tool, folder, worktrees, status, moment):
    if not isinstance(folder, str) or not folder: return
    worktree = _worktree_for(worktrees, folder)
    if worktree:
        entries.append({"tool": tool, "folder": folder, "root": worktree["path"], "branch": worktree["branch"],
                        "status": status, "when": moment})

def _claude(home, worktrees, notes, entries):
    folder = os.path.join(home, ".claude", "sessions")
    if not os.path.isdir(folder):
        notes.append("claude: sessions folder missing")
        return
    for path in sorted(glob.glob(os.path.join(folder, "*.json"))):
        try:
            with open(path, "r", encoding="utf-8") as handle: data = json.load(handle)
        except (OSError, ValueError): continue
        if not isinstance(data, dict): continue
        pid = data.get("pid")
        if isinstance(pid, str) and pid.isdigit(): pid = int(pid)
        if not isinstance(pid, int) or isinstance(pid, bool) or not _alive(pid): continue
        cwd = data.get("cwd")
        if isinstance(cwd, str) and cwd:
            raw = str(data.get("status") or "").lower()
            status = "idle" if raw == "idle" else "waiting" if raw == "waiting" else "working"
            _add(entries, "claude", cwd, worktrees, status, _when(data.get("updatedAt")))

def _codex(home, worktrees, notes, entries):
    files = []
    for path in glob.glob(os.path.join(home, ".codex", "state_*.sqlite")):
        try: files.append((os.path.getmtime(path), path))
        except OSError: pass
    if not files:
        notes.append("codex: state database missing")
        return
    rows = _rows(max(files)[1], "SELECT cwd, updated_at FROM threads", "codex", notes)
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=24)
    for cwd, updated in rows or []:
        cwd, moment = _text(cwd), _when(updated)
        if cwd and moment and moment >= cutoff: _add(entries, "codex", cwd, worktrees, "working", moment)

def _opencode(home, worktrees, notes, entries):
    path = os.path.join(home, ".local", "share", "opencode", "opencode.db")
    rows = _rows(path, "SELECT directory, time_updated, time_busy, time_idle FROM session_v2", "opencode", notes)
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=24)
    for directory, updated, busy, idle in rows or []:
        directory, moment = _text(directory), _when(updated)
        if not directory or not moment or moment < cutoff: continue
        busy_at = _when(busy) if busy not in (None, 0, "", b"") else None
        idle_at = _when(idle) if idle not in (None, 0, "", b"") else None
        if busy_at and idle_at: status = "working" if busy_at >= idle_at else "idle"
        else: status = "working" if busy_at or not idle_at else "idle"
        _add(entries, "opencode", directory, worktrees, status, moment)

def _folders(raw):
    if isinstance(raw, bytes): raw = raw.decode("utf-8", "replace")
    if isinstance(raw, str):
        text = raw.strip()
        if not text: return []
        try: value = json.loads(text)
        except ValueError: value = text
    else: value = raw
    items = [value] if isinstance(value, str) else [item for item in value if isinstance(item, str)] if isinstance(value, list) else []
    out = []
    for item in items:
        item = item.strip()
        if item.startswith("file://"): out.append(urllib.parse.unquote(urllib.parse.urlparse(item).path))
        elif item: out.append(item)
    return out

def _agy(home, worktrees, notes, entries):
    path = os.path.join(home, ".gemini", "antigravity-cli", "conversation_summaries.db")
    rows = _rows(path, "SELECT workspace_uris, status, not_fully_idle, has_waiting_steps, "
                      "last_modified_time FROM conversation_summaries", "agy", notes)
    for uris, raw_status, not_idle, waiting, modified in rows or []:
        status_text = str(_text(raw_status) or "").strip().lower()
        if _truthy(waiting) or status_text == "waiting": status = "waiting"
        elif status_text in ("busy", "working", "running", "active") or _truthy(not_idle): status = "working"
        elif status_text in ("idle", "ready", "done", "inactive") or not_idle is not None: status = "idle"
        else: status = "working"
        moment = _when(modified)
        for folder in _folders(uris): _add(entries, "agy", folder, worktrees, status, moment)

def _minimax(home, worktrees, notes, entries):
    path = os.path.join(home, ".minimax", "v2", "sqlite", "runtime-state.sqlite")
    rows = _rows(path, "SELECT workspace_dir, status, updated_at_ms FROM local_runtime_sessions", "minimax-code", notes)
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=24)
    for folder, raw_status, updated in rows or []:
        folder, moment = _text(folder), _when(updated)
        if not folder or not moment or moment < cutoff: continue
        raw = str(_text(raw_status) or "").strip().lower()
        status = "idle" if raw == "idle" else "waiting" if raw in ("waiting", "wait") else "suspended" if raw in ("suspended", "paused") else "working"
        _add(entries, "minimax-code", folder, worktrees, status, moment)

def _pick(entries):
    best = {}
    for entry in entries:
        key, current = (entry["tool"], entry["root"]), best.get((entry["tool"], entry["root"]))
        old = current.get("when") if current else None
        if current is None or (entry.get("when") is not None and (old is None or entry["when"] > old)): best[key] = entry
    out = [{"tool": entry["tool"], "cwd": entry["folder"], "branch": entry["branch"],
            "status": entry["status"], "movedAt": _iso(entry.get("when"))} for entry in best.values()]
    out.sort(key=lambda row: (row["tool"], row["cwd"] or ""))
    return out

def collect(project, settings, before):
    worktrees = _worktrees(project)
    notes, entries = [], _processes(worktrees)
    home = pj.paths()["user_home"]
    _claude(home, worktrees, notes, entries)
    _codex(home, worktrees, notes, entries)
    _opencode(home, worktrees, notes, entries)
    _agy(home, worktrees, notes, entries)
    _minimax(home, worktrees, notes, entries)
    facts = {"agents": _pick(entries)}
    if notes: facts["note"] = "; ".join(notes)
    return facts
