"""Setup helpers: the installed copy of the engine, its manifest, verification, and allowances."""
import glob, hashlib, json, os, re, shlex, shutil, tempfile
from . import VERSION, project as P, vtuple


def _version_of(root):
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
        elif text.split():
            return text.split()[0].lstrip("v")
    return VERSION


def _hash_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest_files(root):
    out = {}
    for base, folders, names in os.walk(root, followlinks=False):
        for name in [n for n in folders if os.path.islink(os.path.join(base, n))]:
            folders.remove(name)
            names.append(name)
        folders[:] = sorted(name for name in folders if name != "__pycache__")
        for name in sorted(names):
            if name.endswith(".pyc"):
                continue
            path = os.path.join(base, name)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            if rel == "files.json":
                continue
            if os.path.islink(path):
                out[rel] = "link:" + os.readlink(path)
                continue
            if not os.path.isfile(path):
                continue
            out[rel] = _hash_file(path)
    return out


def verify(root):
    """(True, "") only when files.json names exactly the files present, with the same hashes."""
    path = os.path.join(root, "files.json")
    data = P.read_json(path, None)
    if not isinstance(data, dict):
        return False, "files.json is missing or unreadable"
    files = data.get("files") if isinstance(data.get("files"), dict) else data
    files = {str(key): str(value) for key, value in files.items() if isinstance(key, str) and isinstance(value, str)}
    if not files:
        return False, "files.json lists no files"
    actual = _manifest_files(root)
    missing = sorted(set(files) - set(actual))
    extra = sorted(set(actual) - set(files))
    if missing:
        return False, "missing: %s" % ", ".join(missing[:3])
    if extra:
        return False, "extra: %s" % ", ".join(extra[:3])
    for rel, expected in files.items():
        if actual.get(rel) != expected:
            return False, "changed: %s" % rel
    return True, ""


def _write_manifest(root):
    files = _manifest_files(root)
    path = os.path.join(root, "files.json")
    try:
        os.unlink(path)
    except OSError:
        pass
    data = {"version": _version_of(root), "files": files}
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(data, sort_keys=True, indent=2) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    try:
        fd = os.open(root, os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)
    except OSError:
        pass
    with open(path, "rb") as handle:
        raw = handle.read()
    return hashlib.sha256(raw).hexdigest()


def _copy_tree(source, dest):
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    board = os.path.join(source, "board")
    if os.path.isfile(board):
        target = os.path.join(dest, "board")
        shutil.copy2(board, target)
        os.chmod(target, 0o755)
    for name in ("engine", "forms", "page"):
        folder = os.path.join(source, name)
        if os.path.isdir(folder):
            shutil.copytree(folder, os.path.join(dest, name), ignore=ignore)


def _prune(parent, keep):
    try:
        names = sorted(name for name in os.listdir(parent)
                       if os.path.isdir(os.path.join(parent, name)) and not name.startswith("."))
    except OSError:
        return
    ordered = sorted(set(names), key=lambda name: (vtuple(name), name))
    for name in ordered[:-2]:
        if name == keep:
            continue
        shutil.rmtree(os.path.join(parent, name), ignore_errors=True)


def engine_copy(source):
    """Build, hash and verify a generation, then rename it in and return its path."""
    home = P.paths()["home"]
    parent = os.path.join(home, "engine")
    os.makedirs(parent, mode=0o700, exist_ok=True)
    if os.path.realpath(source) == os.path.realpath(parent):
        return source
    staging = tempfile.mkdtemp(prefix=".new-", dir=parent)
    try:
        _copy_tree(source, staging)
        digest = _write_manifest(staging)
        ok, why = verify(staging)
        if not ok:
            raise RuntimeError("the copied engine does not match its files.json: %s" % why)
        target = os.path.join(parent, "%s-%s" % (_version_of(source), digest[:8]))
        if os.path.isdir(target):
            good, _why = verify(target)
            if good:
                shutil.rmtree(staging, ignore_errors=True)
                _prune(parent, os.path.basename(target))
                return target
            trash = target + ".bad-%d" % os.getpid()
            try:
                os.rename(target, trash)
            except OSError:
                shutil.rmtree(target, ignore_errors=True)
            try:
                os.rename(staging, target)
            finally:
                shutil.rmtree(trash, ignore_errors=True)
        else:
            os.rename(staging, target)
        _prune(parent, os.path.basename(target))
        return target
    finally:
        if os.path.isdir(staging):
            shutil.rmtree(staging, ignore_errors=True)


def previous_good(home=None, exclude=None):
    """The newest valid installed generation other than exclude, or None."""
    home = home or P.paths()["home"]
    parent = os.path.join(home, "engine")
    try:
        names = sorted(name for name in os.listdir(parent)
                       if os.path.isdir(os.path.join(parent, name)) and not name.startswith("."))
    except OSError:
        return None
    for name in sorted(names, key=lambda item: (vtuple(item), item), reverse=True):
        path = os.path.join(parent, name)
        if exclude and os.path.realpath(path) == os.path.realpath(exclude):
            continue
        if verify(path)[0]:
            return path
    return None


def resolve_install(source, preferred=None):
    if preferred and verify(preferred)[0]:
        return preferred
    try:
        return engine_copy(source)
    except Exception:
        good = previous_good(P.paths()["home"], preferred)
        if good:
            return good
        raise


def repair_link(paths=None):
    """When the bin link points at an installed copy whose files.json fails, point it at a good copy."""
    paths = paths or P.paths()
    link = os.path.join(paths["bin"], "board")
    if not os.path.islink(link):
        return
    root = os.path.dirname(os.path.realpath(link))
    installed = os.path.basename(os.path.dirname(root)) == "engine"
    if not installed and not os.path.isfile(os.path.join(root, "files.json")):
        return
    if os.path.isfile(os.path.join(root, "files.json")) and verify(root)[0]:
        return
    good = previous_good(paths["home"], exclude=root)
    if good and verify(good)[0]:
        temp = link + ".tmp-%d" % os.getpid()
        try:
            if os.path.lexists(temp):
                os.unlink(temp)
            os.symlink(os.path.join(good, "board"), temp)
            os.replace(temp, link)
        except OSError:
            try: os.unlink(temp)
            except OSError: pass


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def _path_like(text):
    if not isinstance(text, str) or not text.strip():
        return False
    value = text.strip()
    if value.startswith(("/", "~")):
        return True
    return ".." in [part for part in value.replace("\\", "/").split("/") if part]


def _inside(found, real):
    bases = [os.path.realpath(base) for base in (found.repo, found.common) if base]
    return any(real == base or real.startswith(base + os.sep) for base in bases)


def _needs(found, value):
    text = os.path.expanduser(value.strip())
    repo = found.repo if found.repo and os.path.isdir(found.repo) else found.common
    if any(ch in text for ch in "*?["):
        matches = glob.glob(text)
        if matches:
            return any(not P.allowed(found, item) for item in matches)
        pattern = text if os.path.isabs(text) else os.path.realpath(os.path.join(repo or "", text))
        return not P.allows_pattern(found, pattern)
    full = text if os.path.isabs(text) else os.path.join(repo or "", text)
    real = os.path.realpath(full)
    if _inside(found, real):
        return False
    if os.path.isfile(real):
        return not P.allowed(found, real)
    return True


def allowance_lines(found, board):
    """Settings that read files outside the repository without an allowance, as 'needs you' lines."""
    adapters = board.get("adapters") if isinstance(board, dict) else None
    if not isinstance(adapters, dict):
        return []
    seen, lines = set(), []
    for value in _strings(adapters):
        if not _path_like(value):
            continue
        text = value.strip()
        if text in seen:
            continue
        seen.add(text)
        if _needs(found, text):
            pattern = text if any(ch in text for ch in "*?[") or not os.path.isdir(text) else os.path.join(text, "*")
            lines.append("needs you: allow access to %s with: board allow %s" % (text, shlex.quote(pattern)))
    return lines
