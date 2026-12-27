"""Runbook adapter: generated Build, run, serve and test markdown."""
import json, re
from .. import mdtext
NAME, EVERY = "runbook", 600
HEADINGS = ("Run it", "Build", "Test", "Check before a change is done", "Other scripts")
_LOCKS = (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lockb", "bun"), ("bun.lock", "bun"), ("package-lock.json", "npm"))

def _sentence(text, fallback):
    plain = mdtext.collapse(mdtext.strip_marks(text or "")) or fallback
    parts = mdtext.split_sentences(plain)
    first = parts[0].strip() if parts else plain
    if first and not first.endswith((".", "!", "?", "\u061f", "\u3002")): first += "."
    return first or fallback

def _heading_for(name):
    low = re.sub(r"\.[a-z0-9]+$", "", str(name).lower().strip())
    if low in ("build", "compile", "bundle") or low.startswith(("build:", "build-", "build_")):
        return "Build"
    if low in ("run", "start", "serve", "dev", "develop", "preview", "watch") or low.startswith(("run:", "run-", "start:", "serve:", "dev:", "dev-")):
        return "Run it"
    if low in ("test", "tests", "lint", "typecheck", "type-check", "check", "verify") or low.startswith(("test:", "test-", "test_", "e2e")):
        return "Test"
    return "Other scripts"

def _manager(folder, paths):
    parts = folder.split("/") if folder else []
    for i in range(len(parts), -1, -1):
        prefix = "/".join(parts[:i])
        base = prefix + "/" if prefix else ""
        for name, manager in _LOCKS:
            if base + name in paths:
                return manager
    return "npm"

def _read(tree, paths):
    mapping = tree()
    wanted = [mapping[p] for p in paths if p in mapping and mapping[p]["type"] == "blob" and mapping[p]["mode"].startswith("100")]
    blobs = tree.blobs(wanted)
    out = {}
    for entry in wanted:
        text = mdtext.text_of(blobs.get(entry["blob"]))
        if text is not None:
            out[entry["path"]] = text
    return out

def _add(entries, heading, desc, command, source):
    command = command.strip()
    if not command: return
    entries.append({"heading": heading, "desc": _sentence(desc, "Run this command."), "cmd": command, "src": source})

def _packages(tree, paths, entries):
    pkg_paths = sorted(p for p in paths if p == "package.json" or (p.endswith("/package.json") and p.count("/") <= 2))
    texts = _read(tree, pkg_paths)
    for path in pkg_paths:
        text = texts.get(path)
        if text is None: continue
        try: data = json.loads(text)
        except ValueError: continue
        scripts = data.get("scripts") if isinstance(data, dict) else None
        if not isinstance(scripts, dict): continue
        folder = path.rsplit("/", 1)[0] if "/" in path else ""
        manager = _manager(folder, paths)
        for name, value in scripts.items():
            if not isinstance(name, str) or not isinstance(value, str): continue
            if name.startswith(("//", "_")): continue
            if manager == "npm": command = "npm run %s" % name
            elif manager == "yarn": command = "yarn %s" % name
            elif manager == "pnpm": command = "pnpm run %s" % name
            else: command = "bun run %s" % name
            _add(entries, _heading_for(name), "Run the %s script." % name, command, path)

def _make_targets(text):
    out, comments = [], []
    for line in text.split("\n"):
        if line.startswith("\t"): comments = []; continue
        s = line.strip()
        if not s: comments = []; continue
        if s.startswith("#"):
            comments.append(s.lstrip("#").strip()); continue
        m = re.match(r"^([A-Za-z0-9_][A-Za-z0-9_.-]*)\s*:(?!=)", line)
        if m and not m.group(1).startswith(".") and "%" not in m.group(1):
            out.append((m.group(1), " ".join(comments)))
        comments = []
    return out

def _just_targets(text):
    out, comments = [], []
    for line in text.split("\n"):
        if line[:1] in (" ", "\t") or not line.strip(): comments = []; continue
        s = line.strip()
        if s.startswith("#"):
            comments.append(s.lstrip("#").strip()); continue
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\b[^:=\n]*:(?!=)", line)
        if m and m.group(1) not in ("set", "alias", "export", "import", "mod", "if"):
            out.append((m.group(1), " ".join(comments)))
        comments = []
    return out

def _task_files(tree, paths, entries):
    for path in sorted(paths):
        if path not in ("Makefile", "makefile", "GNUmakefile", "justfile", "Justfile", ".justfile"): continue
        texts = _read(tree, [path])
        text = texts.get(path)
        if text is None: continue
        is_make = path in ("Makefile", "makefile", "GNUmakefile")
        for name, comment in (_make_targets(text) if is_make else _just_targets(text)):
            command = ("make " if is_make else "just ") + name
            _add(entries, _heading_for(name), comment or ("Run the %s target." % name), command, path)

def _first_comment(text):
    for line in text.split("\n"):
        s = line.strip()
        if not s or s.startswith("#!"): continue
        m = re.match(r"^(?:#|//|--)\s*(.+)$", s)
        if m: return m.group(1).strip()
        if not s.startswith(("#", "//", "--")): continue
    return None

def _scripts(tree, paths, entries):
    chosen = sorted(p for p in paths if p.split("/", 1)[0] in ("scripts", "bin") and not mdtext.skip_path(p))
    texts = _read(tree, chosen)
    for path in chosen:
        text = texts.get(path)
        if text is None: continue
        comment = _first_comment(text)
        name = path.rsplit("/", 1)[-1]
        _add(entries, _heading_for(name), comment or ("Run the %s script." % path), "./" + path, path)

def _gate_block(text):
    lines = text.split("\n")
    for i, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if not m: continue
        heading = m.group(2).lower()
        if not any(word in heading for word in ("gates", "checks", "before you commit")): continue
        level, j = len(m.group(1)), i + 1
        while j < len(lines):
            hm = re.match(r"^(#{1,6})\s+", lines[j])
            if hm and len(hm.group(1)) <= level: break
            j += 1
        blocks = mdtext.fenced_blocks("\n".join(lines[i + 1:j]))
        if blocks:
            return blocks[0][1]
    return None

def _gates(tree, paths, entries):
    for path in ("AGENTS.md", "CLAUDE.md"):
        if path not in paths: continue
        text = _read(tree, [path]).get(path)
        if text is None: continue
        block = _gate_block(text)
        if block is None: continue
        for line in block.split("\n"):
            s = line.strip()
            if s and not s.startswith("#"):
                _add(entries, "Check before a change is done", "Run the checks before a change is done.", s, path)
        break

def _compose_services(text):
    services, inside, top_indent, child_indent = [], False, 0, None
    for raw in text.split("\n"):
        if not raw.strip() or raw.strip().startswith("#"): continue
        indent, s = len(raw) - len(raw.lstrip(" ")), raw.strip()
        if not inside:
            if re.match(r"^services\s*:\s*(?:#.*)?$", s):
                inside, top_indent, child_indent = True, indent, None
            continue
        if indent <= top_indent: break
        if child_indent is None: child_indent = indent
        if indent == child_indent:
            m = re.match(r"^[\"']?([A-Za-z0-9_.-]+)[\"']?\s*:", s)
            if m: services.append(m.group(1))
    return services

def _compose(tree, paths, entries):
    for path in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"):
        if path not in paths: continue
        text = _read(tree, [path]).get(path)
        if text is None: continue
        if _compose_services(text):
            _add(entries, "Run it", "Start the docker compose services.", "docker compose up", path)

def _pyproject(tree, paths, entries):
    if "pyproject.toml" not in paths: return
    text = _read(tree, ["pyproject.toml"]).get("pyproject.toml")
    if text is None: return
    section, scripts = None, []
    for line in text.split("\n"):
        s = line.strip()
        if not s or s.startswith("#"): continue
        m = re.match(r"^\[(.+)\]\s*$", s)
        if m:
            section = m.group(1).strip().strip('"'); continue
        if section in ("project.scripts", "tool.poetry.scripts"):
            m = re.match(r"^[\"']?([A-Za-z0-9_.-]+)[\"']?\s*=\s*[\"'](.*?)[\"']", s)
            if m: scripts.append((section, m.group(1)))
    for section, name in scripts:
        command = ("poetry run " if section == "tool.poetry.scripts" else "") + name
        _add(entries, _heading_for(name), "Run the %s script." % name, command, "pyproject.toml")

def _others(tree, paths, entries):
    for path in sorted(p for p in paths if p.lower().endswith((".sln", ".slnx")) and not mdtext.skip_path(p)):
        _add(entries, "Build", "Build the .NET solution.", "dotnet build %s" % path, path)
        _add(entries, "Test", "Run the .NET tests.", "dotnet test %s" % path, path)
    if "Cargo.toml" in paths:
        _add(entries, "Build", "Build the Rust project.", "cargo build", "Cargo.toml")
        _add(entries, "Run it", "Run the Rust project.", "cargo run", "Cargo.toml")
        _add(entries, "Test", "Run the Rust tests.", "cargo test", "Cargo.toml")
    if "go.mod" in paths:
        _add(entries, "Build", "Build the Go project.", "go build ./...", "go.mod")
        _add(entries, "Run it", "Run the Go project.", "go run .", "go.mod")
        _add(entries, "Test", "Run the Go tests.", "go test ./...", "go.mod")

def _gather(project, settings):
    tree = mdtext.Tree(project, settings)
    paths = tree()
    entries = []
    _packages(tree, paths, entries)
    _task_files(tree, paths, entries)
    _scripts(tree, paths, entries)
    _gates(tree, paths, entries)
    _compose(tree, paths, entries)
    _pyproject(tree, paths, entries)
    _others(tree, paths, entries)
    seen, unique = set(), []
    for entry in entries:
        key = (entry["heading"], entry["cmd"], entry["src"])
        if key not in seen:
            seen.add(key); unique.append(entry)
    return unique

def detect(project, settings):
    return bool(_gather(project, settings))

def collect(project, settings, before):
    entries = _gather(project, settings)
    used = {e["src"] for e in entries}
    lines = ["# Build, run, serve and test", ""]
    for heading in HEADINGS:
        rows = [e for e in entries if e["heading"] == heading]
        if not rows: continue
        lines += ["## " + heading, ""]
        for row in rows:
            lines += [row["desc"], "", "\x60\x60\x60sh", row["cmd"], "\x60\x60\x60", "", "From \x60%s\x60." % row["src"], ""]
    return {"markdown": "\n".join(lines).rstrip() + "\n", "from": sorted(used)}
