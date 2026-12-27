"""Tests for engine.render."""
import datetime, json, os
from unittest import mock
from tests.base import BoardTest, SKILL_ROOT, fake
from engine import VERSION, mdtext, project, render
TODAY = lambda: datetime.datetime.now().astimezone().date().isoformat()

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

class RenderTest(BoardTest):
    def found(self, repo):
        item = project.find(repo)
        project.register(item, "tester")
        return item

    def commit(self, repo, path, text):
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as handle:
            handle.write(text)
        self._git(repo, "add", "-A")
        self._git(repo, "commit", "-q", "-m", "add " + path)

    def test_writes_data_pages_runbook_days_and_list(self):
        repo = self.repo()
        found = self.found(repo)
        site = found.site_dir
        old_root = os.path.join(site, "days")
        start = datetime.date(2000, 1, 1)
        for i in range(100):
            os.makedirs(os.path.join(old_root, (start + datetime.timedelta(days=i)).isoformat()))
        markdown = "# Build, run, serve and test\n\nRun the tests.\n"
        facts = {"docs": {"docs": [], "hidden": []}, "runbook": {"markdown": markdown, "from": []}}
        ask = "Fix </script> and line\u2028now"
        data = page(waiting=[{"id": "q1", "kind": "decision", "ask": ask, "asked": "2026-01-01T00:00:00+00:00"}],
                    docs=[{"id": "runbook", "title": "Build, run, serve and test", "purpose": "runbook",
                           "line": None, "path": None, "ref": None, "updated": None, "risky": False}])
        render.write(found, data, {}, facts)
        for name in ("index.html", "decisions.html", "documents.html", "roadmap.html"):
            self.assertTrue(os.path.isfile(os.path.join(site, name)), name)
        for folder in ("app", "lib", "fonts"):
            self.assertTrue(os.path.isdir(os.path.join(site, folder)), folder)
        self.assertEqual(read_assign(os.path.join(site, "data", "waiting.js"), "waiting")[0]["ask"], ask)
        raw = open(os.path.join(site, "data", "waiting.js"), "r", encoding="utf-8").read()
        self.assertTrue(raw.startswith("window.BOARD = window.BOARD || {};\n"))
        self.assertNotIn("</script", raw)
        self.assertIn("<\\/script", raw)
        self.assertIn("\\u2028", raw)
        self.assertNotIn("\u2028", raw)
        meta = read_assign(os.path.join(site, "data", "meta.js"), "meta")
        self.assertEqual(meta["slug"], found.slug)
        self.assertFalse(meta["snapshot"])
        self.assertNotIn(TODAY(), meta["days"])
        self.assertLessEqual(len(meta["days"]), 90)
        day_dirs = render._day_dirs(site)
        self.assertEqual(len(day_dirs), 90)
        self.assertNotIn("2000-01-01", day_dirs)
        day_meta = read_assign(os.path.join(site, "days", TODAY(), "data", "meta.js"), "meta")
        self.assertTrue(day_meta["snapshot"])
        self.assertFalse(os.path.isdir(os.path.join(site, "days", TODAY(), "data", "docs")))
        docs = read_assign(os.path.join(site, "data", "docs.js"), "docs")
        self.assertEqual([d["id"] for d in docs], ["how-to-run"])
        body = open(os.path.join(site, "data", "docs", "how-to-run.js"), "r", encoding="utf-8").read()
        self.assertIn("Run the tests.", body)
        top = self.home
        self.assertEqual(open(os.path.join(top, "site", "index.html"), encoding="utf-8").read(),
                         open(os.path.join(SKILL_ROOT, "page", "list.html"), encoding="utf-8").read())
        self.assertTrue(os.path.isfile(os.path.join(top, "site", "app", "list.js")))
        self.assertTrue(os.path.isfile(os.path.join(top, "site", "fonts", "OFL.txt")))
        with open(os.path.join(top, "site", "projects.js"), encoding="utf-8") as handle:
            text = handle.read()
        rows = json.loads(text.split(" = ", 1)[1].rstrip().rstrip(";"))
        self.assertEqual([(r["slug"], r["waiting"]) for r in rows], [(found.slug, 1)])

    def test_unchanged_refresh_only_meta_changes_and_only_new_blobs(self):
        repo = self.repo()
        self.commit(repo, "docs/good.md", "# Good\n\nA good body sentence.\n")
        blob = self._git(repo, "rev-parse", "HEAD:docs/good.md").strip()
        found = self.found(repo)
        docs = [{"id": "good", "title": "Good", "purpose": "guide", "line": "A good body sentence.",
                 "path": "docs/good.md", "ref": "main", "updated": None, "risky": False}]
        facts = {"docs": {"docs": [dict(docs[0], blob=blob)], "hidden": []}}
        render.write(found, page(docs=docs), {}, facts)
        data_dir = os.path.join(found.site_dir, "data")
        names = sorted(n for n in os.listdir(data_dir) if n.endswith(".js"))
        before = {n: open(os.path.join(data_dir, n), encoding="utf-8").read() for n in names}
        doc_path = os.path.join(data_dir, "docs", "good.js")
        stamp = os.stat(doc_path).st_mtime_ns
        with mock.patch.object(mdtext, "read_blobs", wraps=mdtext.read_blobs) as reader:
            render.write(found, page(now="2026-01-01T00:01:00+00:00", docs=docs), {}, facts)
            self.assertEqual(reader.call_count, 0)
        after = {n: open(os.path.join(data_dir, n), encoding="utf-8").read() for n in names}
        self.assertEqual([n for n in names if before[n] != after[n]], ["meta.js"])
        self.assertEqual(os.stat(doc_path).st_mtime_ns, stamp)
        self.assertIn("A good body sentence.", open(doc_path, encoding="utf-8").read())

    def test_secret_in_ticket_title_hidden_and_document_not_written(self):
        repo = self.repo()
        token = fake("ghp_", "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5")
        self.commit(repo, "docs/leak.md", "# Leak\n\nThe value is " + token + "\n")
        blob = self._git(repo, "rev-parse", "HEAD:docs/leak.md").strip()
        found = self.found(repo)
        docs = [{"id": "leak", "title": "Leak", "purpose": "guide", "line": "A document",
                 "path": "docs/leak.md", "ref": "main", "updated": None, "risky": False}]
        facts = {"docs": {"docs": [dict(docs[0], blob=blob)], "hidden": []},
                 "runbook": {"markdown": "# Build\n\nRun " + token + "\n", "from": []}}
        data = page(guesses=[{"title": "Ticket title: " + token, "why": "labelled", "label": "#1", "url": None}],
                    docs=docs)
        result = render.write(found, data, {}, facts)
        root = found.site_dir
        for folder, _dirs, names in os.walk(root):
            for name in names:
                path = os.path.join(folder, name)
                with open(path, "r", encoding="utf-8", errors="ignore") as handle:
                    self.assertNotIn(token, handle.read(), path)
        guesses = read_assign(os.path.join(root, "data", "guesses.js"), "guesses")
        self.assertEqual(guesses[0]["title"], render.HIDDEN)
        risks = read_assign(os.path.join(root, "data", "risks.js"), "risks")
        self.assertTrue(any(r["what"] == "A text was hidden" for r in risks))
        self.assertTrue(any(r["what"] == "2 documents are hidden because they look like they hold a secret" for r in risks))
        self.assertFalse(os.path.exists(os.path.join(root, "data", "docs", "leak.js")))
        self.assertFalse(os.path.exists(os.path.join(root, "data", "docs", "how-to-run.js")))
        self.assertTrue(any(r["what"] == "2 documents are hidden because they look like they hold a secret" for r in result["risks"]))

    def mark_of(self, found):
        return os.path.join(found.site_dir, "app", "version.txt")

    def test_pages_copied_when_version_changes(self):
        repo = self.repo()
        found = self.found(repo)
        render.write(found, page(), {}, {})
        info_path = os.path.join(self.home, "engine.json")
        info = project.read_json(info_path, {})
        self.assertEqual(info["version"], VERSION)
        target = os.path.join(found.site_dir, "index.html")
        source = open(os.path.join(SKILL_ROOT, "page", "index.html"), encoding="utf-8").read()
        self.assertEqual(open(target, encoding="utf-8").read(), source)
        os.unlink(self.mark_of(found))  # pages carry no mark of their version: the engine must copy again
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("stale")
        render.write(found, page(), {}, {})
        self.assertEqual(open(target, encoding="utf-8").read(), source)
        self.assertEqual(project.read_json(info_path, {})["version"], VERSION)
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("stale2")
        render.write(found, page(), {}, {})
        self.assertEqual(open(target, encoding="utf-8").read(), "stale2")

    def test_an_old_page_file_is_recopied_even_when_engine_json_is_current(self):
        repo = self.repo()
        found = self.found(repo)
        render.write(found, page(), {}, {})
        os.unlink(self.mark_of(found))
        target = os.path.join(found.site_dir, "app", "next.js")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("old text")
        render.write(found, page(), {}, {})
        self.assertEqual(open(target, encoding="utf-8").read(),
                         open(os.path.join(SKILL_ROOT, "page", "app", "next.js"), encoding="utf-8").read())
        self.assertEqual(open(self.mark_of(found), encoding="utf-8").read().strip(), VERSION)

    def test_two_projects_both_get_the_new_pages_one_after_the_other(self):
        first = self.found(self.repo())
        second = self.found(self.repo())
        render.write(first, page(), {}, {})
        render.write(second, page(), {}, {})
        for found in (first, second):
            os.unlink(self.mark_of(found))
            with open(os.path.join(found.site_dir, "app", "core.js"), "w", encoding="utf-8") as handle:
                handle.write("stale")
        render.write(first, page(), {}, {})
        render.write(second, page(), {}, {})
        source = open(os.path.join(SKILL_ROOT, "page", "app", "core.js"), encoding="utf-8").read()
        for found in (first, second):
            self.assertEqual(open(os.path.join(found.site_dir, "app", "core.js"), encoding="utf-8").read(), source)
            self.assertEqual(open(self.mark_of(found), encoding="utf-8").read().strip(), VERSION)

    def test_a_current_mark_and_present_files_copy_nothing_again(self):
        repo = self.repo()
        found = self.found(repo)
        render.write(found, page(), {}, {})
        target = os.path.join(found.site_dir, "app", "core.js")
        stamp = os.stat(target).st_mtime_ns
        render.write(found, page(), {}, {})
        self.assertEqual(os.stat(target).st_mtime_ns, stamp)

    def test_a_newer_engine_in_engine_json_copies_nothing_and_writes_no_mark(self):
        repo = self.repo()
        found = self.found(repo)
        project.write_json(os.path.join(self.home, "engine.json"), {"version": "9.9.9", "path": "/x", "timer": None})
        render.write(found, page(), {}, {})
        self.assertFalse(os.path.exists(self.mark_of(found)))
        self.assertFalse(os.path.exists(os.path.join(found.site_dir, "app", "core.js")))
        self.assertFalse(os.path.exists(os.path.join(found.site_dir, "index.html")))
