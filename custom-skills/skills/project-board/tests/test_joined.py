"""The joined test, part one: setup, the whole life of a record, and what the page says about it."""
import json, os
from tests.joined_base import JoinedTest, REPO_URL, read_assign
from engine import combine_changes, project as P, setup, store as store_mod, sync

COMPLETE = {"id": "pick-store", "kind": "decision", "ask": "Which store should hold the orders?",
            "explain": "The orders must survive a restart and be easy to back up every night.",
            "options": [{"id": "a", "do": "Keep them in Postgres", "gain": "one place for orders and payments", "cost": "a database to run"},
                        {"id": "b", "do": "Keep them in files", "gain": "nothing to install", "cost": "no concurrent writes"}],
            "pick": "a", "because": "payments already need Postgres", "undo": "easy"}
INCOMPLETE = {"id": "search-timeout", "kind": "decision", "ask": "How long should the search wait?",
              "explain": "short",
              "options": [{"id": "a", "do": "Wait two seconds", "gain": "the page feels fast", "cost": "some results are missed"},
                          {"id": "b", "do": "Wait ten seconds", "gain": "every result is found", "cost": "the page feels slow"}],
              "pick": "a", "because": "fast is what the owner asked for", "undo": "easy"}
PARTS = [
    {"id": "checkout", "name": "Checkout", "lane": "core", "order": 1, "goal": "Take an order", "state": "planned",
     "steps": ["Write tests", "Build the form"], "tickets": ["#1"], "branches": ["feat/checkout"], "plan": "main:plans/checkout.md"},
    {"id": "payments", "name": "Payments", "lane": "core", "order": 2, "after": ["checkout"], "goal": "Take the money", "state": "approved",
     "steps": ["Take the money", "Send the receipt"], "tickets": ["#2"], "branches": ["feat/payments"]},
    {"id": "search", "name": "Search", "lane": "side", "order": 1, "goal": "Find orders", "state": "approved",
     "steps": ["Index orders"], "tickets": ["#4"], "branches": ["feat/search"]},
]


class JoinedFlowTest(JoinedTest):
    def test_setup_record_page_and_every_adapter_off(self):
        repo = self.joined()
        before = self.worktree_state()
        first = setup.run(repo)
        for text in ("made the board branch", "made the project registration", "made the board link", "made the timer", "made the first refresh"):
            self.assertTrue(any(line.startswith(text) for line in first), first)
        second = setup.run(self.trees[2])
        for text in ("already there: the board branch", "already there: the project registration", "already there: the board link",
                     "already there: the timer", "already there: the page"):
            self.assertTrue(any(line.startswith(text) for line in second), second)
        found = P.find(repo)

        def ok(args, stdin=None, cwd=None):
            code, out = self.save(args, cwd=cwd, stdin=stdin)
            self.assertEqual(code, 0, out)
            return out

        ok(["set", "board", 'lanes:=[{"id":"core","name":"Core","serial":true},{"id":"side","name":"Side","serial":false}]'])
        for part in PARTS:
            ok(["part", "-"], stdin=json.dumps(part))
        ok(["set", "checkout", "state=approved"])
        self.assertEqual(ok(["ask", "-"], stdin=json.dumps(COMPLETE)).splitlines(),
                         ["Saved: pick-store. The owner sees it in a moment."])
        self.assertIn("Not fully explained yet: explain", ok(["ask", "-"], stdin=json.dumps(INCOMPLETE)))
        ok(["answer", "pick-store", "a", "--words", "Use Postgres."])
        ok(["done", "pick-store"])
        ok(["done", "payments", "Take the money"])
        ok(["done", "payments", "2"])
        ok(["bug", "checkout", "The form loses the cart", "--ticket", "#1"])
        code, out = self.shell(["sync"])
        self.assertEqual(code, 0, out)
        ok(["fix", "checkout"])
        ok(["note", "Owner prefers short updates"])
        code, out = self.save(["check"])
        self.assertEqual(code, 0, out)
        self.assertIn("Question search-timeout is not fully explained: explain.", out)
        self.assertNotIn("refresh stopped", out.lower())
        ok(["ok", "search-timeout"])
        code, out = self.shell(["sync"])
        self.assertEqual(code, 0, out)

        page = self.complete()
        self.assertEqual([row["id"] for row in page["parts"]], ["checkout", "payments", "search"])
        self.assertEqual([row["id"] for row in page["lanes"]], ["core", "side"])
        parts = {row["id"]: row for row in page["parts"]}
        self.assertEqual(parts["checkout"]["state"], "in review")
        self.assertEqual([step["state"] for step in parts["checkout"]["steps"]], ["now", "next"])
        self.assertIsNone(parts["checkout"]["bug"])
        self.assertIsNone(parts["checkout"]["conflict"])
        self.assertTrue(any(link["url"] == REPO_URL + "/blob/main/plans/checkout.md" for link in parts["checkout"]["links"]))
        self.assertEqual(parts["payments"]["state"], "completed")
        self.assertEqual([step["state"] for step in parts["payments"]["steps"]], ["done", "done"])
        self.assertEqual(parts["payments"]["after"], ["checkout"])
        self.assertEqual(parts["search"]["state"], "merged")
        self.assertEqual(parts["search"]["stateNote"], "partly merged")
        self.assertEqual(parts["search"]["conflict"], "merged, but ticket #4 is still open")
        self.assertEqual([row["id"] for row in page["waiting"]], ["search-timeout"])
        self.assertEqual((page["waiting"][0]["full"], page["waiting"][0]["missing"], page["waiting"][0]["old"]),
                         (False, ["explain"], False))
        self.assertEqual(page["carrying"], [])
        decided = {row["id"]: row for row in page["decided"]}
        self.assertEqual(decided["pick-store"]["words"], "Use Postgres.")
        adr = next(row for row in page["decided"] if (row["home"].get("label") or "").endswith("0001-postgres.md"))
        self.assertEqual(adr["ask"], "Use Postgres")
        self.assertEqual(adr["home"]["url"], REPO_URL + "/blob/main/docs/adr/0001-postgres.md")
        self.assertEqual(len([row for row in page["decided"] if row["id"].startswith("decisions:")]), 2)
        kinds = {row["kind"] for row in page["changes"]}
        self.assertTrue({"started", "completed", "step", "bug", "fixed", "decided"} <= kinds, kinds)
        docs = {row["id"]: row for row in page["docs"]}
        self.assertEqual(len(docs), len(page["docs"]))
        self.assertEqual(docs["how-to-run"]["purpose"], "runbook")
        self.assertEqual(docs["plans-checkout-md"]["purpose"], "plan")
        self.assertEqual(docs["docs-adr-0001-postgres-md"]["purpose"], "decision")
        self.assertEqual(docs["reports-audit-txt"]["purpose"], "research")
        self.assertEqual(docs["reports-audit-txt"]["url"], REPO_URL + "/blob/main/reports/audit.txt")
        self.assertEqual(len([row for row in page["docs"] if row["path"] == ".trail/learnings/2026-01-05-cache.md"]), 1)
        whats = [row["what"] for row in page["risks"]]
        self.assertIn("Two sources disagree about Search", whats)
        self.assertIn("1 open findings in Audit of the harbor app", whats)
        self.assertIn("1 open findings in Nightly report", whats)
        self.assertEqual([row["text"] for row in page["notes"]], ["Owner prefers short updates"])
        self.assertEqual([row["title"] for row in page["guesses"]], ["Which currency does the owner want?"])
        sources = {row["name"]: row for row in page["meta"]["sources"]}
        for name in ("git", "github", "docs", "decisions", "lessons", "reports", "runbook"):
            self.assertTrue(sources[name]["ok"], sources[name])
        self.assertEqual(page["meta"]["slug"], found.slug)
        record = store_mod.Store(found).all()
        self.assertEqual(record["decisions/pick-store.json"]["state"], "done")
        self.assertEqual(record["parts/checkout.json"]["bug"], None)
        self.assertIn("search-timeout", P.read_json(os.path.join(found.state_dir, "checks.json"), {}))
        self.assertEqual(P.read_json(os.path.join(found.state_dir, "sync.json"), {})["version"],
                         __import__("engine").VERSION)
        self.keep()  # the page checks may read what this test produced

        good = {name for name, row in sources.items() if row["ok"]}
        for name in combine_changes.ADAPTERS:
            with self.subTest(off=name):
                ok(["set", "board", 'adapters.%s:={"on": false}' % name])
                result = sync.sync(found, "tester")
                self.assertTrue(result.get("ok"), result)
                again = self.complete()
                rows = {row["name"]: row for row in again["meta"]["sources"]}
                self.assertFalse(rows[name]["ok"])
                self.assertEqual(rows[name]["note"], "switched off in the record")
                for other in good - {name}:
                    self.assertTrue(rows[other]["ok"], (name, other, rows[other]))
                self.assertEqual([row["id"] for row in again["parts"]], ["checkout", "payments", "search"])
                self.assertEqual([row["text"] for row in again["notes"]], ["Owner prefers short updates"])
                good.discard(name)
        self.assert_untouched(before)
