"""Write the data files, document bodies, day copies and static pages of one project."""
import copy, datetime, json, os, re, stat, time
from . import VERSION, filecap as F, project as P, safe, vtuple
from .render_docs import doc_text, runbook as _docs, sweep as _sweep, write as _write_docs, write_bytes as _write_bytes, write_text as _write_text
HIDDEN = safe.HIDDEN
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ARRAYS = ("waiting", "guesses", "carrying", "decided", "lanes", "parts", "architecture", "now", "risks", "lists", "tests", "notes", "docs")
def _js_value(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return raw.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
def _clean(value, hits=None):
    cleaned, found = safe.clean(value)
    if hits is not None:
        hits.extend(found)
    return cleaned
def _no_login(value):
    if isinstance(value, str):
        return safe.no_login(value)
    if isinstance(value, list):
        return [_no_login(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_no_login(item) for item in value)
    if isinstance(value, dict):
        return {safe.no_login(key) if isinstance(key, str) else key: _no_login(item) for key, item in value.items()}
    return value
def _data_text(assignments):
    return "\n".join(["window.BOARD = window.BOARD || {};"] +
                      ["window.BOARD.%s = %s;" % (k, _js_value(v)) for k, v in assignments]) + "\n"
def _files(data):
    out = {key + ".js": _data_text([(key, data[key])]) for key in
           ("meta", "waiting", "guesses", "carrying", "decided", "lanes", "parts", "architecture", "now", "risks", "lists", "tests", "notes", "docs")}
    out["changes.js"] = _data_text([("changes", data["changes"]), ("smaller", data["smaller"])])
    return out
def _day_dirs(site, days_fd=None):
    own = days_fd is None
    if own:
        try: site_fd = F.open_site(site, False)
        except F.SiteError: return []
        try:
            try: days_fd = F.child_dir(site_fd, "days", False, "days")
            except (OSError, F.SiteError): return []
        finally: os.close(site_fd)
    try:
        try: names = os.listdir(days_fd)
        except OSError: return []
        out = []
        for name in names:
            if DAY.match(name):
                try: info = os.stat(name, dir_fd=days_fd, follow_symlinks=False)
                except OSError: continue
                if stat.S_ISDIR(info.st_mode): out.append(name)
        return sorted(out)
    finally:
        if own: os.close(days_fd)
def _open_days(site):
    try: site_fd = F.open_site(site, False)
    except F.SiteError: return None
    try:
        try: return F.child_dir(site_fd, "days", False, "days")
        except (OSError, F.SiteError): return None
    finally: os.close(site_fd)
def _prune_days(site, today, days_fd=None):
    own = days_fd is None
    if own:
        days_fd = _open_days(site)
        if days_fd is None: return []
    try:
        dirs = _day_dirs(site, days_fd)
        keep = 89 if today not in dirs else 90
        while len(dirs) > keep: F.remove_dir(days_fd, dirs.pop(0))
        return [n for n in reversed(dirs) if n != today]
    finally:
        if own: os.close(days_fd)
def _skill_root():
    return os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
def _copy_tree(source, target):
    for root, _folders, names in os.walk(source):
        rel = os.path.relpath(root, source)
        dest = target if rel == "." else os.path.join(target, rel)
        for name in names:
            with open(os.path.join(root, name), "rb") as handle: data = handle.read()
            _write_bytes(os.path.join(dest, name), data)
def _sync_pages(found):
    """Copy the pages when they are missing or were copied by an older version; the pages of a newer version stay.
    Each project's page folder names in app/version.txt the version it was copied from."""
    root, home = _skill_root(), P.paths()["home"]
    page_dir, site = os.path.join(root, "page"), os.path.join(home, "site")
    info_path = os.path.join(home, "engine.json")
    info = P.read_json(info_path, None)
    info = info if isinstance(info, dict) else {}
    if vtuple(info.get("version")) > vtuple(VERSION):
        return  # a newer engine owns the pages: an older one copies nothing over them and does not lower the version
    mark = os.path.join(found.site_dir, "app", "version.txt")
    try:
        with open(mark, "r", encoding="utf-8") as handle: copied = handle.read().strip()
    except OSError:
        copied = ""
    needed = [os.path.join(site, "index.html"), os.path.join(site, "app", "list.js"), os.path.join(site, "fonts", "OFL.txt"),
              os.path.join(found.site_dir, "index.html"), os.path.join(found.site_dir, "app", "core.js"),
              os.path.join(found.site_dir, "fonts", "OFL.txt")]
    if copied == VERSION and all(os.path.isfile(path) for path in needed):
        return
    for name in sorted(os.listdir(page_dir)):
        path = os.path.join(page_dir, name)
        if name.endswith(".html") and name != "list.html" and os.path.isfile(path):
            with open(path, "rb") as handle: data = handle.read()
            _write_bytes(os.path.join(found.site_dir, name), data)
    for name in ("app", "lib", "fonts"):
        if os.path.isdir(os.path.join(page_dir, name)):
            _copy_tree(os.path.join(page_dir, name), os.path.join(found.site_dir, name))
    list_html = os.path.join(page_dir, "list.html")
    if os.path.isfile(list_html):
        with open(list_html, "rb") as handle: data = handle.read()
        _write_bytes(os.path.join(site, "index.html"), data)
    for name in ("app", "fonts"):
        if os.path.isdir(os.path.join(page_dir, name)):
            _copy_tree(os.path.join(page_dir, name), os.path.join(site, name))
    _write_text(mark, VERSION + "\n")
    info["version"] = VERSION
    info.setdefault("path", root)
    info.setdefault("timer", None)
    _write_text(info_path, json.dumps(info, sort_keys=True, indent=2, ensure_ascii=False) + "\n")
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
def _waiting_count(rows):
    return sum(1 for row in rows if not (isinstance(row, dict) and row.get("later"))) if isinstance(rows, list) else 0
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
                     "waiting": _waiting_count(waiting), "generated": other.get("generated")})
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
def _left(deadline):
    if deadline is None:
        return None
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("out of time before render")
    return left

def _settings_off(record):
    settings = record.get("board.json") if isinstance(record, dict) and isinstance(record.get("board.json"), dict) else {}
    adapters = settings.get("adapters") if isinstance(settings.get("adapters"), dict) else {}
    docs = adapters.get("docs") if isinstance(adapters.get("docs"), dict) else {}
    return docs.get("on") is False
def _open_site_folders(site):
    fds, errors = {}, []
    try: fds["site"] = F.open_site(site)
    except F.SiteError as exc:
        errors.append(str(exc)); return fds, errors
    sf = fds["site"]
    fds["data"] = fds["docs"] = fds["days"] = None
    for key, parent, name, label in (("data", sf, "data", "data"), ("days", sf, "days", "days")):
        try: fds[key] = F.child_dir(parent, name, False, label)
        except FileNotFoundError: pass
        except F.SiteError as exc: errors.append(str(exc))
    if fds["data"] is not None:
        try: fds["docs"] = F.child_dir(fds["data"], "docs", False, "data/docs")
        except FileNotFoundError: pass
        except F.SiteError as exc: errors.append(str(exc))
    if not errors:
        for key, parent, name, label in (("data", sf, "data", "data"), ("days", sf, "days", "days")):
            if fds[key] is None:
                try: fds[key] = F.child_dir(parent, name, True, label)
                except F.SiteError as exc: errors.append(str(exc))
        if fds["data"] is not None and fds["docs"] is None:
            try: fds["docs"] = F.child_dir(fds["data"], "docs", True, "data/docs")
            except F.SiteError as exc: errors.append(str(exc))
    return fds, errors
def _write_bound(folder, fd, items):
    key = F.bind_folder(folder, fd)
    try:
        for name, text in items: _write_text(os.path.join(folder, name), text)
    finally: F.unbind_folder(key)
def write(found, page, record, facts, timeout=None):
    """Write everything under site/<slug>/ for one refresh; timeout is how many seconds this may take."""
    if timeout is not None and timeout <= 0: raise TimeoutError("out of time before render")
    deadline = time.monotonic() + timeout if timeout is not None else None
    raw = copy.deepcopy(page if isinstance(page, dict) else {})
    raw["docs"], markdown = _docs(raw, facts)
    raw = _no_login(raw)
    page, hits = safe.clean(raw)
    if hits: _add_risk(page, "A text was hidden", "looks like a secret")
    site = found.site_dir
    os.makedirs(site, exist_ok=True)
    _left(deadline)
    settings = record.get("board.json") if isinstance(record, dict) and isinstance(record.get("board.json"), dict) else {}
    deny = settings.get("denyPaths") if isinstance(settings, dict) else None
    fds, errors = _open_site_folders(site)
    data_fd, docs_fd, days_fd = fds.get("data"), fds.get("docs"), fds.get("days")
    unsafe = bool(errors)
    if unsafe: _add_risk(page, "A site folder is not safe", "; ".join(errors))
    today = datetime.datetime.now().astimezone().date().isoformat()
    try:
        days = []
        if not unsafe:
            try: _sync_pages(found)
            except F.SiteError as exc:
                _add_risk(page, "A site folder is not safe", str(exc)); unsafe = True
            if not unsafe: days = _prune_days(site, today, days_fd)
        meta = dict(page.get("meta") if isinstance(page.get("meta"), dict) else {})
        meta.update({"slug": found.slug, "snapshot": False, "days": days})
        if not meta.get("project"): meta["project"] = found.name
        meta.setdefault("generated", P.now())
        meta.setdefault("recordAt", None); meta.setdefault("recordBehind", None)
        meta.setdefault("sources", []); meta.setdefault("deniedDocs", 0)
        page["meta"] = meta
        data = {key: page[key] if key in page else [] for key in ARRAYS}
        data["meta"] = meta
        data["changes"] = page.get("changes") if isinstance(page.get("changes"), list) else []
        data["smaller"] = page.get("smaller") if isinstance(page.get("smaller"), dict) else {"count": 0, "since": None, "text": None}
        doc_risks = []
        if not unsafe:
            try:
                doc_risks = list(_write_docs(found, page, facts, markdown, site, deny=deny, timeout=_left(deadline),
                                             docs_fd=docs_fd, days_fd=days_fd, docs_off=_settings_off(record)))
            except F.SiteError as exc:
                _add_risk(page, "A site folder is not safe", str(exc)); unsafe = True
        doc_paths = {str(doc.get("id")): str(doc.get("path") or doc.get("title") or doc.get("id"))
                     for doc in (page.get("docs") if isinstance(page.get("docs"), list) else [])
                     if isinstance(doc, dict) and doc.get("id")}
        hidden_ids = [label for what, why, label in doc_risks if what == "A document is hidden" and label]
        if hidden_ids:
            hidden = set(hidden_ids)
            if isinstance(page.get("docs"), list):
                page["docs"] = [doc for doc in page["docs"] if not (isinstance(doc, dict) and doc.get("id") in hidden)]
            paths = [doc_paths.get(doc_id) or doc_id for doc_id in hidden_ids]
            if len(paths) == 1:
                _add_risk(page, "A document is hidden", paths[0])
            else:
                why = ", ".join(paths[:5]) + (" and %d more" % (len(paths) - 5) if len(paths) > 5 else "")
                _add_risk(page, "%d documents are hidden because they look like they hold a secret" % len(paths), why)
        for what, why, label in doc_risks:
            if what != "A document is hidden": _add_risk(page, what, why, label)
        data["docs"] = page["docs"] if isinstance(page.get("docs"), list) else []
        data["risks"] = page.get("risks") if isinstance(page.get("risks"), list) else []
        _left(deadline)
        if data_fd is not None:
            _write_bound(os.path.join(site, "data"), data_fd, _files(data).items())
        if not unsafe and data_fd is not None and days_fd is not None:
            try:
                today_fd = F.child_dir(days_fd, today, True, "days/" + today)
                try: day_data = F.child_dir(today_fd, "data", True, "days/" + today + "/data")
                finally: os.close(today_fd)
                try:
                    day_data_obj, day_meta = dict(data), dict(meta)
                    day_meta["snapshot"] = True; day_data_obj["meta"] = day_meta
                    _write_bound(os.path.join(site, "days", today, "data"), day_data,
                                 _files(day_data_obj).items())
                finally: os.close(day_data)
            except F.SiteError as exc:
                _add_risk(page, "A site folder is not safe", str(exc))
                data["risks"] = page.get("risks") if isinstance(page.get("risks"), list) else []
                if data_fd is not None:
                    _write_bound(os.path.join(site, "data"), data_fd,
                                 [("risks.js", _data_text([("risks", data["risks"])]))])
        if not unsafe:
            _sweep(site)
            home = os.path.join(P.paths()["home"], "site")
            rows = _project_list(found, meta, _waiting_count(data["waiting"]), home)
            _write_text(os.path.join(home, "projects.js"), "window.BOARD_PROJECTS = %s;\n" % _js_value(rows))
        return page
    finally:
        for fd in fds.values():
            if fd is not None:
                try: os.close(fd)
                except OSError: pass
