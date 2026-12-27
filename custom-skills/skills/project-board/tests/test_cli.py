"""Tests for engine.cli and the board entry point."""
import copy, io, json, os, subprocess, sys, types, unittest
from unittest import mock
from tests.base import BOARD, BoardTest, SKILL_ROOT, fake
import engine
from engine import cli, project as project_mod
STORE_DATA = {}; INBOX = []; WAKE = []; SYNC_CALLS = []; SYNC_ALL = []; SETUP_RUN = []; SHARE_CALLS = []
TIMER_STATE = {"kind": "user", "active": True, "last": None}
def fake_put(pid, repo, op, args, by):
    INBOX.append({"id": "%04d.json" % len(INBOX), "project": pid, "repo": repo, "op": op, "args": copy.deepcopy(args), "by": by})
class FakeStore:
    def __init__(self, project): self.project = project; self.data = STORE_DATA.setdefault(project.id, {"branch": None, "files": {}}); self.blocked = None
    def branch(self): return self.data.get("branch")
    def head(self): return "0" * 40 if self.branch() else None
    def read(self, path): return copy.deepcopy(self.data["files"].get(path))
    def all(self, prefix=""): return {p: copy.deepcopy(v) for p, v in self.data["files"].items() if p.startswith(prefix) and isinstance(v, dict)}
    def log(self, limit=20): return []
    def at(self, moment): return None
    def writable(self): return True
    def change(self, fn, message, trailers=""):
        changes, result = fn(self.read)
        for path, value in changes.items():
            if value is None: self.data["files"].pop(path, None)
            else: self.data["files"][path] = copy.deepcopy(value)
        self.data.setdefault("commits", []).append((str(message) + "\n" + str(trailers)).strip()); return result
    def view(self, sha): return self.read
    def filed(self, entry_id): return str(entry_id) in (self.data["files"].get("requests.json") or {})
class ClosedStdin:
    def isatty(self): return False
    def read(self): raise ValueError("closed")
class TtyStdin:
    def isatty(self): return True
    def read(self): raise AssertionError("must not read a terminal")
def read_text(path):
    with open(path, "r", encoding="utf-8") as handle: return handle.read()
def write_text(path, text):
    with open(path, "w", encoding="utf-8") as handle: handle.write(text)
def decision(**extra):
    raw = {"kind": "decision", "id": "pick-store", "ask": "Which store should hold the record?",
           "explain": "The record must live on a branch so every worktree sees the same board and history.",
           "options": [{"id": "a", "do": "Use a branch", "gain": "history and sync", "cost": "more git calls"},
                       {"id": "b", "do": "Use a file", "gain": "easy to read", "cost": "no history"}],
           "pick": "a", "because": "every worktree needs the same record and audit trail", "undo": "easy"}
    raw.update(extra); return raw
class CliTest(BoardTest):
    def setUp(self):
        super().setUp(); STORE_DATA.clear(); INBOX.clear(); WAKE.clear(); SYNC_CALLS.clear(); SYNC_ALL.clear()
        SETUP_RUN.clear(); SHARE_CALLS.clear(); TIMER_STATE.update({"kind": "user", "active": True, "last": None})
        self.engine = engine; self._saved_modules = {}; self._saved_attrs = {}
        self.store_mod = self._install("store", Store=FakeStore)
        self.inbox_mod = self._install("inbox", put=fake_put, take=lambda pid: [e for e in INBOX if e["project"] == pid])
        self.sync_mod = self._install("sync", wake=lambda project: WAKE.append(project.id), sync=lambda project, by, force=False: SYNC_CALLS.append((project.id, by, force)) or {"ok": True}, sync_all=lambda: SYNC_ALL.append(True))
        self.setup_mod = self._install("setup", run=lambda cwd: SETUP_RUN.append(cwd) or ["made board branch", "already there timer"])
        self.share_mod = self._install("share", share=lambda off=False: SHARE_CALLS.append(("tunnel", off)) or (["stopped"] if off else ["https://board.example.com/"]),
                                        tailscale=lambda port=8088, off=False: SHARE_CALLS.append((port, off)) or (["stopped"] if off else ["http://example.invalid:8088"]),
                                        teardown=lambda: [])
        self.timer_mod = self._install("timer", state=lambda: dict(TIMER_STATE), remove=lambda: "none")
    def tearDown(self):
        for full, mod in self._saved_modules.items():
            if mod is None: sys.modules.pop(full, None)
            else: sys.modules[full] = mod
        for name, (had, value) in self._saved_attrs.items():
            if had: setattr(self.engine, name, value)
            elif hasattr(self.engine, name): delattr(self.engine, name)
        super().tearDown()
    def _install(self, name, **attrs):
        mod = types.ModuleType("engine." + name)
        for key, value in attrs.items(): setattr(mod, key, value)
        full = "engine." + name; self._saved_modules[full] = sys.modules.get(full)
        self._saved_attrs[name] = (hasattr(self.engine, name), getattr(self.engine, name, None))
        sys.modules[full] = mod; setattr(self.engine, name, mod); return mod
    def make_board(self):
        self.repo_path = self.repo(); self.project = project_mod.find(self.repo_path)
        board = {"projectBoard": 1, "name": "demo", "mainRef": "main", "push": False, "lanes": [{"id": "core", "name": "Core", "serial": True}],
                 "limits": {"recordBehindMinutes": 60, "questionHours": 24, "silentMinutes": 20}}
        STORE_DATA[self.project.id] = {"branch": "board", "files": {"board.json": board}}; return self.repo_path
    def run_cli(self, args, cwd=None, stdin=None):
        old_cwd, old_in, old_out, old_argv = os.getcwd(), sys.stdin, sys.stdout, sys.argv
        os.chdir(cwd or getattr(self, "repo_path", self.root)); sys.stdin = stdin if stdin is not None else io.StringIO("")
        buf = io.StringIO(); sys.stdout = buf; sys.argv = ["board"] + list(args)
        try: code = cli.main(list(args))
        finally: os.chdir(old_cwd); sys.stdin = old_in; sys.stdout = old_out; sys.argv = old_argv
        return code, buf.getvalue().strip()
    def record(self, path): return STORE_DATA[self.project.id]["files"].get(path)
    def test_forms_help_and_usage(self):
        root = os.path.join(SKILL_ROOT, "forms")
        for name in ("decision.json", "action.json", "part.json"):
            text = read_text(os.path.join(root, name)); data = json.loads(text)
            self.assertLessEqual(len(text), 900); self.assertTrue(data and all(isinstance(v, str) and v.strip() for v in data.values()))
        code, out = self.board("help"); self.assertEqual(code, 0)
        self.assertEqual(out, read_text(os.path.join(root, "note.md")).strip())
        code, out = self.board("ask"); self.assertEqual(code, 0); self.assertIn('"kind": "decision"', out); self.assertIn("board ask - <<'END' ... END", out)
        code, out = self.board("ask", "--action"); self.assertEqual(code, 0); self.assertIn('"kind": "action"', out); self.assertNotIn('"options"', out)
        code, out = self.board("part"); self.assertEqual(code, 0); self.assertIn('"name": "short name the owner uses"', out)
        code, out = self.board("no-such-command"); self.assertEqual(code, 2)
        code, out = self.run_cli([]); self.assertEqual(code, 0)
    def test_outside_repository_and_not_set_up(self):
        code, out = self.board("note", "hello"); self.assertEqual((code, out), (1, "This folder is in no git repository."))
        repo = self.repo()
        code, out = self.run_cli(["note", "hello"], cwd=repo); self.assertEqual((code, out), (1, "This project has no board yet. Run: board setup"))
        code, out = self.run_cli(["check"], cwd=repo); self.assertEqual((code, out), (1, "This project has no board yet. Run: board setup"))
    def test_ask_good_missing_and_set(self):
        self.make_board(); raw = decision(explain="short", pick="", because="", undo=None)
        raw["ask"] = "Is FOO ready for Q1.2 and #12?"; raw["terms"] = {}
        code, out = self.run_cli(["ask", "-"], stdin=io.StringIO(json.dumps(raw)))
        self.assertEqual(code, 0); lines = out.splitlines(); self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], "Saved: pick-store. The owner sees it in a moment.")
        self.assertIn("Not fully explained yet:", lines[1]); self.assertIn("FOO", lines[1]); self.assertIn("Q1.2", lines[1]); self.assertIn("#12", lines[1])
        self.assertLess(len(out), 300)
        code, out = self.run_cli(["set", "pick-store", "explain=This explanation is long enough to pass the minimum length easily.",
                                  "pick=a", "because=branch gives history", "undo=easy", "terms.FOO=a short form", "terms.Q1.2=a quarter", "terms.#12=an issue"])
        self.assertEqual(code, 0); item = self.record("decisions/pick-store.json")
        self.assertNotIn("explain", item["missing"]); self.assertNotIn("FOO", item["missing"]); self.assertEqual(item["terms"]["FOO"], "a short form"); self.assertLess(len(out), 300)
        code, out = self.run_cli(["set", "pick-store", 'options:=[{"id":"a","do":"Use a branch","gain":"history","cost":"calls"},{"id":"b","do":"Use a file","gain":"read","cost":"none"}]'])
        self.assertEqual(code, 0); self.assertEqual(self.record("decisions/pick-store.json")["missing"], [])
        code, out = self.run_cli(["set", "pick-store", "terms.WRONG:={"]); self.assertEqual(code, 1)
        protocol = fake("ghp_", "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5")
        code, out = self.run_cli(["ask", "-"], stdin=io.StringIO(json.dumps(decision(id="secret-one", because="use " + protocol))))
        self.assertEqual(code, 1); self.assertIn("secret", out.lower())
        code, out = self.run_cli(["ask", "-"], stdin=io.StringIO("{not json")); self.assertEqual(code, 1); self.assertIn("Invalid JSON", out)
        code, out = self.run_cli(["ask", "-"], stdin=io.StringIO(json.dumps(decision(id="Bad Id")))); self.assertEqual(code, 1); self.assertIn("Bad id", out)
    def test_known_terms_and_action_form(self):
        self.make_board(); STORE_DATA[self.project.id]["files"]["terms/foo.json"] = {"word": "FOO", "meaning": "a short form"}
        code, out = self.run_cli(["ask", "-"], stdin=io.StringIO(json.dumps(decision(id="ready-now", ask="Is FOO ready?"))))
        self.assertEqual(code, 0); self.assertEqual(len(out.splitlines()), 1)
        raw2 = decision(id="owner-action", kind="action", steps=[], ask="Please do the owner step")
        raw2.pop("options"); raw2.pop("pick"); raw2.pop("because")
        code, out = self.run_cli(["ask", "--action", "-"], stdin=io.StringIO(json.dumps(raw2))); self.assertEqual(code, 0); self.assertIn("steps", out)
        clean = {"id": "owner-action", "ask": raw2["ask"], "explain": raw2["explain"], "terms": {}, "steps": ["Open the page", "Rotate the value"], "undo": "easy"}
        code, out = self.run_cli(["ask", "--action", "-"], stdin=io.StringIO(json.dumps(clean))); self.assertEqual(code, 0); self.assertEqual(len(out.splitlines()), 1)
        self.assertEqual(self.record("decisions/owner-action.json")["kind"], "action")
    def test_answer_again_peers_and_save_file(self):
        self.make_board(); code, out = self.run_cli(["ask", "-"], stdin=io.StringIO(json.dumps(decision(about=["ticket #4"]))))
        self.assertEqual(code, 0)
        code, out = self.run_cli(["ask", "-"], stdin=io.StringIO(json.dumps(decision(id="other-question", ask="Which lane comes first?", about=["ticket #4"]))))
        self.assertEqual(code, 0); self.assertIn("Also open:", out); self.assertIn("pick-store", out); self.assertEqual(len(out.splitlines()), 2)
        path = os.path.join(self.root, "form.json"); write_text(path, json.dumps(decision(id="from-file", ask="Which file form works?")))
        code, out = self.run_cli(["ask", path]); self.assertEqual(code, 0)
        code, out = self.run_cli(["answer", "pick-store", "a", "--words", "Use a branch.", "--home", "ticket #7"])
        self.assertEqual(code, 0); self.assertLess(len(out), 300); item = self.record("decisions/pick-store.json")
        self.assertEqual(item["state"], "answered"); self.assertEqual(item["answer"]["option"], "a"); self.assertEqual(item["home"], "ticket #7")
        code, out = self.run_cli(["ask", "-"], stdin=io.StringIO(json.dumps(decision())))
        self.assertEqual(code, 1); self.assertIn('answered already; ask again with "again": "<why>"', out)
        code, out = self.run_cli(["set", "pick-store", "ask=Something else?"]); self.assertEqual(code, 1); self.assertIn("answered already", out)
        code, out = self.run_cli(["ask", "-"], stdin=io.StringIO(json.dumps(decision(again="owner changed their mind")))); self.assertEqual(code, 0)
        item = self.record("decisions/pick-store.json"); self.assertEqual(item["state"], "waiting"); self.assertIsNone(item["answer"]); self.assertEqual(item["why"], "owner changed their mind")
        old = self.record("decisions/pick-store-old.json"); self.assertEqual(old["id"], "pick-store-old"); self.assertEqual(old["state"], "answered")
        self.assertEqual(old["answer"]["words"], "Use a branch."); self.assertEqual(old["ask"], decision()["ask"])
        code, out = self.run_cli(["answer", "pick-store", "z", "--words", "x"]); self.assertEqual(code, 1); self.assertIn("No option", out)
        code, out = self.run_cli(["answer", "pick-store", "a"]); self.assertEqual(code, 2); self.assertIn("--words", out)
        code, out = self.run_cli(["answer", "pick-missing", "a", "--words", "x"]); self.assertEqual(code, 1); self.assertIn("Unknown id", out); self.assertIn("pick-store", out)
        code, out = self.run_cli(["answer", "pick-store", "-", "--words", "Free text answer"]); self.assertEqual(code, 0); self.assertIsNone(self.record("decisions/pick-store.json")["answer"]["option"])
    def test_part_set_done_bug_fix_note_show(self):
        self.make_board(); raw = {"id": "record-store", "name": "Record store", "lane": "core", "order": 1, "after": ["bank"],
            "goal": "A record on a branch", "state": "planned", "steps": ["Write tests", "Write docs"], "tickets": ["#12"],
            "branches": ["board"], "plan": "main:README.md", "note": "small"}
        code, out = self.run_cli(["part", "-"], stdin=io.StringIO(json.dumps(raw))); self.assertEqual(code, 0); self.assertLess(len(out), 300)
        self.assertRegex(self.record("parts/record-store.json")["plan"], r"^main:README\.md@[0-9a-f]{8}$")
        code, out = self.run_cli(["part", "-"], stdin=io.StringIO(json.dumps(dict(raw, state="shipped")))); self.assertEqual(code, 1)
        code, out = self.run_cli(["part", "-"], stdin=io.StringIO(json.dumps({"id": "bad id", "name": "x"}))); self.assertEqual(code, 1)
        code, out = self.run_cli(["set", "record-store", "state=approved", "order:=3"]); self.assertEqual(code, 0); self.assertLess(len(out), 300)
        self.assertEqual(self.record("parts/record-store.json")["state"], "approved"); self.assertEqual(self.record("parts/record-store.json")["order"], 3)
        code, out = self.run_cli(["set", "record-store", "state=building"]); self.assertEqual(code, 1)
        code, out = self.run_cli(["done", "record-store", "1"]); self.assertEqual(code, 0); self.assertLess(len(out), 300); self.assertTrue(self.record("parts/record-store.json")["steps"][0]["done"])
        code, out = self.run_cli(["done", "record-store", "Write"]); self.assertEqual(code, 1); self.assertIn("Ambiguous", out)
        code, out = self.run_cli(["done", "record-store", "Write docs"]); self.assertEqual(code, 0)
        code, out = self.run_cli(["done", "record-store", "2"]); self.assertEqual(code, 1)
        code, out = self.run_cli(["done", "record-store"]); self.assertEqual(code, 2)
        code, out = self.run_cli(["done", "pick-store"]); self.assertEqual(code, 1); self.assertIn("Unknown id", out)
        code, out = self.run_cli(["bug", "record-store", "The link is broken", "--ticket", "#5"]); self.assertEqual(code, 0); self.assertLess(len(out), 300)
        bug = self.record("parts/record-store.json")["bug"]; self.assertEqual(bug["what"], "The link is broken"); self.assertEqual(bug["ticket"], "#5"); self.assertTrue(bug["since"])
        code, out = self.run_cli(["fix", "record-store"]); self.assertEqual(code, 0); self.assertLess(len(out), 300); self.assertIsNone(self.record("parts/record-store.json")["bug"])
        code, out = self.run_cli(["fix", "nope"]); self.assertEqual(code, 1); self.assertIn("Unknown id", out)
        code, out = self.run_cli(["note", "Owner prefers short updates"]); self.assertEqual(code, 0); self.assertLess(len(out), 300)
        self.assertEqual(self.record("notes/owner-prefers-short-updates.json")["kind"], "note")
        code, out = self.run_cli(["note", "--task", "Ask for the token"]); self.assertEqual(code, 0); self.assertEqual(self.record("notes/ask-for-the-token.json")["kind"], "task")
        code, out = self.run_cli(["note"]); self.assertEqual(code, 2)
        code, out = self.run_cli(["note", "token " + fake("sk-", "abc123456789")]); self.assertEqual(code, 1); self.assertIn("secret", out.lower())
        code, out = self.run_cli(["show", "owner-prefers-short-updates"]); self.assertEqual(code, 0); self.assertEqual(json.loads(out)["kind"], "note")
        code, out = self.run_cli(["show"]); self.assertEqual(code, 0); self.assertLessEqual(len(out.splitlines()), 3)
        code, out = self.run_cli(["show", "board"]); self.assertEqual(code, 0); self.assertEqual(json.loads(out)["projectBoard"], 1)
        code, out = self.run_cli(["show", "record-stor"]); self.assertEqual(code, 1); self.assertIn("record-store", out)
        code, out = self.run_cli(["done", "record-store", "1"]); self.assertEqual(code, 1)
    def test_done_step_says_it_counts_when_merged(self):
        self.make_board()
        raw = {"id": "mover", "name": "Mover", "lane": "core", "state": "planned", "steps": ["Build it", "Merge it"]}
        code, out = self.run_cli(["part", "-"], stdin=io.StringIO(json.dumps(raw))); self.assertEqual(code, 0, out)
        code, out = self.run_cli(["done", "mover", "Build it"])
        self.assertEqual(code, 0, out); self.assertTrue(self.record("parts/mover.json")["steps"][0]["done"])
        self.assertIn("A step counts as done when it is merged into main. Only built? Take the mark away: board set <part> steps:=...", out)
        STORE_DATA[self.project.id]["files"]["board.json"].pop("mainRef")
        code, out = self.run_cli(["done", "mover", "Merge it"])
        self.assertEqual(code, 0, out); self.assertIn("merged into the main branch. Only built?", out)
        code, out = self.run_cli(["ask", "-"], stdin=io.StringIO(json.dumps(decision()))); self.assertEqual(code, 0)
        code, out = self.run_cli(["answer", "pick-store", "a", "--words", "Use the branch."]); self.assertEqual(code, 0, out)
        code, out = self.run_cli(["done", "pick-store"])
        self.assertEqual(code, 0, out); self.assertNotIn("Only built?", out)
        code, out = self.run_cli(["done", "mover"])
        self.assertEqual(code, 2, out); self.assertNotIn("Only built?", out)
    def test_decision_done_ok_and_check(self):
        self.make_board(); code, out = self.run_cli(["ask", "-"], stdin=io.StringIO(json.dumps(decision()))); self.assertEqual(code, 0)
        code, out = self.run_cli(["done", "pick-store"]); self.assertEqual(code, 1); self.assertIn("Not answered yet", out)
        code, out = self.run_cli(["answer", "pick-store", "a", "--words", "Use a branch."]); self.assertEqual(code, 0)
        now = project_mod.now(); state = self.project.state_dir; os.makedirs(os.path.join(state, "sources"), exist_ok=True)
        project_mod.write_json(os.path.join(state, "sync.json"), {"at": now})
        project_mod.write_json(os.path.join(state, "sources", "git.json"), {"at": now, "facts": {"branches": []}})
        code, out = self.run_cli(["check"]); self.assertEqual(code, 0); self.assertIn("not carried out", out)
        code, out = self.run_cli(["done", "pick-store"]); self.assertEqual(code, 0); self.assertLess(len(out), 300); self.assertEqual(self.record("decisions/pick-store.json")["state"], "done")
        code, out = self.run_cli(["done", "pick-store"]); self.assertEqual(code, 1)
        code, out = self.run_cli(["check"]); self.assertEqual((code, out), (0, "Nothing is due."))
        checks = project_mod.read_json(os.path.join(state, "checks.json"), {}); self.assertEqual(sorted(checks), ["*"]); self.assertEqual(sorted(checks["*"]), ["at", "by"])
        code, out = self.run_cli(["ok", "pick-store"]); self.assertEqual(code, 0); self.assertIn("checked", out)
        code, out = self.run_cli(["ok", "pick-missing"]); self.assertEqual(code, 1); self.assertIn("pick-store", out)
        TIMER_STATE["active"] = False; STORE_DATA[self.project.id]["files"]["board.json"]["limits"] = {"questionHours": 1}
        os.unlink(os.path.join(state, "checks.json"))
        old = decision(id="old-question", ask="Is FOO ready?", explain="short"); old.pop("options")
        code, _ = self.run_cli(["ask", "-"], stdin=io.StringIO(json.dumps(old))); self.assertEqual(code, 0)
        item = STORE_DATA[self.project.id]["files"]["decisions/old-question.json"]; item["asked"] = "2020-01-01T00:00:00+00:00"; item["missing"] = []
        project_mod.write_json(os.path.join(state, "sync.json"), {"at": "2020-01-01T00:00:00+00:00"})
        project_mod.write_json(os.path.join(state, "sources", "git.json"), {"at": "2020-01-01T00:00:00+00:00", "facts": {"branches": []}})
        code, out = self.run_cli(["check"]); self.assertEqual(code, 0); self.assertIn("The timer is stopped.", out)
        self.assertIn("The refresh stopped: the facts are older than 10 minutes.", out); self.assertIn("not confirmed for 1 hours", out); self.assertLessEqual(len(out.splitlines()), 10)
        for index in range(12):
            item = decision(id="q-%d" % index, ask="Question %d?" % index, explain="short"); item["missing"] = ["explain"]; item["state"] = "waiting"; item["asked"] = "2026-01-01T00:00:00+00:00"
            STORE_DATA[self.project.id]["files"]["decisions/q-%d.json" % index] = item
        code, out = self.run_cli(["check"]); self.assertLessEqual(len(out.splitlines()), 10); self.assertTrue(out.splitlines()[-1].endswith("more."))
    def test_board_settings_are_checked_and_plans_must_exist(self):
        self.make_board(); board = STORE_DATA[self.project.id]["files"]["board.json"]
        code, out = self.run_cli(["set", "board", 'lanes:=[{"id":"core","name":"Core","serial":true},{"id":"side","name":"Side","serial":false}]', "limits.questionHours:=48",
                                  'adapters.github:={"on": false}', 'readRefs:=["origin/dev", {"ref": "docs/plans", "paths": ["docs/*"]}]', "push:=false"])
        self.assertEqual(code, 0, out); self.assertLessEqual(len(out.splitlines()), 3); board = self.record("board.json")
        self.assertEqual([l["id"] for l in board["lanes"]], ["core", "side"]); self.assertEqual(board["limits"]["questionHours"], 48)
        self.assertEqual(board["adapters"], {"github": {"on": False}}); self.assertEqual(board["readRefs"][1]["paths"], ["docs/*"]); self.assertIs(board["push"], False)
        code, out = self.run_cli(["set", "board", 'adapters.github:={"on": true, "note": "x"}']); self.assertEqual(code, 0, out)
        self.assertEqual(self.record("board.json")["adapters"]["github"], {"on": True, "note": "x"})
        for bad in ("projectBoard:=2", "push:=yes", "limits.nope:=1", "adapters.nope:={}", 'adapters.git:={"on": "no"}',
                    "lanes:=[]", 'lanes:=[{"id": "Bad Id", "name": "x", "serial": true}]', "readRefs:=[{}]", "limits.questionHours:=-1"):
            code, out = self.run_cli(["set", "board", bad]); self.assertEqual(code, 1, bad); self.assertTrue(out); self.assertLess(len(out), 200)
        self.assertEqual(self.record("board.json")["projectBoard"], 1); self.assertEqual(self.record("board.json")["name"], "demo")
        raw = {"id": "p1", "name": "Part one", "plan": "main:README.md"}; code, out = self.run_cli(["part", "-"], stdin=io.StringIO(json.dumps(raw))); self.assertEqual(code, 0, out)
        self.assertRegex(self.record("parts/p1.json")["plan"], r"^main:README\.md@[0-9a-f]{8}$")
        for bad, why in (("main:nope.md", "no file nope.md"), ("nope:README.md", "no branch nope"), ("README.md", "branch>:<path")):
            code, out = self.run_cli(["set", "p1", "plan=" + bad]); self.assertEqual(code, 1, bad); self.assertIn(why, out)
        code, out = self.run_cli(["set", "p1", "plan:=null"]); self.assertEqual(code, 0, out); self.assertIsNone(self.record("parts/p1.json")["plan"])
    def test_sandbox_inbox_and_apply_same_result(self):
        self.make_board()
        with mock.patch.object(FakeStore, "writable", return_value=False):
            code, out = self.run_cli(["note", "Owner wants tests"]); self.assertEqual(code, 0); self.assertEqual(out, "Saved: note owner-wants-tests.")
            self.assertIsNone(self.record("notes/owner-wants-tests.json")); self.assertEqual(len(INBOX), 1); self.assertEqual(WAKE, [])
            entry = INBOX[-1]; self.assertEqual(cli.apply(self.project, entry["op"], entry["args"], entry["by"]), out.splitlines())
            self.assertEqual(self.record("notes/owner-wants-tests.json")["text"], "Owner wants tests")
            raw = decision(id="sandbox-ask"); code, out = self.run_cli(["ask", "-"], stdin=io.StringIO(json.dumps(raw))); self.assertEqual(code, 0)
            self.assertIsNone(self.record("decisions/sandbox-ask.json")); entry = INBOX[-1]
            self.assertEqual(cli.apply(self.project, entry["op"], entry["args"], entry["by"]), out.splitlines())
            self.assertEqual(self.record("decisions/sandbox-ask.json")["ask"], raw["ask"])
            code, out = self.run_cli(["ok", "sandbox-ask"]); self.assertEqual(code, 0); self.assertEqual(INBOX[-1]["op"], "ok")
            cli.apply(self.project, INBOX[-1]["op"], INBOX[-1]["args"], INBOX[-1]["by"])
            self.assertIn("sandbox-ask", project_mod.read_json(os.path.join(self.project.state_dir, "checks.json"), {}))
        code, out = self.run_cli(["note", "Normal save"]); self.assertEqual(code, 0); self.assertIn(self.project.id, WAKE)
    def test_no_command_hangs_on_stdin_modes(self):
        self.make_board(); commands = [["help"], ["ask"], ["ask", "--action"], ["part"], ["show"], ["check"], ["note", "x"], ["ask", "-"], ["part", "-"]]
        for variant in (ClosedStdin(), io.StringIO(""), TtyStdin()):
            for args in commands: code, out = self.run_cli(args, stdin=variant); self.assertIn(code, (0, 1, 2))
        code, out = self.run_cli(["ask", "-"], stdin=TtyStdin()); self.assertEqual(code, 2); self.assertIn("terminal", out)
        code, out = self.run_cli(["part", "-"], stdin=ClosedStdin()); self.assertEqual(code, 1); self.assertIn("Invalid JSON", out)
    def test_engine_commands(self):
        self.make_board(); code, out = self.run_cli(["setup"]); self.assertEqual(code, 0); self.assertEqual(out.splitlines(), ["made board branch", "already there timer"]); self.assertEqual(SETUP_RUN, [self.repo_path])
        code, out = self.run_cli(["setup"], cwd=self.root); self.assertEqual(code, 1)
        code, out = self.run_cli(["sync", "--all"]); self.assertEqual(code, 0); self.assertEqual(SYNC_ALL, [True])
        code, out = self.run_cli(["sync", "--force"]); self.assertEqual(code, 0); self.assertEqual(SYNC_CALLS[-1][0], self.project.id); self.assertTrue(SYNC_CALLS[-1][2])
        code, out = self.run_cli(["sync", "--bogus"]); self.assertEqual(code, 2)
        code, out = self.run_cli(["share"]); self.assertEqual(code, 0); self.assertEqual(SHARE_CALLS[-1], ("tunnel", False))
        code, out = self.run_cli(["share", "--port", "9000"]); self.assertEqual(code, 2); self.assertIn("Usage:", out)
        code, out = self.run_cli(["share", "--tailscale", "--port", "9000", "--off"]); self.assertEqual(code, 0); self.assertEqual(SHARE_CALLS[-1], (9000, True))
        code, out = self.run_cli(["share", "--port", "x"]); self.assertEqual(code, 2)
        code, out = self.run_cli(["share"], cwd=self.root); self.assertEqual(code, 1)
        code, out = self.run_cli(["where"]); self.assertEqual(code, 0); self.assertEqual(out.splitlines(), ["file://" + os.path.join(self.project.site_dir, "index.html")])
        project_mod.write_json(os.path.join(self.home, "share.json"), {"url": "https://box.example/", "port": 8088})
        code, out = self.run_cli(["where"]); self.assertEqual(code, 0); self.assertEqual(out.splitlines(), ["https://box.example/", "file://" + os.path.join(self.project.site_dir, "index.html")])
        project_mod.write_json(os.path.join(self.home, "tunnel.json"), {"url": "https://tunnel.example/", "port": 8089})
        code, out = self.run_cli(["where"]); self.assertEqual(code, 0); self.assertEqual(out.splitlines(), ["https://tunnel.example/", "file://" + os.path.join(self.project.site_dir, "index.html")])
        code, out = self.run_cli(["where", "extra"]); self.assertEqual(code, 2)
        project_mod.register(self.project, "tester"); code, out = self.run_cli(["remove", self.project.id]); self.assertEqual(code, 0); self.assertIn("Removed", out)
        code, out = self.run_cli(["remove", "missing-id"]); self.assertEqual(code, 1)
        code, out = self.run_cli(["remove"], cwd=self.root); self.assertEqual(code, 1)
    def test_board_handover_and_no_loop(self):
        target = os.path.join(self.root, "newer"); os.makedirs(os.path.join(target, "engine"))
        write_text(os.path.join(target, "engine", "__init__.py"), 'VERSION = "9.9.9"\n')
        write_text(os.path.join(target, "board"), '#!/usr/bin/env python3\nprint("newer engine")\n')
        import hashlib
        files = {}
        for rel in ("engine/__init__.py", "board"):
            with open(os.path.join(target, rel), "rb") as handle:
                files[rel] = hashlib.sha256(handle.read()).hexdigest()
        project_mod.write_json(os.path.join(target, "files.json"), {"version": "9.9.9", "files": files})
        os.makedirs(self.home, exist_ok=True)
        project_mod.write_json(os.path.join(self.home, "engine.json"), {"version": "9.9.9", "path": target, "timer": "user"})
        env = os.environ.copy(); result = subprocess.run([BOARD, "help"], capture_output=True, text=True, env=env, timeout=20)
        self.assertEqual(result.returncode, 0); self.assertEqual(result.stdout.strip(), "newer engine")
        env["PROJECT_BOARD_HANDOFF"] = "1"; result = subprocess.run([BOARD, "help"], capture_output=True, text=True, env=env, timeout=20)
        self.assertEqual(result.returncode, 0); self.assertIn("## Project board", result.stdout)
        older = os.path.join(self.root, "older"); os.makedirs(os.path.join(older, "engine"))
        write_text(os.path.join(older, "engine", "__init__.py"), 'VERSION = "0.0.1"\n')
        project_mod.write_json(os.path.join(self.home, "engine.json"), {"version": "0.0.1", "path": older}); env.pop("PROJECT_BOARD_HANDOFF")
        result = subprocess.run([BOARD, "help"], capture_output=True, text=True, env=env, timeout=20); self.assertIn("## Project board", result.stdout)
        project_mod.write_json(os.path.join(self.home, "engine.json"), {"path": SKILL_ROOT})
        result = subprocess.run([BOARD, "help"], capture_output=True, text=True, env=env, timeout=20); self.assertIn("## Project board", result.stdout)
    def race(self, path, **fields):
        """Another agent changes the record just before the transaction reads it."""
        real = FakeStore.change
        def change(store_self, fn, message, trailers=""):
            STORE_DATA[store_self.project.id]["files"].setdefault(path, {}).update(fields)
            return real(store_self, fn, message, trailers)
        return mock.patch.object(FakeStore, "change", change)
    def ask_one(self, **extra):
        code, out = self.run_cli(["ask", "-"], stdin=io.StringIO(json.dumps(decision(**extra)))); self.assertEqual(code, 0, out); return out
    def test_a_request_that_was_filed_before_is_not_filed_again(self):
        self.make_board()
        with mock.patch.object(FakeStore, "writable", return_value=False):
            code, out = self.run_cli(["note", "Once only"]); self.assertEqual(code, 0, out)
        entry = INBOX[-1]
        self.assertEqual(cli.apply(self.project, entry), out.splitlines())
        commits = STORE_DATA[self.project.id]["commits"]
        self.assertEqual(self.record("requests.json"), {entry["id"]: {"at": entry["args"]["now"], "item": "once-only"}})
        self.assertFalse(any("Request: " in text for text in commits), commits)
        self.assertEqual(cli.apply(self.project, entry), ["Already filed: %s." % entry["id"]])
        self.assertEqual(len(STORE_DATA[self.project.id]["commits"]), len(commits))
    def test_an_answer_is_refused_when_the_question_changed_meanwhile(self):
        self.make_board(); self.ask_one()
        with self.race("decisions/pick-store.json", ask="Approve B instead?"):
            code, out = self.run_cli(["answer", "pick-store", "a", "--words", "yes"])
        self.assertEqual(code, 1)
        self.assertIn("The question changed meanwhile. It now asks: Approve B instead?", out)
        self.assertIn("board show pick-store", out)
        item = self.record("decisions/pick-store.json")
        self.assertIsNone(item["answer"]); self.assertEqual(item["state"], "waiting")
        code, out = self.run_cli(["answer", "pick-store", "a", "--words", "yes"]); self.assertEqual(code, 0, out)
        self.assertEqual(self.record("decisions/pick-store.json")["answer"]["words"], "yes")
    def test_set_and_done_on_a_question_carry_the_revision_too(self):
        self.make_board(); self.ask_one()
        with self.race("decisions/pick-store.json", ask="Something else?"):
            code, out = self.run_cli(["set", "pick-store", "undo=hard"]); self.assertEqual(code, 1); self.assertIn("changed meanwhile", out)
        self.assertEqual(self.record("decisions/pick-store.json")["undo"], "easy")
        code, out = self.run_cli(["answer", "pick-store", "a", "--words", "yes"]); self.assertEqual(code, 0, out)
        with self.race("decisions/pick-store.json", ask="Something else again?"):
            code, out = self.run_cli(["done", "pick-store"]); self.assertEqual(code, 1); self.assertIn("changed meanwhile", out)
        self.assertEqual(self.record("decisions/pick-store.json")["state"], "answered")
    def test_a_queued_change_is_rejected_when_the_field_changed_meanwhile(self):
        self.make_board(); board = STORE_DATA[self.project.id]["files"]["board.json"]
        with mock.patch.object(FakeStore, "writable", return_value=False):
            code, out = self.run_cli(["set", "board", "limits.questionHours:=48"]); self.assertEqual(code, 0, out)
            entry = INBOX[-1]
            self.assertEqual(entry["args"]["expected"], {"board.json": {"limits.questionHours": 24}})
            code, out = self.run_cli(["part", "-"], stdin=io.StringIO(json.dumps({"id": "p1", "name": "Part one", "note": "from the sandbox"}))); self.assertEqual(code, 0, out)
            part_entry = INBOX[-1]
            self.assertEqual(part_entry["args"]["expected"], {"parts/p1.json": {"id": "absent"}})
        board["limits"]["questionHours"] = 12
        with self.assertRaises(ValueError) as caught:
            cli.apply(self.project, entry["op"], entry["args"], entry["by"])
        self.assertIn("changed meanwhile: limits.questionHours", str(caught.exception))
        self.assertEqual(board["limits"]["questionHours"], 12)
        STORE_DATA[self.project.id]["files"]["parts/p1.json"] = {"id": "p1", "name": "Part one", "note": "from the live board", "steps": [], "state": "idea"}
        with self.assertRaises(ValueError) as caught:
            cli.apply(self.project, part_entry["op"], part_entry["args"], part_entry["by"])
        self.assertIn("the id is taken", str(caught.exception))
        self.assertEqual(self.record("parts/p1.json")["note"], "from the live board")
        board["limits"]["questionHours"] = 24
        cli.apply(self.project, entry["op"], entry["args"], entry["by"])
        self.assertEqual(self.record("board.json")["limits"]["questionHours"], 48)
    def test_a_queued_note_is_rejected_when_its_id_is_taken(self):
        self.make_board()
        with mock.patch.object(FakeStore, "writable", return_value=False):
            code, out = self.run_cli(["note", "Owner wants tests"]); self.assertEqual(code, 0, out)
        self.assertEqual(out, "Saved: note owner-wants-tests.")
        entry = INBOX[-1]; self.assertEqual(entry["args"]["id"], "owner-wants-tests")
        STORE_DATA[self.project.id]["files"]["notes/owner-wants-tests.json"] = {"id": "owner-wants-tests", "kind": "note", "text": "something else", "at": "2026-01-01T00:00:00+00:00", "by": "x", "done": None}
        with self.assertRaises(ValueError) as caught:
            cli.apply(self.project, entry["op"], entry["args"], entry["by"])
        self.assertIn("the id is taken", str(caught.exception))
        self.assertEqual(self.record("notes/owner-wants-tests.json")["text"], "something else")
        self.assertIsNone(self.record("notes/owner-wants-tests-2.json"))
    def test_a_queued_entry_carries_the_id_it_told_the_agent(self):
        self.make_board()
        with mock.patch.object(FakeStore, "writable", return_value=False):
            code, out = self.run_cli(["ask", "-"], stdin=io.StringIO(json.dumps(decision(id=None, ask="Which store?")))); self.assertEqual(code, 0, out)
        told = out.split()[1].rstrip(".")
        entry = INBOX[-1]; self.assertEqual(entry["args"]["raw"]["id"], told)
        cli.apply(self.project, entry["op"], entry["args"], entry["by"])
        self.assertIsNotNone(self.record("decisions/%s.json" % told))
    def test_a_failed_read_is_an_error_not_an_empty_record(self):
        self.make_board()
        STORE_DATA[self.project.id]["files"]["notes/ship-now.json"] = {"id": "ship-now", "kind": "note", "text": "Ship now!", "at": "2026-01-01T00:00:00+00:00", "by": "tester", "done": None}
        real_read, real_all = FakeStore.read, FakeStore.all
        def read(store_self, path):
            if str(path).startswith("notes/"): raise RuntimeError("git failed")
            return real_read(store_self, path)
        def all_(store_self, prefix=""):
            if str(prefix).startswith("notes/"): raise RuntimeError("git failed")
            return real_all(store_self, prefix)
        with mock.patch.object(FakeStore, "read", read), mock.patch.object(FakeStore, "all", all_):
            code, out = self.run_cli(["note", "Ship now?"])
        self.assertEqual(code, 1); self.assertIn("git failed", out)
        self.assertEqual(self.record("notes/ship-now.json")["text"], "Ship now!")
        self.assertIsNone(self.record("notes/ship-now-2.json"))
    def test_part_for_an_existing_id_keeps_what_the_form_leaves_out(self):
        self.make_board()
        code, out = self.run_cli(["part", "-"], stdin=io.StringIO(json.dumps({"id": "p1", "name": "Part one", "steps": ["one"], "note": "keep"}))); self.assertEqual(code, 0, out)
        code, out = self.run_cli(["set", "p1", 'bug:={"what": "boom", "since": "2026-01-01T00:00:00+00:00"}']); self.assertEqual(code, 0, out)
        code, out = self.run_cli(["part", "-"], stdin=io.StringIO(json.dumps({"id": "p1", "name": "Part one, renamed"}))); self.assertEqual(code, 0, out)
        item = self.record("parts/p1.json")
        self.assertEqual(item["name"], "Part one, renamed"); self.assertEqual(item["note"], "keep"); self.assertEqual(item["bug"]["what"], "boom")
        self.assertEqual(item["steps"], [{"name": "one"}])
        code, out = self.run_cli(["part", "-"], stdin=io.StringIO(json.dumps({"id": "p1", "name": "Part one", "note": None, "bug": None}))); self.assertEqual(code, 0, out)
        item = self.record("parts/p1.json")
        self.assertEqual(item["note"], ""); self.assertIsNone(item["bug"]); self.assertEqual(item["steps"], [{"name": "one"}])
    def test_push_false_is_read_as_a_boolean(self):
        self.make_board()
        code, out = self.run_cli(["set", "board", "push=false"]); self.assertEqual(code, 0, out)
        self.assertIs(self.record("board.json")["push"], False)
        code, out = self.run_cli(["set", "board", "push=true"]); self.assertEqual(code, 0, out); self.assertIs(self.record("board.json")["push"], True)
        code, out = self.run_cli(["set", "board", "push=maybe"]); self.assertEqual(code, 1)
    def test_a_branch_open_in_a_working_folder_saves_for_later(self):
        self.make_board()
        def blocked(store_self):
            store_self.blocked = "the branch board is open in a working folder. Switch that folder to another branch."
            return False
        with mock.patch.object(FakeStore, "writable", blocked):
            code, out = self.run_cli(["note", "Later please"])
        self.assertEqual(code, 0)
        self.assertEqual(out, "Saved for later: the branch board is open in a working folder. Switch that folder to another branch.")
        self.assertEqual(len(INBOX), 1); self.assertIsNone(self.record("notes/later-please.json"))
    def test_check_does_not_nag_about_a_question_that_can_wait(self):
        self.make_board(); state = self.project.state_dir; now = project_mod.now()
        project_mod.write_json(os.path.join(state, "sync.json"), {"at": now})
        project_mod.write_json(os.path.join(state, "sources", "git.json"), {"at": now, "facts": {"branches": []}})
        import datetime
        asked = (datetime.datetime.fromisoformat(now) - datetime.timedelta(days=2)).isoformat()
        old = decision(id="can-wait", ask="Is FOO ready?"); old.pop("options"); old["missing"] = []; old["state"] = "waiting"; old["asked"] = asked
        STORE_DATA[self.project.id]["files"]["decisions/can-wait.json"] = old
        old["later"] = True
        code, out = self.run_cli(["check"]); self.assertEqual((code, out), (0, "Nothing is due."))
        checks = os.path.join(state, "checks.json")
        old["later"] = False; project_mod.write_json(checks, {})
        code, out = self.run_cli(["check"]); self.assertIn("not confirmed", out)
        old["later"] = True; old["asked"] = (datetime.datetime.fromisoformat(now) - datetime.timedelta(days=8)).isoformat(); project_mod.write_json(checks, {})
        code, out = self.run_cli(["check"]); self.assertIn("not confirmed", out)
        self.ask_one()
        code, out = self.run_cli(["set", "pick-store", "later:=true"]); self.assertEqual(code, 0, out)
        self.assertIs(self.record("decisions/pick-store.json")["later"], True)
if __name__ == "__main__": unittest.main()
