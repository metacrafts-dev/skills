"""Fault-list regression tests: missing sources, board name, urgent questions, null asked."""
import copy, io, json, os, time
from unittest import mock

from tests.base import BoardTest
from engine import boardjson, cli, cli_check, cli_ops, combine, items, project, ring, store, sync
from tests.test_combine import NOW, ago, decision, facts, healthy, part


class FriendlySourcesTest(BoardTest):
    def test_friendly_names_missing_flags_and_clean_risks(self):
        names = {"git": "branches", "github": "GitHub", "agents": "agents", "testlogs": "test logs",
                 "guesses": "questions in files", "lists": "checklists", "reports": "review reports",
                 "lessons": "lessons", "decisions": "decisions", "docs": "documents", "runbook": "commands"}
        from engine import combine_changes as C
        for name, label in names.items():
            self.assertEqual(C.friendly(name), label)
        page = combine.build({}, {}, {}, None, NOW)[0]
        self.assertTrue(all(row["missing"] is False for row in page["meta"]["sources"]))
        self.assertFalse([r for r in page["risks"] if "read" in r["what"]])
        board = {"board.json": {"projectBoard": 1, "adapters": {"lists": {"on": True}}}}
        page = combine.build(board, facts(), healthy(), None, NOW)[0]
        self.assertIn(("Could not read checklists", "no facts"),
                      [(r["what"], r["why"]) for r in page["risks"]])
        self.assertTrue(next(s for s in page["meta"]["sources"] if s["name"] == "lists")["missing"])
        note = "not allowed on this computer: /tmp/work/logs/*.log. Run: board allow '/tmp/work/logs/*.log'"
        sources = {"testlogs": {"at": NOW, "ok": False, "note": note}}
        page = combine.build({}, facts(), sources, None, NOW)[0]
        row = next(s for s in page["meta"]["sources"] if s["name"] == "testlogs")
        self.assertEqual(row["note"], "not allowed on this computer yet. `board check` says how to allow it.")
        self.assertTrue(row["missing"])
        risk = next(r for r in page["risks"] if r["what"].startswith("Test logs:"))
        self.assertEqual(risk["what"], "Test logs: not allowed on this computer yet. `board check` says how to allow it.")
        self.assertIsNone(risk["why"])
        self.assertNotIn("/tmp/work", repr(page))
        sources = {"github": {"at": NOW, "ok": False, "note": "cannot open /home/alice/notes.txt"}}
        page = combine.build({}, facts(), sources, None, NOW)[0]
        self.assertNotIn("/home/alice", repr(page))
        self.assertEqual(next(r for r in page["risks"] if r["what"] == "Could not read GitHub")["why"],
                         "cannot open [path]")

    def test_check_prints_board_allow_command(self):
        repo = self.repo()
        found = project.find(repo)
        os.makedirs(os.path.join(found.state_dir, "sources"), exist_ok=True)
        project.write_json(os.path.join(found.state_dir, "sources", "testlogs.json"), {
            "at": NOW, "ok": False, "facts": {},
            "note": "not allowed on this computer: /tmp/logs/*.log. Run: board allow '/tmp/logs/*.log'"})
        class Fake:
            def all(self, prefix=""): return {}
            def read(self, path): return None
            def writable(self): return True
        with mock.patch.object(cli_check, "_timer_lines", return_value=[]):
            lines = cli_check.run(found, Fake(), now=NOW, by="tester")
        self.assertIn("Test logs: not allowed on this computer yet. Run: board allow '/tmp/logs/*.log'", lines)


class BoardNameTest(BoardTest):
    def test_board_name_is_set_used_on_pages_and_in_messages(self):
        self.assertEqual(boardjson.apply({"projectBoard": 1}, "name", "Harbor Works")["name"], "Harbor Works")
        with self.assertRaises(ValueError):
            boardjson.apply({"projectBoard": 1}, "name", "  ")
        record = {"board.json": {"projectBoard": 1, "name": "Harbor Works"}}
        page = combine.build(record, facts(), healthy(), None, NOW)[0]
        self.assertEqual(page["meta"]["project"], "Harbor Works")
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        page = combine.build(record, facts(), healthy(), None, NOW)[0]
        from engine import render
        result = render.write(found, page, record, facts())
        self.assertEqual(result["meta"]["project"], "Harbor Works")
        meta = render._read_assignment(os.path.join(found.site_dir, "data", "meta.js"), "meta")
        self.assertEqual(meta["project"], "Harbor Works")
        saved = {}
        class FakeStore:
            def __init__(self, project): self.files = {"board.json": {"projectBoard": 1}}
            def branch(self): return "board"
            def read(self, path): return copy.deepcopy(self.files.get(path))
            def writable(self): return True
            def change(self, fn, message, trailers=""):
                changes, _lines = fn(self.read)
                self.files.update(copy.deepcopy(changes)); saved.update(self.files)
                return []
        old = os.getcwd()
        buf = io.StringIO()
        try:
            os.chdir(repo)
            with mock.patch("engine.store.Store", FakeStore), mock.patch.object(cli, "_wake", lambda p: None), \
                    mock.patch("sys.stdout", buf):
                code = cli.main(["set", "board", "name=Harbor Works"])
        finally:
            os.chdir(old)
        self.assertEqual(code, 0, buf.getvalue())
        self.assertEqual(saved["board.json"]["name"], "Harbor Works")

    def test_sync_rings_and_renders_with_board_name(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        active = {"git": {"facts": {}, "at": NOW, "ok": True, "note": ""}}
        class Fake:
            def __init__(self, project): pass
            def branch(self): return "board"
            def all(self, prefix=""): return {"board.json": {"projectBoard": 1, "name": "Harbor Works"}}
            def exchange(self, timeout=None): return "local only"
            def read(self, path): return None
            def writable(self): return True
        seen, pages = [], []
        def fake_ring(*args, **kwargs):
            seen.append(args[0]); return "nothing new"
        with mock.patch("engine.store.Store", Fake), \
                mock.patch.object(sync.sync_inbox, "apply", lambda *a: []), \
                mock.patch.object(sync.sync_sources, "collect", lambda *a: active), \
                mock.patch.object(sync.sync_clean, "update_visibility", lambda *a: None), \
                mock.patch.object(sync, "_render", lambda f, p, r, fx, d: pages.append(p)), \
                mock.patch.object(sync, "_write_sync", lambda *a: None), \
                mock.patch.object(ring, "ring", fake_ring):
            result = sync._round(found, "tester", False, time.monotonic() + 30, False)
        self.assertTrue(result["ok"], result)
        self.assertEqual(seen[0].name, "Harbor Works")
        self.assertEqual(pages[0]["meta"]["project"], "Harbor Works")


class UrgentQuestionsTest(BoardTest):
    def setup_ring(self, found):
        os.makedirs(self.config, exist_ok=True)
        token = self.fake("123456:", "A" * 30)
        token_path = os.path.join(self.config, "token.json")
        chat_path = os.path.join(self.config, "chat.txt")
        with open(token_path, "w", encoding="utf-8") as handle: json.dump({"bot": token}, handle)
        with open(chat_path, "w", encoding="utf-8") as handle: handle.write("424242\n")
        project.write_json(os.path.join(self.config, "ring.json"), {
            "tokenFile": "token.json", "tokenKey": "bot", "chatIdFile": "chat.txt", "link": None})

    def log_text(self):
        try:
            with open(os.path.join(self.home, "dry.log"), "r", encoding="utf-8") as handle:
                return handle.read()
        except OSError:
            return ""

    def test_urgent_field_in_items_forms_and_guide(self):
        item, _ = items.ask({"kind": "decision", "ask": "Do it now?", "explain": "x" * 50, "urgent": True},
                            [], NOW, "tester")
        self.assertIs(item["urgent"], True)
        with self.assertRaises(ValueError):
            items.ask({"kind": "decision", "ask": "Bad", "explain": "x" * 50, "urgent": "yes"}, [], NOW, "tester")
        self.assertIs(items.set_field(item, "urgent", False)["urgent"], False)
        with self.assertRaises(ValueError):
            items.set_field(item, "urgent", "yes")
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for name in ("decision.json", "action.json"):
            with open(os.path.join(root, "forms", name), encoding="utf-8") as handle:
                self.assertIn("urgent", json.load(handle))
        with open(os.path.join(root, "guides", "page-data.md"), encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("urgent:bool", text)
        self.assertIn("items with `urgent` true come first", text)

    def test_waiting_order_and_ring_message_put_urgent_first(self):
        record = {**part("p"), **decision("a-normal", asked=ago(1)),
                  **decision("c-block", blocks=["p"], asked=ago(1)),
                  **decision("z-urgent", urgent=True, asked=ago(5)),
                  **decision("b-later", later=True, asked=ago(0.5))}
        rows = combine.build(record, facts(), healthy(), None, NOW)[0]["waiting"]
        self.assertEqual([r["id"] for r in rows], ["z-urgent", "c-block", "a-normal", "b-later"])
        self.assertEqual([r["urgent"] for r in rows], [True, False, False, False])
        repo = self.repo()
        found = project.find(repo)
        self.setup_ring(found)
        ring.ring(found, [], None)
        waiting = [rows[0], rows[2]]
        ring.ring(found, waiting, None)
        log = self.log_text()
        self.assertIn("question z-urgent", log)
        self.assertIn("question a-normal", log)
        self.assertLess(log.index("question z-urgent"), log.index("question a-normal"))


class AskedNullTest(BoardTest):
    def test_asked_null_stays_null_and_saved_at_is_set(self):
        item, _ = items.ask({"kind": "decision", "ask": "Question here", "explain": "x" * 50, "asked": None},
                            [], NOW, "tester")
        self.assertIsNone(item["asked"])
        self.assertEqual(item["savedAt"], NOW)
        given, _ = items.ask({"kind": "decision", "ask": "Question here", "explain": "x" * 50,
                              "asked": "2026-03-01T00:00:00+00:00"}, [], NOW, "tester")
        self.assertEqual(given["asked"], "2026-03-01T00:00:00+00:00")
        self.assertEqual(given["savedAt"], NOW)
        rows = combine.build(decision("q-null", asked=None), facts(), healthy(), None, NOW)[0]["waiting"]
        self.assertIsNone(rows[0]["asked"])

    def test_set_decision_refreshes_saved_at(self):
        saved = decision("q-set", asked=None)["decisions/q-set.json"]
        files = {"decisions/q-set.json": saved}
        class Read:
            def __call__(self, path): return files.get(path)
            def all(self, prefix=""): return {p: v for p, v in files.items() if p.startswith(prefix)}
        store_obj = type("S", (), {"all": lambda self, prefix="": {}})()
        later_time = "2026-03-10T15:00:00+00:00"
        changes, _lines = cli_ops.compute(None, store_obj, "set", {
            "id": "q-set", "fields": [("explain", "A new explanation that is plenty long.")], "now": later_time},
            "tester", Read())
        updated = changes["decisions/q-set.json"]
        self.assertEqual(updated["savedAt"], later_time)
        self.assertIsNone(updated["asked"])

    def test_check_counts_null_asked_from_saved_at_or_commit_time(self):
        row = decision("q1", asked=None, savedAt=ago(50))["decisions/q1.json"]
        class Fake:
            def __init__(self, decisions, committed=None):
                self.decisions, self.committed = decisions, committed
            def all(self, prefix=""):
                return {p: v for p, v in self.decisions.items() if p.startswith(prefix)}
            def read(self, path): return None
            def writable(self): return True
            def committed_at(self, path): return self.committed
        repo = self.repo()
        found = project.find(repo)
        with mock.patch.object(cli_check, "_timer_lines", return_value=[]):
            lines = cli_check.run(found, Fake({"decisions/q1.json": row}), now=NOW, by="tester")
            self.assertTrue(any("Question q1 is not confirmed for 24 hours" in line for line in lines), lines)
            no_saved = dict(row); no_saved.pop("savedAt")
            lines = cli_check.run(found, Fake({"decisions/q1.json": no_saved}, ago(50)), now=NOW, by="tester")
            self.assertTrue(any("Question q1 is not confirmed for 24 hours" in line for line in lines), lines)

    def test_store_committed_at_returns_commit_time(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        s = store.Store(found)
        s.create({"projectBoard": 1})
        s.change(lambda read: (decision("q1", asked=None), None), "ask q1")
        at = s.committed_at("decisions/q1.json")
        self.assertIsInstance(at, str)
        self.assertRegex(at, r"^\d{4}-\d\d-\d\dT")
