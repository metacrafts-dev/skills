"""Fixes round 3: render document reconciliation, rules, denied docs and projects list."""
import json
import os
from unittest import mock

from tests.base import BoardTest, fake
from engine import project, render, safe


class _Base(BoardTest):
    def put(self, repo, path, content):
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        mode = "wb" if isinstance(content, bytes) else "w"
        kwargs = {} if isinstance(content, bytes) else {"encoding": "utf-8"}
        with open(full, mode, **kwargs) as handle:
            handle.write(content)

    def commit(self, repo, message="add"):
        self._git(repo, "add", "-A")
        self._git(repo, "commit", "-q", "-m", message)

    def add(self, repo, files):
        for path, text in files.items():
            self.put(repo, path, text)
        self.commit(repo)

    def proj(self, repo):
        return project.find(repo)

    def stamp(self, minutes_ago=10):
        moment = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes_ago)
        return moment.isoformat(timespec="seconds")


def page(now="2026-01-01T00:00:00+00:00", **over):
    data = {"meta": {"project": "Demo", "slug": None, "snapshot": False, "generated": now, "recordAt": now,
                     "recordBehind": None, "sources": [], "days": []},
            "waiting": [], "guesses": [], "carrying": [], "decided": [], "lanes": [], "parts": [], "now": [],
            "changes": [], "smaller": {"count": 0, "since": None, "text": None}, "risks": [], "lists": [],
            "tests": [], "notes": [], "docs": []}
    data.update(over)
    return data


def read_assign(path, key):
    prefix = "window.BOARD.%s = " % key
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle.read().splitlines():
            if line.startswith(prefix):
                return json.loads(line[len(prefix):].rstrip(";"))
    raise AssertionError("%s not found in %s" % (key, path))


class RenderDocsTest(_Base):
    def found(self, repo):
        item = self.proj(repo)
        project.register(item, "tester")
        return item

    def test_gone_doc_removed_from_bodies_cache_and_day_lists(self):
        repo = self.repo()
        self.add(repo, {"docs/a.md": "# A\n\nThe first document has a useful sentence.\n",
                        "docs/b.md": "# B\n\nThe second document has a useful sentence.\n"})
        found = self.found(repo)
        rows = [{"id": name, "title": name, "purpose": "guide", "line": None, "path": "docs/%s.md" % name, "ref": "main",
                 "blob": self._git(repo, "rev-parse", "HEAD:docs/%s.md" % name).strip(), "updated": None, "risky": False}
                for name in ("a", "b")]
        facts = {"docs": {"docs": rows, "hidden": []}}
        render.write(found, page(docs=rows), {}, facts)
        target = os.path.join(found.site_dir, "data", "docs")
        self.assertEqual(sorted(os.listdir(target)), ["a.js", "b.js"])
        old_day = os.path.join(found.site_dir, "days", "2026-01-01", "data")
        os.makedirs(old_day, exist_ok=True)
        with open(os.path.join(old_day, "docs.js"), "w", encoding="utf-8") as handle:
            handle.write("window.BOARD = window.BOARD || {};\nwindow.BOARD.docs = %s;\n"
                         % json.dumps([{"id": "a", "title": "A"}, {"id": "b", "title": "B"}]))
        render.write(found, page(docs=rows[:1]), {}, {"docs": {"docs": rows[:1], "hidden": []}})
        self.assertEqual(sorted(os.listdir(target)), ["a.js"])
        self.assertEqual(sorted(project.read_json(os.path.join(found.state_dir, "docs.json"))), ["a"])
        day_ids = [d["id"] for d in read_assign(os.path.join(old_day, "docs.js"), "docs")]
        self.assertEqual(day_ids, ["a"])

    def test_rules_number_change_rechecks_every_body(self):
        repo = self.repo()
        self.add(repo, {"docs/a.md": "# A\n\nA good body sentence that has no secret at first.\n"})
        found = self.found(repo)
        blob = self._git(repo, "rev-parse", "HEAD:docs/a.md").strip()
        rows = [{"id": "a", "title": "A", "purpose": "guide", "line": None, "path": "docs/a.md", "ref": "main",
                 "blob": blob, "updated": None, "risky": False}]
        facts = {"docs": {"docs": rows, "hidden": []}}
        with mock.patch.object(safe, "RULES", 1, create=True), mock.patch.object(safe, "looks_secret", return_value=None):
            render.write(found, page(docs=rows), {}, facts)
        target = os.path.join(found.site_dir, "data", "docs", "a.js")
        self.assertTrue(os.path.isfile(target))
        secret = lambda text: "credential" if isinstance(text, str) and "good body sentence" in text else None
        with mock.patch.object(safe, "RULES", 2, create=True), mock.patch.object(safe, "looks_secret", side_effect=secret):
            result = render.write(found, page(docs=rows), {}, facts)
        self.assertFalse(os.path.exists(target))
        self.assertTrue(any(r["what"] == "A document is hidden" for r in result["risks"]))
        self.assertNotIn("a", project.read_json(os.path.join(found.state_dir, "docs.json")))

    def test_failed_docs_source_deletes_nothing(self):
        repo = self.repo()
        self.add(repo, {"docs/a.md": "# A\n\nThe first document has a useful sentence.\n",
                        "docs/b.md": "# B\n\nThe second document has a useful sentence.\n"})
        found = self.found(repo)
        rows = [{"id": name, "title": name, "purpose": "guide", "line": None, "path": "docs/%s.md" % name, "ref": "main",
                 "blob": self._git(repo, "rev-parse", "HEAD:docs/%s.md" % name).strip(), "updated": None, "risky": False}
                for name in ("a", "b")]
        facts = {"docs": {"docs": rows, "hidden": []}}
        render.write(found, page(docs=rows), {}, facts)
        target = os.path.join(found.site_dir, "data", "docs")
        failed = page(docs=rows[:1], meta={"project": "Demo", "slug": None, "snapshot": False,
                                           "generated": "2026-01-01T00:00:00+00:00", "recordAt": None,
                                           "recordBehind": None, "days": [],
                                           "sources": [{"name": "docs", "at": None, "ok": False, "note": "boom"}]})
        render.write(found, failed, {}, {"docs": {"docs": rows[:1], "hidden": []}})
        self.assertEqual(sorted(os.listdir(target)), ["a.js", "b.js"])
        self.assertEqual(sorted(project.read_json(os.path.join(found.state_dir, "docs.json"))), ["a", "b"])

    def test_denied_doc_removed_and_meta_denied_docs_and_projects_waiting(self):
        repo = self.repo()
        self.add(repo, {"docs/a.md": "# A\n\nThe first document has a useful sentence.\n",
                        "docs/b.md": "# B\n\nThe second document has a useful sentence.\n"})
        found = self.found(repo)
        rows = [{"id": name, "title": name, "purpose": "guide", "line": None, "path": "docs/%s.md" % name, "ref": "main",
                 "blob": self._git(repo, "rev-parse", "HEAD:docs/%s.md" % name).strip(), "updated": None, "risky": False}
                for name in ("a", "b")]
        render.write(found, page(docs=rows), {}, {"docs": {"docs": rows, "hidden": []}})
        other = self.found(self.repo("other"))
        other_site = os.path.join(self.home, "site", other.slug, "data")
        os.makedirs(other_site, exist_ok=True)
        with open(os.path.join(other_site, "meta.js"), "w", encoding="utf-8") as handle:
            handle.write('window.BOARD = window.BOARD || {};\nwindow.BOARD.meta = {"project":"Other","generated":"x"};\n')
        with open(os.path.join(other_site, "waiting.js"), "w", encoding="utf-8") as handle:
            handle.write("window.BOARD = window.BOARD || {};\nwindow.BOARD.waiting = %s;\n"
                         % json.dumps([{"id": "1", "later": False}, {"id": "2", "later": True},
                                       {"id": "3", "later": False}, {"id": "4"}]))
        meta = page(docs=rows[:1])["meta"]
        meta["deniedDocs"] = 3
        render.write(found, page(docs=rows[:1], meta=meta), {},
                     {"docs": {"docs": rows[:1], "hidden": [], "deniedCount": 3}})
        self.assertEqual(sorted(os.listdir(os.path.join(found.site_dir, "data", "docs"))), ["a.js"])
        written_meta = read_assign(os.path.join(found.site_dir, "data", "meta.js"), "meta")
        self.assertEqual(written_meta["deniedDocs"], 3)
        text = open(os.path.join(self.home, "site", "projects.js"), encoding="utf-8").read()
        rows = json.loads(text.split(" = ", 1)[1].rstrip().rstrip(";"))
        by_slug = {r["slug"]: r for r in rows}
        self.assertEqual(by_slug[other.slug]["waiting"], 3)
        self.assertEqual(by_slug[found.slug]["waiting"], 0)
