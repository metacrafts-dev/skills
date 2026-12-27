"""Tests for engine.adapters.decisions."""
import os
from tests.base import BoardTest
from engine import project
from engine.adapters import decisions

class DecisionsTest(BoardTest):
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

    def run_decisions(self, repo, settings=None, before=None):
        return decisions.collect(project.find(repo), settings or {"readRefs": ["main"]}, before)

    def asks(self, result):
        return {item["ask"]: item for item in result["decided"]}

    def test_adr_folders_status_sources_and_superseded(self):
        repo = self.repo()
        self.add(repo, {
            "docs/adr/0001-use-sqlite.md": "---\ntitle: Use SQLite\nstatus: Accepted\ndate: 2026-01-02\n---\n# Use SQLite\n\nThe store stays small.\n",
            "docs/decisions/0002-old.md": "# Old decision\n\n## Status\n\nSuperseded by ADR-0003\n\nDate: 2026-02-03\n",
            "adr/0003-new.md": "# New decision\n\n**Status**: Accepted\n\nDate: 2026-03-04\n",
            "adr/0004-ar.md": "# قرار جديد\n\n**Status**: Decided\n\nDate: 2026-04-05\n",
            "docs/adr/bad.md": b"\xff\xfe not utf8\n",
            "docs/adr/secret.md": "# Secret\n\n**Status**: Accepted\n\nDate: 2026-01-01\n",
            "docs/adr/ignored-one.md": "# Ignored\n\n**Status**: Accepted\n\nDate: 2026-01-01\n",
        })
        settings = {"readRefs": ["main"], "denyPaths": ["docs/adr/ignored-*"]}
        result = self.run_decisions(repo, settings)
        self.assertEqual(len(result["decided"]), 4)
        by_ask = self.asks(result)
        first = by_ask["Use SQLite"]
        self.assertEqual(first["at"], "2026-01-02")
        self.assertIsNone(first["words"])
        self.assertEqual(first["label"], "docs/adr/0001-use-sqlite.md")
        self.assertIn("Old decision (replaced)", by_ask)
        old = by_ask["Old decision (replaced)"]
        self.assertEqual(old["at"], "2026-02-03")
        self.assertIn("New decision", by_ask)
        self.assertEqual(by_ask["New decision"]["at"], "2026-03-04")
        self.assertIn("قرار جديد", by_ask)
        self.assertNotIn("Secret", by_ask)
        self.assertNotIn("Ignored", by_ask)
        ids = [item["id"] for item in result["decided"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(decisions.detect(project.find(repo), settings))

    def test_decision_tables_namespaced_and_escaped_pipes(self):
        repo = self.repo()
        self.add(repo, {
            "decisions.md": "| ID | Decision | Status | Words | Date |\n|---|---|---|---|---|\n| A1 | Use a \\| b split | Decided | Owner said \"Ship it today.\" | 2026-05-01 |\n| A2 | Keep the old thing | Rejected | \"No\" | 2026-05-02 |\n| A3 | Adopt new flow | Accepted | \u201cYes, go ahead.\u201d | 2026-05-03 |\n",
            "docs/decisions-log.md": "| What | State | When |\n|---|---|---|\n| Move the box | Accepted | 2026-06-04 |\n| Ignore this row | Open | 2026-06-05 |\n",
        })
        result = self.run_decisions(repo, before={"github": {"closedMap": [1, 2]}})
        by_id = {item["id"]: item for item in result["decided"]}
        self.assertIn("decisions:A1", by_id)
        first = by_id["decisions:A1"]
        self.assertEqual(first["ask"], "Use a | b split")
        self.assertEqual(first["words"], "Ship it today.")
        self.assertEqual(first["at"], "2026-05-01")
        self.assertEqual(first["label"], "decisions.md")
        self.assertIn("decisions:A3", by_id)
        self.assertEqual(by_id["decisions:A3"]["words"], "Yes, go ahead.")
        self.assertEqual(by_id["decisions:A3"]["at"], "2026-05-03")
        self.assertNotIn("decisions:A2", by_id)
        self.assertTrue(any(ask == "Move the box" for ask in self.asks(result)))
        self.assertTrue(all("Ignore this row" not in item["ask"] for item in result["decided"]))
        self.assertTrue(any(item["id"].startswith("decisions-log:") for item in result["decided"]))
        self.assertTrue(all("Rejected" not in item["ask"] for item in result["decided"]))

    def test_missing_ref_and_no_sources(self):
        repo = self.repo()
        self.assertEqual(self.run_decisions(repo), {"decided": []})
        self.assertFalse(decisions.detect(project.find(repo), {"readRefs": ["main"]}))
        missing = self.run_decisions(repo, {"readRefs": ["does-not-exist"]})
        self.assertEqual(missing, {"decided": []})
