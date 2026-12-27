"""Fault-list regression tests: secret rules, hidden documents, timer line, decision files, first-run steps."""
import datetime
import os
from unittest import mock

from tests.base import BoardTest, fake
from engine import cli_check, combine, project, render, safe, timer
from tests.test_combine import NOW, ago, facts, healthy, part
from tests.test_fixes3 import SafeMoreTest


class SecretRulesTest(BoardTest):
    ORDINARY = [
        "Password=$POSTGRES_PASSWORD;Host=db.internal",
        "password=${X}",
        "password=<20 characters from the vault>",
        "postgres:<password>@postgres:5432",
        "user:$PASS@host",
        "Concurrency token: `EntityBase.Version` is a `uint`",
        "| Key | Meaning |\n|---|---|\n| booking.queue.title | The title shown in the booking queue. |",
        "| Label key | Value |\n|---|---|\n| ZITADEL_MASTERKEY | key name |\n| RotateOutsideKeys | action name |",
        "| Key | Label key | Token | Secret |\n|---|---|---|---|\n| booking.queue.title | ZITADEL_MASTERKEY | RotateOutsideKeys | https://example.com/docs/start |",
        "| Token | Secret |\n|---|---|\n| a plain sentence with several words | https://example.com/a/b |",
        "| Key | Note |\n|---|---|\n| EntityBase.Version | concurrency token is a uint |",
    ]

    def test_ordinary_lines_and_tables_are_no_longer_secrets(self):
        for line in self.ORDINARY:
            with self.subTest(ordinary=line[:35]):
                self.assertIsNone(safe.looks_secret(line), line)
        for line in SafeMoreTest.DANGEROUS:
            with self.subTest(dangerous=line[:35]):
                self.assertTrue(safe.looks_secret(line), line)
        self.assertGreaterEqual(safe.RULES, 2)


class HiddenDocumentsTest(BoardTest):
    def _page(self, docs):
        return {
            "meta": {"project": "Demo", "slug": None, "snapshot": False, "generated": NOW, "recordAt": NOW,
                     "recordBehind": None, "sources": [], "days": []},
            "waiting": [], "guesses": [], "carrying": [], "decided": [], "lanes": [], "parts": [], "now": [],
            "changes": [], "smaller": {"count": 0, "since": None, "text": None}, "risks": [], "lists": [],
            "tests": [], "notes": [], "docs": docs,
        }

    def _write(self, repo, found, count):
        token = fake("ghp_", "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5")
        rows = []
        for i in range(count):
            path = "docs/doc-%d.md" % i
            full = os.path.join(repo, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as handle:
                handle.write("# Doc %d\n\nIt holds %s\n" % (i, token))
        self._git(repo, "add", "-A")
        self._git(repo, "commit", "-q", "-m", "docs")
        for i in range(count):
            path = "docs/doc-%d.md" % i
            blob = self._git(repo, "rev-parse", "HEAD:" + path).strip()
            rows.append({"id": "doc-%d" % i, "title": "Doc %d" % i, "purpose": "guide", "line": None,
                         "path": path, "ref": "main", "blob": blob, "updated": None, "risky": False})
        facts = {"docs": {"docs": rows, "hidden": []}}
        return render.write(found, self._page(rows), {}, facts), facts

    def test_three_hidden_documents_are_one_risk_with_their_paths(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        result, facts = self._write(repo, found, 3)
        hidden = [r for r in result["risks"] if "hidden" in r["what"]]
        self.assertEqual(len(hidden), 1, hidden)
        self.assertEqual(hidden[0]["what"], "3 documents are hidden because they look like they hold a secret")
        self.assertEqual(hidden[0]["why"], "docs/doc-0.md, docs/doc-1.md, docs/doc-2.md")
        self.assertEqual(result["docs"], [])
        for i in range(3):
            self.assertFalse(os.path.exists(os.path.join(found.site_dir, "data", "docs", "doc-%d.js" % i)))

    def test_more_than_five_hidden_documents_list_five_and_the_rest(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        result, facts = self._write(repo, found, 7)
        hidden = [r for r in result["risks"] if "hidden" in r["what"]]
        self.assertEqual(len(hidden), 1, hidden)
        self.assertEqual(hidden[0]["what"], "7 documents are hidden because they look like they hold a secret")
        self.assertEqual(hidden[0]["why"],
                         "docs/doc-0.md, docs/doc-1.md, docs/doc-2.md, docs/doc-3.md, docs/doc-4.md and 2 more")


class TimerLineTest(BoardTest):
    def test_stopped_timer_says_what_to_run(self):
        with mock.patch.object(timer, "state", return_value={"active": False}):
            self.assertEqual(cli_check._timer_lines(), ["The timer is stopped. Run: board setup"])
        with mock.patch.object(timer, "state", side_effect=RuntimeError("no timer")), \
                mock.patch.object(cli_check.project_mod, "run", return_value="inactive"):
            self.assertEqual(cli_check._timer_lines(), ["The timer is stopped. Run: board setup"])


class DecisionsFilesTest(BoardTest):
    def put(self, repo, path, text):
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as handle:
            handle.write(text)

    def test_configured_table_all_rows_counts_ids_at_date(self):
        from engine.adapters import decisions
        repo = self.repo()
        self.put(repo, "notes/log.md", (
            "# Choices\n\n"
            "| ID | Decision | State | When | Words |\n"
            "|---|---|---|---|---|\n"
            "| A1 | Ship the new gate | Done |  | The owner said \"Go ahead.\" |\n"
            "| A2 | Keep old desk | Done | 2025-05-01 |  |\n"
            "| A3 | Drop old flow | Open |  |  |\n"
            "| A4 | Change calendar | Rejected |  |  |\n"
            "| A5 | Move printer | Waiting |  |  |\n"
            "| A6 | Add second door | Done |  | No quoted words here |\n"
            "| A7 | Same day note | Done | 2026-06-01 |  |\n"
        ))
        self._git(repo, "add", "-A")
        self._git(repo, "commit", "-q", "-m", "log")
        found = project.find(repo)
        settings = {"readRefs": ["main"], "files": [{"ref": "main", "path": "notes/log.md", "all": True, "at": "2026-06-01"}]}
        self.assertTrue(decisions.detect(found, settings))
        result = decisions.collect(found, settings, None)
        rows = {item["id"]: item for item in result["decided"]}
        self.assertIn("log:A1", rows)
        self.assertIn("log:A6", rows)
        self.assertIn("log:A7", rows)
        for bad in ("log:A2", "log:A3", "log:A4", "log:A5"):
            self.assertNotIn(bad, rows, rows)
        self.assertEqual(rows["log:A1"]["at"], "2026-06-01")
        self.assertEqual(rows["log:A1"]["ask"], "Ship the new gate")
        self.assertEqual(rows["log:A1"]["words"], "Go ahead.")
        self.assertEqual(rows["log:A6"]["at"], "2026-06-01")
        self.assertIsNone(rows["log:A6"]["words"])
        self.assertEqual(rows["log:A7"]["at"], "2026-06-01")
        self.assertEqual(rows["log:A1"]["label"], "notes/log.md")
        self.assertEqual(rows["log:A1"]["ref"], "main")

    def test_settings_guide_documents_files(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "guides", "settings.md"), encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("files", text)
        self.assertIn("all", text)
        self.assertIn("quoted", text)


class FirstRunStepsTest(BoardTest):
    def test_old_step_events_kept_at_most_40_newest_first(self):
        now_at = datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.timezone.utc)
        reg = (now_at - datetime.timedelta(days=5)).isoformat()
        steps = [{"name": "s%02d" % i, "done": (now_at - datetime.timedelta(days=10 + i)).isoformat()}
                 for i in range(45)]
        record = part("a", steps=steps)
        fx = facts(_registeredAt=reg)
        _, changes, _ = combine.build(record, fx, healthy(), None, NOW)
        steps_out = [c for c in changes if c["kind"] == "step"]
        self.assertEqual(len(steps_out), 40, len(steps_out))
        self.assertEqual([c["text"] for c in steps_out],
                         ["Step finished: s%02d." % i for i in range(40)])
