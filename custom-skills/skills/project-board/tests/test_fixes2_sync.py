"""Tests for the second round of fixes: inbox, visibility, identity, cleaning, adapters and deadlines."""
import fcntl, hashlib, json, os, shutil, subprocess, sys, time, types
from unittest import mock
from tests.base import BOARD, BoardTest, SKILL_ROOT
from tests.test_sync import CombineStub, settings
from engine import cli, combine, inbox, project, ring, setup, store as store_mod, sync, sync_inbox, sync_sources


class Fixes2SyncTest(BoardTest):
    def board_for(self, repo, adapters=None):
        found = project.find(repo)
        project.register(found, "tester")
        cfg = settings()
        if adapters is not None:
            cfg["adapters"] = adapters
        store_mod.Store(found).create(cfg)
        return found

    def test_inbox_stays_until_success_then_rejects_after_five_or_refusal(self):
        found = self.board_for(self.repo())
        inbox.put(found.id, found.repo, "note", {"text": "Keep me"}, "tester")
        bad = os.path.join(self.inbox, found.id, "bad")
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[]), \
                mock.patch.object(cli, "apply", side_effect=project.GitError("git is locked")), \
                mock.patch.object(sync_inbox, "_due", return_value=True):
            for _ in range(6):
                sync.sync(found, "tester")
                self.assertEqual(len(inbox.entries(found.id)), 1)
            self.assertFalse(os.path.isdir(bad), "transient failures are never quarantined")
        inbox.put(found.id, found.repo, "note", {"text": ""}, "tester")
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[]), \
                mock.patch.object(sync_inbox, "_due", return_value=True):
            sync.sync(found, "tester")
        self.assertEqual(inbox.entries(found.id), [])
        self.assertEqual(len(os.listdir(bad)), 1)
        refused = project.read_json(os.path.join(bad, os.listdir(bad)[0]))
        self.assertTrue(refused["why"])

    def test_sync_all_keeps_setup_request_until_success_or_five_failures(self):
        repo = self.repo()
        found = project.find(repo)
        self.assertFalse(os.path.isfile(os.path.join(self.home, "projects", found.id + ".json")))
        inbox.put(found.id, found.repo, "setup", {"repo": repo, "path": repo}, "tester")
        bad = os.path.join(self.inbox, found.id, "bad")
        with mock.patch.object(setup, "run", side_effect=project.GitError("network down")), \
                mock.patch.object(sync_inbox, "_due", return_value=True):
            for _ in range(6):
                sync.sync_all()
                self.assertEqual(len(inbox.entries(found.id)), 1)
            self.assertFalse(os.path.isdir(bad), "setup failures are retried without limit")
        with mock.patch.object(setup, "run", side_effect=ValueError("not ours")), \
                mock.patch.object(sync_inbox, "_due", return_value=True):
            sync.sync_all()
        self.assertEqual(inbox.entries(found.id), [])
        self.assertEqual(len(os.listdir(bad)), 1)
        self.assertIn("not ours", project.read_json(os.path.join(bad, os.listdir(bad)[0]))["why"])
        other = self.repo("other")
        theirs = project.find(other)
        inbox.put(theirs.id, theirs.repo, "setup", {"repo": other, "path": other}, "tester")
        with mock.patch.object(setup, "run", side_effect=ValueError("not ours")):
            sync.sync_all()
        self.assertEqual(inbox.entries(theirs.id), [])
        bad = os.path.join(self.inbox, theirs.id, "bad")
        self.assertEqual(len(os.listdir(bad)), 1)

    def test_setup_releases_lock_before_first_refresh_and_finishes_registered_requests(self):
        repo = self.repo()
        seen = []
        def check_lock(found, by=None, force=False):
            fd = os.open(os.path.join(self.home, "setup.lock"), os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(fd, fcntl.LOCK_UN)
                seen.append(True)
            finally:
                os.close(fd)
            return {"ok": True}
        with mock.patch.object(sync, "sync", side_effect=check_lock):
            lines = setup.run(repo)
        self.assertEqual(seen, [True])
        self.assertIn("made the first refresh", lines)
        found = self.board_for(repo)
        inbox.put(found.id, found.repo, "setup", {"repo": repo, "path": repo}, "tester")
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[]), \
                mock.patch.object(setup, "run", side_effect=AssertionError("setup ran for registered project")):
            sync.sync(found, "tester")
        self.assertEqual(inbox.entries(found.id), [])

    def test_replaced_repository_is_not_found_since_and_inbox_untouched(self):
        repo = self.repo()
        found = self.board_for(repo)
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[]):
            self.assertTrue(sync.sync(found, "tester")["ok"])
        inbox.put(found.id, found.repo, "note", {"text": "After move"}, "tester")
        shutil.rmtree(repo)
        os.makedirs(repo)
        self._git(repo, "init", "-q")
        self._git(repo, "config", "user.name", "T")
        self._git(repo, "config", "user.email", "t@localhost")
        with open(os.path.join(repo, "x.txt"), "w", encoding="utf-8") as handle:
            handle.write("new\n")
        self._git(repo, "add", "x.txt")
        self._git(repo, "commit", "-q", "-m", "new root")
        result = sync.sync(found, "tester")
        self.assertFalse(result["ok"])
        self.assertIn("not found since", result["note"])
        self.assertIn("notFoundSince", project.read_json(os.path.join(found.state_dir, "sync.json")))
        self.assertEqual(len(inbox.entries(found.id)), 1)

    def test_visibility_written_and_reset_on_address_change(self):
        repo = self.repo()
        found = self.board_for(repo)
        first_url = "https://github.com/owner/first.git"
        second_url = "https://github.com/owner/second.git"
        self._git(repo, "remote", "set-url", "origin", first_url)
        private = types.SimpleNamespace(NAME="github", EVERY=1, detect=lambda p, s: True,
                                        collect=lambda p, s, b: {"private": True})
        record_path = os.path.join(self.home, "projects", found.id + ".json")
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[private]):
            sync.sync(found, "tester", force=True)
        record = project.read_json(record_path)
        self.assertIs(record["public"], False)
        self.assertEqual(record["publicFor"], hashlib.sha256(first_url.encode()).hexdigest())
        self.assertEqual(project.may_push(found), (True, ""))
        self._git(repo, "remote", "set-url", "origin", second_url)
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[]):
            sync.sync(found, "tester")
        record = project.read_json(record_path)
        self.assertIsNone(record["public"])
        self.assertEqual(record["publicFor"], hashlib.sha256(second_url.encode()).hexdigest())
        self.assertEqual(project.may_push(found), (False, "it is unknown whether this project is public"))
        public = types.SimpleNamespace(NAME="github", EVERY=1, detect=lambda p, s: True,
                                       collect=lambda p, s, b: {"private": False})
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[public]):
            sync.sync(found, "tester", force=True)
        record = project.read_json(record_path)
        self.assertIs(record["public"], True)
        self.assertFalse(project.may_push(found)[0])

    def test_cached_github_facts_from_old_address_are_ignored_and_dropped(self):
        repo = self.repo()
        found = self.board_for(repo)
        first_url = "https://github.com/owner/first.git"
        second_url = "https://github.com/owner/second.git"
        self._git(repo, "remote", "set-url", "origin", first_url)
        calls = []
        def collect(p, s, b):
            calls.append(first_url)
            return {"private": True}
        source = types.SimpleNamespace(NAME="github", EVERY=600, detect=lambda p, s: True, collect=collect)
        record_path = os.path.join(self.home, "projects", found.id + ".json")
        saved = os.path.join(found.state_dir, "sources", "github.json")
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[source]):
            sync.sync(found, "tester", force=True)
            self.assertEqual(len(calls), 1)
            self.assertIs(project.read_json(record_path)["public"], False)
            self._git(repo, "remote", "set-url", "origin", second_url)
            sync.sync(found, "tester")
            record = project.read_json(record_path)
            self.assertIsNone(record["public"])
            self.assertEqual(record["publicFor"], hashlib.sha256(second_url.encode()).hexdigest())
            self.assertEqual(project.may_push(found), (False, "it is unknown whether this project is public"))
            self.assertFalse(os.path.exists(saved))
            self.assertEqual(len(calls), 1)
            sync.sync(found, "tester")
            record = project.read_json(record_path)
            self.assertIs(record["public"], False)
            self.assertEqual(record["publicFor"], hashlib.sha256(second_url.encode()).hexdigest())
            self.assertEqual(len(calls), 2)

    def test_cleaning_runs_before_changes_snapshot_page_and_ring_with_one_risk(self):
        repo = self.repo()
        found = self.board_for(repo)
        token = self.fake("ghp_", "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5")
        store = store_mod.Store(found)
        now = project.now()
        def write(read):
            return {"notes/leak.json": {"id": "leak", "kind": "note", "text": "see " + token, "at": now, "by": "t", "done": None},
                    "decisions/ask.json": {"id": "ask", "kind": "decision", "ask": "Use " + token,
                                           "explain": "The explanation is long enough for the owner to read.",
                                           "options": [{"id": "a", "do": "x", "gain": "g", "cost": "c"},
                                                       {"id": "b", "do": "y", "gain": "g", "cost": "c"}],
                                           "pick": "a", "because": "b", "undo": "easy", "state": "waiting",
                                           "asked": now, "by": "t", "terms": {}, "steps": []}}, None
        store.change(write, "leaky")
        leak = types.SimpleNamespace(NAME="leak", EVERY=1, detect=lambda p, s: True,
                                     collect=lambda p, s, b: {"title": "fact " + token})
        seen = {}
        def build(record, facts, sources, before, now_text):
            waiting = [{"id": path[10:-5], "ask": item.get("ask"), "asked": item.get("asked")}
                       for path, item in sorted(record.items()) if path.startswith("decisions/") and isinstance(item, dict)]
            notes = [{"kind": "note", "text": item.get("text"), "at": item.get("at"), "done": None}
                     for path, item in sorted(record.items()) if path.startswith("notes/") and isinstance(item, dict)]
            page = {"meta": {"project": "demo", "generated": now_text, "sources": []}, "waiting": waiting,
                    "parts": [], "risks": [], "notes": notes, "docs": [], "changes": [], "smaller": {}}
            changes = [{"id": "c1", "at": now_text, "kind": "started", "part": "p", "text": "see " + token,
                        "label": None, "url": None}]
            return page, changes, {"title": facts.get("leak", {}).get("title")}
        def fake_ring(found_arg, waiting, stopped, timeout=None):
            seen["waiting"] = waiting
        with mock.patch.object(sync_sources, "adapters", return_value=[leak]), \
                mock.patch.object(combine, "build", build), mock.patch.object(ring, "ring", side_effect=fake_ring):
            result = sync.sync(found, "tester", force=True)
        self.assertTrue(result["ok"], result)
        outputs = []
        for rel in ("previous.json", "changes.jsonl"):
            path = os.path.join(found.state_dir, rel)
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as handle:
                    outputs.append(handle.read())
        for root, _dirs, names in os.walk(os.path.join(found.site_dir, "data")):
            for name in names:
                with open(os.path.join(root, name), "r", encoding="utf-8") as handle:
                    outputs.append(handle.read())
        outputs.append(json.dumps(seen))
        for text in outputs:
            self.assertNotIn(token, text)
        risks = project.read_json(os.path.join(found.state_dir, "previous.json"), {})
        self.assertNotIn(token, json.dumps(risks))
        self.assertTrue(any(row.get("what") == "A text was hidden" and "secret" in row.get("why", "")
                            for row in self._risks(found)))

    def _risks(self, found):
        import re
        path = os.path.join(found.site_dir, "data", "risks.js")
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        for line in text.splitlines():
            if line.startswith("window.BOARD.risks = "):
                return json.loads(line[len("window.BOARD.risks = "):].rstrip(";"))
        return []

    def test_adapter_runs_in_own_process_and_timeout_kills_it_with_children(self):
        repo = self.repo()
        found = self.board_for(repo)
        pid_file = os.path.join(self.root, "child.pid")
        path = os.path.join(self.root, "slow_adapter.py")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("import subprocess, sys, time\n"
                         "NAME, EVERY = 'slow', 1\n"
                         "def detect(p, s): return True\n"
                         "def collect(p, s, before):\n"
                         "    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
                         "    open(%r, 'w').write(str(child.pid))\n"
                         "    time.sleep(30)\n"
                         "    return {'late': True}\n" % pid_file)
        mod = types.SimpleNamespace(NAME="slow", EVERY=1, __file__=path, detect=lambda p, s: True,
                                    collect=lambda p, s, b: {"late": True})
        start = time.monotonic()
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[mod]), \
                mock.patch.object(sync_sources, "ADAPTER_TIMEOUT", 0.5):
            result = sync.sync(found, "tester", force=True)
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 5.0)
        self.assertTrue(result["ok"], result)
        source = project.read_json(os.path.join(found.state_dir, "sources", "slow.json"))
        self.assertFalse(source["ok"])
        self.assertIn("timed out", source["note"])
        for _ in range(20):
            if os.path.exists(pid_file):
                break
            time.sleep(0.05)
        with open(pid_file, "r", encoding="utf-8") as handle:
            pid = int(handle.read().strip())
        time.sleep(0.2)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_board_adapter_command_prints_facts_json(self):
        repo = self.repo()
        project.find(repo)
        result = subprocess.run([BOARD, "_adapter", "git"], cwd=repo, input=json.dumps({"mainRef": "main"}),
                                capture_output=True, text=True, timeout=20, env=os.environ.copy())
        self.assertEqual(result.returncode, 0, result.stderr)
        facts = json.loads(result.stdout)
        self.assertEqual(facts["mainRef"], "main")
        self.assertTrue(facts["branches"])

    def test_successor_wake_when_again_survives_deadline_and_stale_refresh(self):
        found = self.board_for(self.repo())
        calls = []
        def once(found_arg, by, force, deadline, from_timer):
            with open(sync._again(found_arg), "w", encoding="utf-8") as handle:
                handle.write("x\n")
            time.sleep(0.03)
            return {"ok": True, "at": project.now()}
        with mock.patch.object(sync, "PROJECT_TIME", 0.01), mock.patch.object(sync, "_round", side_effect=once), \
                mock.patch.object(sync, "wake", side_effect=lambda item: calls.append(item.id)):
            sync.sync(found, "tester")
        self.assertEqual(calls, [found.id])
        woke = []
        with mock.patch.object(sync, "wake", side_effect=lambda item: woke.append(item.id)):
            project.write_json(os.path.join(found.state_dir, "sync.json"),
                               {"at": "2020-01-01T00:00:00+00:00", "ok": True})
            self.assertTrue(sync.stale_refresh(found))
            project.write_json(os.path.join(found.state_dir, "sync.json"), {"at": project.now(), "ok": True})
            self.assertFalse(sync.stale_refresh(found))
        self.assertEqual(woke, [found.id])
