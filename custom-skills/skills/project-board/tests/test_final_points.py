"""Last small points: generated runbook first without branch or time, denied paths only counted, guides."""
import os
import re

from tests.base import BoardTest
from tests.test_combine import NOW, facts, healthy, part
from engine import combine, render_docs


class RunbookPlaceTest(BoardTest):
    def test_generated_runbook_is_first_of_its_group_without_branch_or_time(self):
        docs = [
            {"id": "plan", "purpose": "plan", "title": "Plan", "path": "docs/plan.md", "ref": "main"},
            {"id": "deploy", "purpose": "runbook", "title": "Deploy", "path": "docs/deploy.md", "ref": "main"},
            {"id": "backup", "purpose": "runbook", "title": "Backup", "path": "docs/backup.md", "ref": "main"},
        ]
        markdown = "# Build, run, serve and test\n\nRun the tests.\n"
        entries, body = render_docs.runbook({"docs": docs}, {"runbook": {"markdown": markdown}})
        self.assertEqual(body, markdown)
        runbooks = [row for row in entries if row.get("purpose") == "runbook"]
        self.assertEqual([row["id"] for row in runbooks], ["how-to-run", "deploy", "backup"])
        generated = runbooks[0]
        self.assertEqual((generated["path"], generated["ref"], generated["updated"]), (None, None, None))
        self.assertEqual(generated["line"], "Run the tests.")

    def test_an_old_generated_runbook_moves_to_the_front_and_loses_its_time(self):
        docs = [
            {"id": "deploy", "purpose": "runbook", "title": "Deploy", "path": "docs/deploy.md", "ref": "main"},
            {"id": "how-to-run", "purpose": "runbook", "title": "Old", "path": None, "ref": None,
             "updated": "2026-01-01T00:00:00+00:00"},
        ]
        entries, _ = render_docs.runbook({"docs": docs}, {"runbook": {"markdown": "# Build\n\nRun.\n"}})
        runbooks = [row for row in entries if row.get("purpose") == "runbook"]
        self.assertEqual([row["id"] for row in runbooks], ["how-to-run", "deploy"])
        self.assertIsNone(runbooks[0]["updated"])


class DeniedDocumentRiskTest(BoardTest):
    def test_denied_paths_are_only_counted_without_a_risk_row(self):
        fx = facts(docs={"docs": [], "hidden": [{"path": "secrets/keys.md", "why": "denied path"}], "deniedCount": 2})
        page = combine.build({}, fx, healthy(), None, NOW)[0]
        self.assertEqual(page["meta"]["deniedDocs"], 3)
        self.assertFalse(any(row.get("why") == "denied path" for row in page["risks"]))
        self.assertFalse(any(row.get("what") == "A document is hidden" for row in page["risks"]))

    def test_other_hidden_documents_are_still_a_risk(self):
        fx = facts(docs={"docs": [], "hidden": [{"path": "docs/huge.md", "why": "too large"}]})
        page = combine.build({}, fx, healthy(), None, NOW)[0]
        self.assertIn(("A document is hidden", "too large"),
                      [(row.get("what"), row.get("why")) for row in page["risks"]])


class GuidesTest(BoardTest):
    def read(self, name):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "guides", name), encoding="utf-8") as handle:
            return handle.read()

    def test_design_has_worker_one_sentences_and_stays_short(self):
        text = self.read("design.md")
        self.assertLess(len(text.split()), 2800)
        for phrase in ("merge-notes.json", "requests.json", "board show inbox", "board retry <id>",
                       "revision(item)", "merge as sets", "union"):
            self.assertIn(phrase, text, phrase)

    def test_settings_leaves_question_and_part_fields_out(self):
        text = self.read("settings.md")
        for word in ("urgent", "later", "live"):
            self.assertIsNone(re.search(r"\b%s\b" % word, text), word)
