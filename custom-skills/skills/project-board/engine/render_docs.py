"""The document bodies of one project: which data files exist, what they hold, and what has gone."""
import hashlib, json, os, re, stat, time
from . import filecap as F, project as P, safe

ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
MERMAID = re.compile(r"(?:\x60{3,}|~{3,})\s*mermaid\b", re.I)
STATE, RULES_STATE = "docs.json", "docs.rules.json"
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SiteError = F.SiteError
write_text, write_bytes = F.write_text, F.write_bytes


def doc_text(doc_id, body):
    """The data file of one document body."""
    return ("window.BOARD = window.BOARD || {};\nwindow.BOARD.doc = window.BOARD.doc || {};\n"
            "window.BOARD.doc[%s] = %s;\n" % (json.dumps(doc_id, ensure_ascii=False),
                                              json.dumps(body, ensure_ascii=False).replace("</", "<\\/")))


def runbook(page, facts):
    """page-data.md docs with the generated runbook in it, as (entries, markdown or None)."""
    entries = list(page.get("docs")) if isinstance(page.get("docs"), list) else []
    book = facts.get("runbook") if isinstance(facts, dict) else None
    markdown = book.get("markdown") if isinstance(book, dict) and isinstance(book.get("markdown"), str) else None
    if not (markdown and markdown.strip()): return entries, None
    title = next((line[2:].strip() for line in markdown.splitlines() if line.startswith("# ")), "Build, run, serve and test")
    line = next((t.strip() for t in markdown.splitlines() if t.strip() and not t.startswith(("#", "\x60\x60\x60", "~~~"))), "")
    fresh = {"id": "how-to-run", "title": title, "purpose": "runbook", "line": line[:180], "path": None, "ref": None,
             "updated": None, "risky": False, "url": None}
    old, kept = None, []
    for doc in entries:
        if isinstance(doc, dict) and doc.get("purpose") == "runbook" and not doc.get("path") and not doc.get("ref"):
            if old is None: old = doc
            continue
        kept.append(doc)
    if old:
        fresh.update({k: old.get(k) for k in ("title", "line", "risky") if old.get(k) is not None})
        fresh["id"] = "how-to-run"
    position = next((i for i, doc in enumerate(kept) if isinstance(doc, dict) and doc.get("purpose") == "runbook"), 0)
    kept.insert(position, fresh)
    return kept, markdown


def sources(facts):
    """The rows of the facts that carry a body, by id and by (ref, path): documents, lessons and reports."""
    by_id, by_path = {}, {}
    for key in ("docs", "lessons", "reports"):
        holder = facts.get(key) if isinstance(facts, dict) else None
        rows = holder.get(key) if isinstance(holder, dict) and isinstance(holder.get(key), list) else []
        for row in rows:
            if not isinstance(row, dict): continue
            if row.get("id"): by_id.setdefault(str(row["id"]), row)
            if row.get("ref") or row.get("path"):
                by_path.setdefault((str(row.get("ref") or ""), str(row.get("path") or "")), row)
    return by_id, by_path


def _docs_state(page, docs_off=None):
    if docs_off is True: return False, True
    meta = page.get("meta") if isinstance(page, dict) and isinstance(page.get("meta"), dict) else {}
    rows = meta.get("sources") if isinstance(meta.get("sources"), list) else []
    row = next((r for r in rows if isinstance(r, dict) and r.get("name") == "docs"), None)
    if not isinstance(row, dict) or row.get("ok") is not False: return False, False
    note = str(row.get("note") or "").strip().lower()
    if "switched off" in note or note == "not read": return False, True
    return True, False


def _denied_ids(page, facts, deny):
    rows = []
    if isinstance(page, dict) and isinstance(page.get("docs"), list): rows.extend(page["docs"])
    if isinstance(facts, dict):
        for key in ("docs", "lessons", "reports"):
            holder = facts.get(key)
            if isinstance(holder, dict) and isinstance(holder.get(key), list): rows.extend(holder[key])
    out = set()
    for row in rows:
        if not isinstance(row, dict): continue
        did, path = row.get("id"), row.get("path")
        if isinstance(did, str) and ID.match(did) and isinstance(path, str) and path and safe.denied(path, deny):
            out.add(did)
    return out


def _js_value(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return raw.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _keep_day_lists(site, keep, days_fd=None):
    """Drop documents that are no longer allowed from every day copy's docs.js list."""
    own = days_fd is None
    if own:
        try: site_fd = F.open_site(site, False)
        except SiteError: return
        try:
            try: days_fd = F.child_dir(site_fd, "days", False, "days")
            except (OSError, SiteError): return
        finally: os.close(site_fd)
    try:
        try: names = os.listdir(days_fd)
        except OSError: return
        for name in names:
            if not isinstance(name, str) or not DAY.match(name): continue
            try: day_fd = F.child_dir(days_fd, name, False, "days/" + name)
            except (OSError, SiteError): continue
            try:
                try: data_fd = F.child_dir(day_fd, "data", False, "days/" + name + "/data")
                except (OSError, SiteError): continue
                try:
                    raw = F.read_in(data_fd, "docs.js")
                    if raw is None: continue
                    text = raw.decode("utf-8", "replace"); prefix = "window.BOARD.docs = "; found_row = None
                    for line in text.splitlines():
                        if line.startswith(prefix):
                            try: found_row = json.loads(line[len(prefix):].rstrip().rstrip(";"))
                            except ValueError: found_row = None
                            break
                    if not isinstance(found_row, list): continue
                    filtered = [row for row in found_row if isinstance(row, dict) and str(row.get("id")) in keep]
                    if len(filtered) != len(found_row):
                        F.write_in_folder(data_fd, "docs.js", "window.BOARD = window.BOARD || {};\nwindow.BOARD.docs = %s;\n" % _js_value(filtered))
                finally: os.close(data_fd)
            finally: os.close(day_fd)
    finally:
        if own: os.close(days_fd)


def _write_json_safe(path, data):
    F.write_text(path, json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n")


def write(found, page, facts, markdown, site, deny=None, timeout=None, docs_fd=None, days_fd=None, docs_off=None):
    """Make data/docs/<id>.js for every document of this refresh; gone, denied or secret bodies go."""
    own = docs_fd is None
    if own:
        site_fd = F.open_site(site)
        try: data_fd = F.child_dir(site_fd, "data", True, "data")
        finally: os.close(site_fd)
        try: docs_fd = F.child_dir(data_fd, "docs", True, "data/docs")
        finally: os.close(data_fd)
    try: return _write_docs(found, page, facts, markdown, site, deny, timeout, docs_fd, days_fd, docs_off)
    finally:
        if own: os.close(docs_fd)


def _write_docs(found, page, facts, markdown, site, deny, timeout, docs_fd, days_fd, docs_off):
    deadline = time.monotonic() + timeout if timeout is not None else None
    by_id, by_path = sources(facts)
    raw_rows = page.get("docs", []) if isinstance(page, dict) else []
    raw_rows = [d for d in raw_rows if isinstance(d, dict)] if isinstance(raw_rows, list) else []
    denied_ids = _denied_ids(page, facts, deny)
    entries = [d for d in raw_rows if isinstance(d.get("id"), str) and ID.match(d["id"])
               and not safe.denied(str(d.get("path") or ""), deny)]
    listed = {doc["id"] for doc in entries}
    failed, _off = _docs_state(page, docs_off)
    state_path, rules_path = os.path.join(found.state_dir, STATE), os.path.join(found.state_dir, RULES_STATE)
    old = P.read_json(state_path, {})
    old = old if isinstance(old, dict) else {}
    saved = P.read_json(rules_path, None)
    old_rules = saved.get("rules") if isinstance(saved, dict) else None
    if old_rules != safe.RULES: old = {}
    fresh = {k: v for k, v in old.items() if isinstance(k, str) and ID.match(k)}
    pending, needed, risks = [], [], []
    for doc in entries:
        doc_id = doc["id"]
        if doc_id == "how-to-run" and markdown is not None:
            digest = "generated:" + hashlib.sha256(markdown.encode("utf-8")).hexdigest()
            if old.get(doc_id) != digest or not F.regular_in(docs_fd, doc_id + ".js"):
                pending.append((doc_id, digest, markdown))
            continue
        source = by_id.get(doc_id) or by_path.get((str(doc.get("ref") or ""), str(doc.get("path") or ""))) or {}
        blob = source.get("blob") or doc.get("blob")
        if not isinstance(blob, str) or not blob: continue
        if old.get(doc_id) == blob and F.regular_in(docs_fd, doc_id + ".js"): continue
        if blob not in needed: needed.append(blob)
        pending.append((doc_id, blob, None))
    blobs = {}
    if needed:
        left = None if deadline is None else deadline - time.monotonic()
        if left is not None and left <= 0: raise TimeoutError("out of time before render")
        cap = max(0.05, left) if left is not None else 40
        try:
            from . import mdtext
            blobs = mdtext.read_blobs(found, needed, timeout=cap)
        except Exception:
            if deadline is not None and time.monotonic() >= deadline: raise TimeoutError("out of time before render")
            blobs = {}
        if deadline is not None and time.monotonic() >= deadline: raise TimeoutError("out of time before render")
    needs_mermaid = False
    for doc_id, marker, direct in pending:
        body = direct
        if body is None:
            data = blobs.get(marker)
            if data is None: continue
            try: body = data.decode("utf-8")
            except UnicodeDecodeError: continue
        if MERMAID.search(body): needs_mermaid = True
        name = doc_id + ".js"
        if safe.looks_secret(body):
            if not failed:
                F.unlink_in(docs_fd, name); fresh.pop(doc_id, None)
                risks.append(("A document is hidden", "it looks like a secret", doc_id))
            continue
        F.write_in_folder(docs_fd, name, doc_text(doc_id, body))
        fresh[doc_id] = marker
    if needs_mermaid:
        try:
            from . import fetchlib
            got_mermaid = fetchlib.mermaid(found)
        except Exception:
            got_mermaid = False
        if not got_mermaid:
            risks.append(("The diagram program could not be checked",
                          "the download failed or the file did not match its checksum", None))
    if failed:
        wanted = {doc_id + ".js" for doc_id in denied_ids if ID.match(doc_id)}
        if wanted:
            try: names = os.listdir(docs_fd)
            except OSError: names = []
            for name in names:
                if isinstance(name, str) and name in wanted:
                    F.unlink_in(docs_fd, name); fresh.pop(name[:-3], None)
            _keep_day_lists(site, set(fresh), days_fd)
    else:
        try: names = os.listdir(docs_fd)
        except OSError: names = []
        for name in names:
            if isinstance(name, str) and name.endswith(".js") and name[:-3] not in listed:
                F.unlink_in(docs_fd, name)
        for key in [key for key in fresh if key not in listed]: fresh.pop(key, None)
        _keep_day_lists(site, set(fresh), days_fd)
    saved_state = P.read_json(state_path, {})
    saved_state = saved_state if isinstance(saved_state, dict) else {}
    if failed:
        if denied_ids: _write_json_safe(state_path, fresh)
    else:
        if fresh != saved_state: _write_json_safe(state_path, fresh)
        if old_rules != safe.RULES: _write_json_safe(rules_path, {"rules": safe.RULES})
    return risks


def _sweep_fd(fd):
    try: names = os.listdir(fd)
    except OSError: return
    for name in names:
        if name.startswith(".tmp-"): F.unlink_in(fd, name); continue
        try: info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except OSError: continue
        if stat.S_ISDIR(info.st_mode):
            try: child = os.open(name, F._DIR, dir_fd=fd)
            except OSError: continue
            try: _sweep_fd(child)
            finally: os.close(child)


def sweep(site):
    """Take away the temp files of a refresh that was killed: only a refresh writes here, and one at a time."""
    try: fd = F.open_site(site, False)
    except SiteError: return
    try: _sweep_fd(fd)
    finally: os.close(fd)
