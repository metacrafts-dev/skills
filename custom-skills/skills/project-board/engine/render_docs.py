"""The document bodies of one project: which data files exist, what they hold, and what has gone."""
import hashlib
import json
import os
import re
import tempfile
import time

from . import project as P, safe

ID = re.compile(r"^[A-Za-z0-9_-]+$")
MERMAID = re.compile(r"(?:`{3,}|~{3,})\s*mermaid\b", re.I)
STATE = "docs.json"
RULES_STATE = "docs.rules.json"


def write_text(path, text):
    """Write a file through a temp file and a rename, only when its content changed; True when it did."""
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
        _unlink(tmp)
        raise
    return True


def doc_text(doc_id, body):
    """The data file of one document body."""
    return ("window.BOARD = window.BOARD || {};\nwindow.BOARD.doc = window.BOARD.doc || {};\n"
            "window.BOARD.doc[%s] = %s;\n" % (json.dumps(doc_id, ensure_ascii=False),
                                              json.dumps(body, ensure_ascii=False).replace("</", "<\\/")))


def runbook(page, facts):
    """page-data.md `docs` with the generated runbook in it, as (entries, markdown or None)."""
    entries = list(page.get("docs")) if isinstance(page.get("docs"), list) else []
    book = facts.get("runbook") if isinstance(facts, dict) else None
    markdown = book.get("markdown") if isinstance(book, dict) and isinstance(book.get("markdown"), str) else None
    if not (markdown and markdown.strip()):
        return entries, None
    title = next((line[2:].strip() for line in markdown.splitlines() if line.startswith("# ")), "Build, run, serve and test")
    line = next((text.strip() for text in markdown.splitlines() if text.strip() and not text.startswith(("#", "```", "~~~"))), "")
    fresh = {"id": "how-to-run", "title": title, "purpose": "runbook", "line": line[:180], "path": None, "ref": None,
             "updated": None, "risky": False, "url": None}
    for index, doc in enumerate(entries):
        if isinstance(doc, dict) and doc.get("purpose") == "runbook" and not doc.get("path") and not doc.get("ref"):
            fresh.update({key: doc.get(key) for key in ("title", "line", "updated", "risky") if doc.get(key) is not None})
            fresh["id"] = "how-to-run"
            entries[index] = fresh
            return entries, markdown
    return entries + [fresh], markdown


def sources(facts):
    """The rows of the facts that carry a body, by id and by (ref, path): documents, lessons and reports."""
    by_id, by_path = {}, {}
    for key in ("docs", "lessons", "reports"):
        holder = facts.get(key) if isinstance(facts, dict) else None
        rows = holder.get(key) if isinstance(holder, dict) and isinstance(holder.get(key), list) else []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if row.get("id"):
                by_id.setdefault(str(row["id"]), row)
            if row.get("ref") or row.get("path"):
                by_path.setdefault((str(row.get("ref") or ""), str(row.get("path") or "")), row)
    return by_id, by_path


def _unlink(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def _docs_failed(page):
    meta = page.get("meta") if isinstance(page, dict) and isinstance(page.get("meta"), dict) else {}
    rows = meta.get("sources") if isinstance(meta.get("sources"), list) else []
    return any(isinstance(row, dict) and row.get("name") == "docs" and row.get("ok") is False for row in rows)


def _js_value(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return raw.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _keep_day_lists(site, keep):
    """Drop documents that are no longer allowed from every day copy's docs.js list."""
    days_dir = os.path.join(site, "days")
    try:
        names = os.listdir(days_dir)
    except OSError:
        return
    for name in names:
        path = os.path.join(days_dir, name, "data", "docs.js")
        try:
            with open(path, "r", encoding="utf-8") as handle:
                text = handle.read()
        except OSError:
            continue
        prefix = "window.BOARD.docs = "
        found_row = None
        for line in text.splitlines():
            if line.startswith(prefix):
                try:
                    found_row = json.loads(line[len(prefix):].rstrip().rstrip(";"))
                except ValueError:
                    found_row = None
                break
        if not isinstance(found_row, list):
            continue
        filtered = [row for row in found_row if isinstance(row, dict) and str(row.get("id")) in keep]
        if len(filtered) != len(found_row):
            write_text(path, "window.BOARD = window.BOARD || {};\nwindow.BOARD.docs = %s;\n" % _js_value(filtered))


def write(found, page, facts, markdown, site, deny=None, timeout=None):
    """Make data/docs/<id>.js for every document of this refresh; a document that is gone loses its file.

    Bodies are read from git by blob, so the same blob is never read twice. Returns the risks found
    on the way as (what, why, label).
    """
    deadline = time.monotonic() + timeout if timeout is not None else None
    by_id, by_path = sources(facts)
    entries = [d for d in page.get("docs", []) if isinstance(d, dict) and isinstance(d.get("id"), str) and ID.match(d["id"])
               and not safe.denied(str(d.get("path") or ""), deny)]
    state_path = os.path.join(found.state_dir, STATE)
    rules_path = os.path.join(found.state_dir, RULES_STATE)
    old = P.read_json(state_path, {})
    old = old if isinstance(old, dict) else {}
    saved = P.read_json(rules_path, None)
    old_rules = saved.get("rules") if isinstance(saved, dict) else None
    same_rules = old_rules == safe.RULES
    if not same_rules:
        old = {}
    failed = _docs_failed(page)
    fresh, pending, needed, risks = dict(old), [], [], []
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
        left = None if deadline is None else deadline - time.monotonic()
        if left is not None and left <= 0:
            raise TimeoutError("out of time before render")
        cap = max(0.05, left) if left is not None else 40
        try:
            from . import mdtext
            blobs = mdtext.read_blobs(found, needed, timeout=cap)
        except Exception:
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("out of time before render")
            blobs = {}
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError("out of time before render")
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
            if not failed:
                _unlink(path)
                fresh.pop(doc_id, None)
                risks.append(("A document is hidden", "it looks like a secret", doc_id))
            continue
        write_text(path, doc_text(doc_id, body))
        fresh[doc_id] = marker
    if needs_mermaid:
        try:
            from . import fetchlib
            fetchlib.mermaid(found)
        except Exception:
            pass
    listed = {doc["id"] for doc in entries}
    if not failed:
        for doc_id in [key for key in fresh if key not in listed]:
            _unlink(os.path.join(target_dir, doc_id + ".js"))
            fresh.pop(doc_id)
        try:
            names = os.listdir(target_dir)
        except OSError:
            names = []
        for name in names:
            if name.endswith(".js") and name[:-3] not in listed:
                _unlink(os.path.join(target_dir, name))
        _keep_day_lists(site, set(fresh))
    if not failed and fresh != P.read_json(state_path, {}):
        P.write_json(state_path, fresh)
    if not failed and old_rules != safe.RULES:
        P.write_json(rules_path, {"rules": safe.RULES})
    return risks


def sweep(site):
    """Take away the temp files of a refresh that was killed: only a refresh writes here, and one at a time."""
    for root, _folders, names in os.walk(site):
        for name in names:
            if name.startswith(".tmp-"):
                _unlink(os.path.join(root, name))
