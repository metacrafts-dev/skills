"""Tests for lists, guesses, lessons and reports adapters."""
import datetime, json, os
from unittest import mock
from tests.base import BoardTest
from engine import project
from engine.adapters import guesses, lessons, lists, reports

class _Base(BoardTest):
    def put(self, repo, path, content):
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        if isinstance(content, bytes):
            with open(full, "wb") as handle: handle.write(content)
        else:
            with open(full, "w", encoding="utf-8") as handle: handle.write(content)

    def commit(self, repo, message="add"):
        self._git(repo, "add", "-A")
        self._git(repo, "commit", "-q", "-m", message)

    def add(self, repo, files):
        for path, content in files.items(): self.put(repo, path, content)
        self.commit(repo)

    def proj(self, repo):
        return project.find(repo)

class ListsTest(_Base):
    def test_checklist_table_json_and_skips(self):
        repo = self.repo()
        self.add(repo, {
            "docs/todo.md": "# Todo\n\n- [x] Write the plan\n- [ ] Build the page\n- [ ] Test the page\n",
            "docs/board.md": "| ID | Box | Task |\n|---|---|---|\n| 1 | [x] | First task |\n| 2 | [ ] | Second task |\n| 3 | [ ] | Third \\| task |\n| 4 | n/a | Not a box row |\n",
            "data/paper.json": json.dumps([
                {"title": "Policy A", "status": "paper"},
                {"title": "Policy B", "status": "done"},
                {"title": "Policy C", "status": "paper"},
            ]),
            "data/paper2.json": json.dumps([
                {"title": "Other A", "status": "paper"},
                {"title": "Other B", "status": "done"},
            ]),
            "data/bad.json": "{not json",
        })
        specs = [
            {"name": "Launch checklist", "path": "docs/todo.md", "kind": "checklist", "url": "https://example.com/lists/launch"},
            {"name": "Board table", "ref": "main", "path": "docs/board.md", "kind": "table", "idColumn": "Task"},
            {"name": "Policy paper", "path": "data/paper.json", "kind": "json", "key": "status", "value": "paper", "done": "done", "idColumn": "title"},
            {"name": "Other paper", "path": "data/paper2.json", "kind": "json", "key": "status", "value": "paper", "idColumn": "title"},
            {"name": "Missing ref", "ref": "no-such-ref", "path": "docs/todo.md", "kind": "checklist"},
            {"name": "Missing file", "path": "docs/missing.md", "kind": "checklist"},
            {"name": "Bad json", "path": "data/bad.json", "kind": "json", "key": "x", "value": "y"},
        ]
        result = lists.collect(self.proj(repo), {"readRefs": ["main"], "lists": specs}, None)
        rows = result["lists"]
        self.assertEqual([row["name"] for row in rows], ["Launch checklist", "Board table", "Policy paper", "Other paper"])
        checklist = rows[0]
        self.assertEqual((checklist["total"], checklist["done"], checklist["next"]), (3, 1, "Build the page"))
        self.assertEqual(checklist["url"], "https://example.com/lists/launch")
        table = rows[1]
        self.assertEqual((table["total"], table["done"], table["next"]), (3, 1, "Second task"))
        self.assertIsNone(table["url"])
        paper = rows[2]
        self.assertEqual((paper["total"], paper["done"], paper["next"]), (3, 1, "Policy A"))
        other = rows[3]
        self.assertEqual((other["total"], other["done"], other["next"]), (2, 1, "Other A"))
        self.put(repo, "docs/todo.md", "# Todo\n\n- [ ] Working folder only checkbox\n")
        again = lists.collect(self.proj(repo), {"readRefs": ["main"], "lists": specs}, None)
        self.assertEqual(again["lists"][0]["total"], 3)
        self.assertTrue(lists.detect(self.proj(repo), {"readRefs": ["main"], "lists": specs}))
        as_list = lists.collect(self.proj(repo), [{"name": "X", "ref": "main", "path": "docs/todo.md", "kind": "checklist"}], None)
        self.assertEqual(as_list["lists"][0]["total"], 3)
        self.assertFalse(lists.detect(self.proj(repo), {"readRefs": ["main"], "lists": []}))

class GuessesTest(_Base):
    def stamp(self, minutes_ago):
        moment = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes_ago)
        return moment.isoformat(timespec="seconds")

    def test_rules_git_absolute_answers_and_ages(self):
        repo = self.repo()
        recent, old = self.stamp(120), self.stamp(8 * 24 * 60)
        lines = [
            "TODO: Should we move the desk? @ %s" % recent,
            "Later: Should we move the desk? answered",
            "TODO: Should we buy the lamp? @ %s" % recent,
            "TODO: Should we remove the old sign? @ %s" % recent,
            "Later: Should we remove the old sign? done",
            "TODO: Should we change the logo? @ %s" % recent,
            "Later: Should we change the logo? typed",
            "TODO: Should we rename the page? @ %s" % recent,
            "Later: Should we rename the page? removed",
            "TODO: Should we keep the old printer? @ %s" % recent,
            "Later: We answered another question about the printer.",
            "TODO: Should we paint the wall? @ %s" % old,
            "TODO: Should we add a banner? @ %s" % self.stamp(10 * 24 * 60),
        ]
        self.add(repo, {"notes/todo.txt": "\n".join(lines) + "\n"})
        self.put(repo, "notes/local.txt", "TODO: Should we read the local file? @ %s\n" % recent)
        outside = os.path.join(self.root, "outside", "guesses.txt")
        os.makedirs(os.path.dirname(outside), exist_ok=True)
        with open(outside, "w", encoding="utf-8") as handle:
            handle.write("Q: Should we keep the older item? @ %s\n" % self.stamp(120))
            handle.write("Q: Should we keep the newer item? @ %s\n" % self.stamp(20))
        specs = [
            {"file": "notes/todo.txt", "pattern": r"TODO:\s*(.+?)\s+@\s", "title": "Todo list", "minutes": 7 * 24 * 60},
            {"file": "notes/local.txt", "pattern": r"TODO:\s*(.+?)\s+@\s", "title": "Local list", "minutes": 7 * 24 * 60},
            {"file": outside, "pattern": r"Q:\s*(.+?)\s+@\s", "title": "Outside list", "minutes": 60, "url": "https://example.com/notes"},
        ]
        with mock.patch.object(project, "allowed", side_effect=lambda p, path: path == os.path.realpath(outside), create=True):
            result = guesses.collect(self.proj(repo), {"readRefs": ["main"], "guesses": specs}, None)
        titles = [row["title"] for row in result["guesses"]]
        self.assertIn("Should we buy the lamp?", titles)
        self.assertIn("Should we keep the old printer?", titles)
        self.assertIn("Should we keep the newer item?", titles)
        for dropped in ("Should we move the desk?", "Should we remove the old sign?", "Should we change the logo?",
                        "Should we rename the page?", "Should we paint the wall?", "Should we add a banner?",
                        "Should we read the local file?", "Should we keep the older item?"):
            self.assertNotIn(dropped, titles)
        by_title = {row["title"]: row for row in result["guesses"]}
        self.assertEqual(by_title["Should we buy the lamp?"]["label"], "Todo list")
        self.assertEqual(by_title["Should we keep the newer item?"]["label"], "Outside list")
        self.assertEqual(by_title["Should we keep the newer item?"]["url"], "https://example.com/notes")
        self.assertTrue(by_title["Should we buy the lamp?"]["why"])
        self.assertEqual(len({row["key"] for row in result["guesses"]}), len(result["guesses"]))
        with mock.patch.object(project, "allowed", side_effect=lambda p, path: path == os.path.realpath(outside), create=True):
            self.assertTrue(guesses.detect(self.proj(repo), {"readRefs": ["main"], "guesses": specs}))

    def test_newest_200_lines_and_cut_140(self):
        repo = self.repo()
        recent = self.stamp(10)
        lines = ["TODO: Oldest outside window question? @ %s" % recent]
        lines += ["filler line %d" % number for number in range(200)]
        long_question = " ".join(["word"] * 40) + " end?"
        lines.append("TODO: %s @ %s" % (long_question, recent))
        self.add(repo, {"notes/window.txt": "\n".join(lines) + "\n"})
        spec = [{"file": "notes/window.txt", "pattern": r"TODO:\s*(.+?)\s+@\s", "title": "Window"}]
        result = guesses.collect(self.proj(repo), {"readRefs": ["main"], "guesses": spec}, None)
        titles = [row["title"] for row in result["guesses"]]
        self.assertEqual(len(titles), 1)
        self.assertNotIn("Oldest outside window question?", " ".join(titles))
        self.assertLessEqual(len(titles[0]), 140)
        self.assertTrue(titles[0].startswith("word word word"))

class LessonsReportsTest(_Base):
    def test_lessons_front_matter_newest_30(self):
        repo = self.repo()
        files = {}
        base = datetime.date(2026, 1, 1)
        for number in range(32):
            day = (base + datetime.timedelta(days=number)).isoformat()
            files[".trail/learnings/lesson-%02d.md" % number] = "---\ntitle: Lesson %d\ndate: %s\n---\n# Lesson\n" % (number, day)
        files[".trail/learnings/bad.md"] = b"\xff\xfe"
        files[".trail/learnings/free.md"] = "# No front matter\n\nThis lesson has no front matter at all.\n"
        files[".trail/cache/cache-lesson.md"] = "---\ntitle: Cache\ndate: 2026-12-01\n---\n"
        files["notes/other.md"] = "---\ntitle: Other\ndate: 2026-12-01\n---\n"
        self.add(repo, files)
        result = lessons.collect(self.proj(repo), {"readRefs": ["main"]}, None)
        rows = result["lessons"]
        self.assertEqual(len(rows), 30)
        self.assertEqual(rows[0]["title"], "Lesson 31")
        self.assertEqual(rows[-1]["title"], "Lesson 2")
        self.assertEqual(rows[0]["at"], (base + datetime.timedelta(days=31)).isoformat())
        self.assertIsNone(rows[0]["url"])
        self.assertEqual(len({row["id"] for row in rows}), 30)
        self.assertNotIn("Lesson 0", [row["title"] for row in rows])
        self.assertNotIn("Cache", [row["title"] for row in rows])
        self.assertTrue(lessons.detect(self.proj(repo), {"readRefs": ["main"]}))
        self.assertFalse(lessons.detect(self.proj(repo), {"readRefs": ["missing"]}))

    def test_reports_status_open_severities(self):
        repo = self.repo()
        self.add(repo, {
            "runs/2026-01-01_report.md": "# Nightly report\n\nStatus: needs review\n\n- Severity: high - open issue\n- Severity: low - resolved\nSeverity: medium\n",
            "reports/audit.md": "# Audit result\n\n**Status**: clean\n\nSeverity: low (RESOLVED)\nSeverity: critical\n",
            "docs/summary_report.md": "# Team summary\n\nStatus: done\n\nSeverity: low\n",
            "reports/no-status.md": "# Missing status\n\nSeverity: high\n",
            "reports/bad.md": b"\xff\xfe",
            "docs/other.md": "# Not a report\n\nStatus: fine\n",
        })
        result = reports.collect(self.proj(repo), {"readRefs": ["main"]}, None)
        by_path = {row["path"]: row for row in result["reports"]}
        self.assertEqual(set(by_path), {"runs/2026-01-01_report.md", "reports/audit.md", "docs/summary_report.md"})
        nightly = by_path["runs/2026-01-01_report.md"]
        self.assertEqual(nightly["title"], "Nightly report")
        self.assertEqual(nightly["status"], "needs review")
        self.assertEqual(nightly["open"], 2)
        audit = by_path["reports/audit.md"]
        self.assertEqual(audit["status"], "clean")
        self.assertEqual(audit["open"], 1)
        summary = by_path["docs/summary_report.md"]
        self.assertEqual(summary["status"], "done")
        self.assertEqual(summary["open"], 1)
        self.assertTrue(reports.detect(self.proj(repo), {"readRefs": ["main"]}))
        self.assertFalse(reports.detect(self.proj(repo), {"readRefs": ["missing"]}))
