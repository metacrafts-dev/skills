"""Write the data files, document bodies, day copies and static pages of one project."""
import copy, datetime, hashlib, json, os, re, shutil, tempfile
from . import VERSION, project as P, safe
HIDDEN = "[hidden: looks like a secret]"
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID = re.compile(r"^[A-Za-z0-9_-]+$")
MERMAID = re.compile(r"(?:`{3,}|~{3,})\s*mermaid\b", re.I)
ARRAYS = ("waiting", "guesses", "carrying", "decided", "lanes", "parts", "now", "risks", "lists", "tests", "notes", "docs")

def _js_value(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return raw.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")

def _clean(value, hits):
    if isinstance(value, str):
        if safe.looks_secret(value):
            hits.append(1)
            return HIDDEN
        return value
    if isinstance(value, list):
        return [_clean(item, hits) for item in value]
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if isinstance(key, str) and safe.looks_secret(key):
                hits.append(1)
                key = HIDDEN
            out[key] = _clean(item, hits)
        return out
    return value

def _write_text(path, text):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            if handle.read() == text:
                return False
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return True

def _data_text(assignments):
    return "\n".join(["window.BOARD = window.BOARD || {};"] +
                      ["window.BOARD.%s = %s;" % (k, _js_value(v)) for k, v in assignments]) + "\n"

def _doc_text(doc_id, body):
    return ("window.BOARD = window.BOARD || {};\nwindow.BOARD.doc = window.BOARD.doc || {};\n"
            "window.BOARD.doc[%s] = %s;\n" % (_js_value(doc_id), _js_value(body)))

def _files(data):
    out = {key + ".js": _data_text([(key, data[key])]) for key in
           ("meta", "waiting", "guesses", "carrying", "decided", "lanes", "parts", "now", "risks", "lists", "tests", "notes", "docs")}
    out["changes.js"] = _data_text([("changes", data["changes"]), ("smaller", data["smaller"])])
    return out

def _day_dirs(site):
    try:
        names = os.listdir(os.path.join(site, "days"))
    except OSError:
        return []
    return sorted(n for n in names if DAY.match(n) and os.path.isdir(os.path.join(site, "days", n)))

def _prune_days(site, today):
    dirs = _day_dirs(site)
    keep = 89 if today not in dirs else 90
    while len(dirs) > keep:
        old = os.path.join(site, "days", dirs.pop(0))
        if os.path.dirname(os.path.abspath(old)) == os.path.abspath(os.path.join(site, "days")):
            shutil.rmtree(old, ignore_errors=True)
    return [n for n in reversed(dirs) if n != today]

def _skill_root():
    return os.path.dirname(os.path.dirname(os.path.realpath(__file__)))

def _copy_tree(source, target):
    for root, _folders, names in os.walk(source):
        rel = os.path.relpath(root, source)
        dest = target if rel == "." else os.path.join(target, rel)
        os.makedirs(dest, exist_ok=True)
        for name in names:
            shutil.copyfile(os.path.join(root, name), os.path.join(dest, name))

def _sync_pages(found):
    root, home = _skill_root(), P.paths()["home"]
    page_dir, site = os.path.join(root, "page"), os.path.join(home, "site")
    info_path = os.path.join(home, "engine.json")
    info = P.read_json(info_path, None)
    info = info if isinstance(info, dict) else {}
    needed = [os.path.join(site, "index.html"), os.path.join(site, "app", "list.js"), os.path.join(site, "fonts", "OFL.txt"),
              os.path.join(found.site_dir, "index.html"), os.path.join(found.site_dir, "app", "core.js"),
              os.path.join(found.site_dir, "fonts", "OFL.txt")]
    if info.get("version") == VERSION and all(os.path.isfile(path) for path in needed):
        return
    for name in sorted(os.listdir(page_dir)):
        path = os.path.join(page_dir, name)
        if name.endswith(".html") and name != "list.html" and os.path.isfile(path):
            dest = os.path.join(found.site_dir, name)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copyfile(path, dest)
    for name in ("app", "lib", "fonts"):
        if os.path.isdir(os.path.join(page_dir, name)):
            _copy_tree(os.path.join(page_dir, name), os.path.join(found.site_dir, name))
    list_html = os.path.join(page_dir, "list.html")
    if os.path.isfile(list_html):
        os.makedirs(site, exist_ok=True)
        shutil.copyfile(list_html, os.path.join(site, "index.html"))
    for name in ("app", "fonts"):
        if os.path.isdir(os.path.join(page_dir, name)):
            _copy_tree(os.path.join(page_dir, name), os.path.join(site, name))
    info["version"] = VERSION
    info.setdefault("path", root)
    info.setdefault("timer", None)
    P.write_json(info_path, info)

def _read_assignment(path, key):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return None
    prefix = "window.BOARD.%s = " % key
    for line in text.splitlines():
        if line.startswith(prefix):
            try:
                return json.loads(line[len(prefix):].rstrip().rstrip(";"))
            except ValueError:
                return None
    return None

def _project_list(found, meta, count, site):
    rows, seen = [], set()
    candidates = P.registered()
    if not any(item.id == found.id for item in candidates):
        candidates.append(found)
    for item in candidates:
        if item.id in seen:
            continue
        seen.add(item.id)
        if item.id == found.id:
            rows.append({"slug": item.slug, "name": meta.get("project") or item.name, "waiting": count, "generated": meta.get("generated")})
            continue
        other = _read_assignment(os.path.join(site, item.slug, "data", "meta.js"), "meta") or {}
        waiting = _read_assignment(os.path.join(site, item.slug, "data", "waiting.js"), "waiting")
        rows.append({"slug": item.slug, "name": other.get("project") or item.name,
                     "waiting": len(waiting) if isinstance(waiting, list) else 0, "generated": other.get("generated")})
    rows.sort(key=lambda row: str(row.get("name") or "").lower())
    return rows

def _add_risk(page, what, why, label=None):
    risks = page.get("risks")
    if not isinstance(risks, list):
        risks = []
        page["risks"] = risks
    entry = {"what": what, "why": why, "label": label, "url": None}
    if entry not in risks:
        risks.append(entry)

def _docs(page, facts):
    entries = list(page.get("docs")) if isinstance(page.get("docs"), list) else []
    runbook = facts.get("runbook") if isinstance(facts, dict) else None
    markdown = runbook.get("markdown") if isinstance(runbook, dict) and isinstance(runbook.get("markdown"), str) else None
    if not (markdown and markdown.strip()):
        return entries, None
    title = next((line[2:].strip() for line in markdown.splitlines() if line.startswith("# ")), "Build, run, serve and test")
    line = next((text.strip() for text in markdown.splitlines() if text.strip() and not text.startswith(("#", "```", "~~~"))), "")
    fresh = {"id": "how-to-run", "title": title, "purpose": "runbook", "line": line[:180], "path": None, "ref": None, "updated": None, "risky": False}
    for index, doc in enumerate(entries):
        if isinstance(doc, dict) and doc.get("purpose") == "runbook" and not doc.get("path") and not doc.get("ref"):
            fresh.update({key: doc.get(key) for key in ("title", "line", "updated", "risky") if doc.get(key) is not None})
            fresh["id"] = "how-to-run"
            entries[index] = fresh
            return entries, markdown
    return entries + [fresh], markdown

def _doc_sources(facts):
    by_id, by_path = {}, {}
    docs = facts.get("docs") if isinstance(facts, dict) else None
    rows = docs.get("docs") if isinstance(docs, dict) and isinstance(docs.get("docs"), list) else []
    for row in rows:
        if isinstance(row, dict):
            if row.get("id"):
                by_id[str(row["id"])] = row
            if row.get("ref") or row.get("path"):
                by_path[(str(row.get("ref") or ""), str(row.get("path") or ""))] = row
    return by_id, by_path

def _write_docs(found, page, facts, markdown, site):
    by_id, by_path = _doc_sources(facts)
    entries = [d for d in page.get("docs", []) if isinstance(d, dict) and isinstance(d.get("id"), str) and ID.match(d["id"])]
    state_path = os.path.join(found.state_dir, "docs.json")
    old = P.read_json(state_path, {})
    old = old if isinstance(old, dict) else {}
    fresh, pending, needed = dict(old), [], []
    target_dir = os.path.join(site, "data", "docs")
    for doc in entries:
        doc_id = doc["id"]
        if doc_id == "how-to-run" and markdown is not None:
            digest = "generated:" + hashlib.sha256(markdown.encode("utf-8")).hexdigest()
            if old.get(doc_id) != digest or not os.path.isfile(os.path.join(target_dir, doc_id + ".js")):
                pending.append((doc_id, digest, markdown))
            continue
        source = by_id.get(doc_id) or by_path.get((str(doc.get("ref") or ""), str(doc.get("path") or ""))) or {}
        blob = source.get("blob") or doc.get("blob")
        if not isinstance(blob, str) or not blob:
            continue
        if old.get(doc_id) == blob and os.path.isfile(os.path.join(target_dir, doc_id + ".js")):
            continue
        if blob not in needed:
            needed.append(blob)
        pending.append((doc_id, blob, None))
    blobs = {}
    if needed:
        try:
            from . import mdtext
            blobs = mdtext.read_blobs(found, needed)
        except Exception:
            blobs = {}
    needs_mermaid = False
    for doc_id, marker, direct in pending:
        body = direct
        if body is None:
            data = blobs.get(marker)
            if data is None:
                continue
            try:
                body = data.decode("utf-8")
            except UnicodeDecodeError:
                continue
        if MERMAID.search(body):
            needs_mermaid = True
        path = os.path.join(target_dir, doc_id + ".js")
        if safe.looks_secret(body):
            try:
                os.unlink(path)
            except OSError:
                pass
            fresh.pop(doc_id, None)
            _add_risk(page, "A document is hidden", "it looks like a secret", doc_id)
            continue
        _write_text(path, _doc_text(doc_id, body))
        fresh[doc_id] = marker
    if needs_mermaid:
        try:
            from . import fetchlib
            fetchlib.mermaid(found)
        except Exception:
            pass
    if fresh != old:
        P.write_json(state_path, fresh)

def write(found, page, record, facts):
    """Write everything under site/<slug>/ for one refresh."""
    raw = copy.deepcopy(page if isinstance(page, dict) else {})
    raw["docs"], markdown = _docs(raw, facts)
    hits = []
    page = _clean(raw, hits)
    if hits:
        _add_risk(page, "A text was hidden", "looks like a secret")
    site = found.site_dir
    os.makedirs(site, exist_ok=True)
    _sync_pages(found)
    today = datetime.datetime.now().astimezone().date().isoformat()
    days = _prune_days(site, today)
    meta = dict(page.get("meta") if isinstance(page.get("meta"), dict) else {})
    meta.update({"slug": found.slug, "snapshot": False, "days": days})
    meta.setdefault("project", found.name)
    meta.setdefault("generated", P.now())
    meta.setdefault("recordAt", None)
    meta.setdefault("recordBehind", None)
    meta.setdefault("sources", [])
    data = {key: page[key] if key in page else [] for key in ARRAYS}
    data["meta"] = meta
    data["changes"] = page.get("changes") if isinstance(page.get("changes"), list) else []
    data["smaller"] = page.get("smaller") if isinstance(page.get("smaller"), dict) else {"count": 0, "since": None, "text": None}
    _write_docs(found, page, facts, markdown, site)
    data["risks"] = page.get("risks") if isinstance(page.get("risks"), list) else []
    for name, text in _files(data).items():
        _write_text(os.path.join(site, "data", name), text)
    day_data, day_meta = dict(data), dict(meta)
    day_meta["snapshot"] = True
    day_data["meta"] = day_meta
    for name, text in _files(day_data).items():
        _write_text(os.path.join(site, "days", today, "data", name), text)
    home = os.path.join(P.paths()["home"], "site")
    rows = _project_list(found, meta, len(data["waiting"]) if isinstance(data["waiting"], list) else 0, home)
    _write_text(os.path.join(home, "projects.js"), "window.BOARD_PROJECTS = %s;\n" % _js_value(rows))
    return page
