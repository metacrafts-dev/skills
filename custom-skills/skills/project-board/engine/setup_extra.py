"""Setup helpers: the installed copy of the engine, and allowances the record settings need."""
import glob, os, shutil
from . import VERSION, project as P, vtuple


def engine_copy(source):
    """Copy the engine into <state home>/engine/<VERSION>/ and keep only the last two copies."""
    home = P.paths()["home"]
    parent = os.path.join(home, "engine")
    dest = os.path.join(parent, VERSION)
    if os.path.realpath(source) != os.path.realpath(dest):
        os.makedirs(dest, exist_ok=True)
        ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
        board = os.path.join(source, "board")
        if os.path.isfile(board):
            target = os.path.join(dest, "board")
            shutil.copy2(board, target)
            os.chmod(target, 0o755)
        for name in ("engine", "forms", "page"):
            folder = os.path.join(source, name)
            if os.path.isdir(folder):
                shutil.copytree(folder, os.path.join(dest, name), ignore=ignore, dirs_exist_ok=True)
    try:
        names = [name for name in os.listdir(parent) if os.path.isdir(os.path.join(parent, name))]
    except OSError:
        names = []
    ordered = sorted(set(names + [VERSION]), key=lambda name: vtuple(name))
    for name in ordered[:-2]:
        if name == VERSION:
            continue
        shutil.rmtree(os.path.join(parent, name), ignore_errors=True)
    return dest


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
            folder = text if any(ch in text for ch in "*?[") else os.path.join(text, "*")
            lines.append("needs you: allow access to %s with: board allow %s" % (text, folder))
    return lines
