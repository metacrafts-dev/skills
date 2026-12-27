"""Tests for the second review, refresh/setup/git fixes: findings 1, 2, 7, 10, 11, 12, 13, 14."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import types
from datetime import datetime, timedelta
from unittest import mock

from tests.base import BOARD, BoardTest, SKILL_ROOT
from tests.test_sync import CombineStub, settings
from engine import (VERSION, fetching, access, combine, inbox, project, ring, setup, setup_extra,
                    store as store_mod, sync, sync_inbox, sync_sources, timer)
from engine.adapters import git as git_adapter, git_trees


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class RefreshReviewTest(BoardTest):
    def board_for(self, repo, adapters=None):
        found = project.find(repo)
        project.register(found, "tester")
        cfg = settings()
        if adapters is not None:
            cfg["adapters"] = adapters
        store_mod.Store(found).create(cfg)
        return found

    def risks(self, found):
        path = os.path.join(found.site_dir, "data", "risks.js")
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        for line in text.splitlines():
            if line.startswith("window.BOARD.risks = "):
                return json.loads(line[len("window.BOARD.risks = "):].rstrip(";"))
        return []

    # Finding 1: repository filters and bad filter names.
    def test_filters_do_not_run_during_status_and_odd_names_hide_dirty(self):
        repo = self.repo()
        marker = os.path.join(self.root, "filter-ran")
        self._git(repo, "config", "filter.evil.clean", "touch %s" % marker)
        write(os.path.join(repo, ".gitattributes"), "README.md filter=evil\n")
        write(os.path.join(repo, "README.md"), "# demo\n")  # same size edit, status asks the filter
        found = project.find(repo)
        rows = git_trees.worktrees(found)
        self.assertEqual(len(rows), 1)
        self.assertFalse(os.path.exists(marker))
        self.assertTrue(rows[0]["dirty"])
        self._git(repo, "config", "filter.bad@name.clean", "touch %s" % marker)
        write(os.path.join(repo, ".gitattributes"), "README.md filter=bad@name\n")
        rows = git_trees.worktrees(found)
        self.assertIsNone(rows[0]["dirty"])
        self.assertFalse(os.path.exists(marker))

    # Finding 2: visibility is bound to the real push address and checked fresh before a push.
    def test_push_address_change_blocks_until_allowed_and_visibility_is_rechecked(self):
        repo = self.repo()
        found = self.board_for(repo)
        first = os.path.join(self.root, "remotes", "first.git")
        second = os.path.join(self.root, "remotes", "second.git")
        self._git(self.root, "init", "-q", "--bare", first)
        self._git(self.root, "init", "-q", "--bare", second)
        self._git(repo, "remote", "set-url", "origin", first)
        calls = []

        def collect(p, s, b):
            calls.append(project.push_url(found))
            return {"private": True}

        private = types.SimpleNamespace(NAME="github", EVERY=100000, detect=lambda p, s: True, collect=collect)
        record_path = os.path.join(self.home, "projects", found.id + ".json")
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[private]):
            sync.sync(found, "tester", force=True)
        record = project.read_json(record_path)
        self.assertIs(record["public"], False)
        self.assertEqual(record["publicFor"], hashlib.sha256(first.encode()).hexdigest())
        store_mod.Store(found).change(
            lambda read: ({"notes/n1.json": {"id": "n1", "kind": "note", "text": "one", "at": project.now(), "by": "tester", "done": None}}, None),
            "note one")
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[private]):
            result = sync.sync(found, "tester", force=False)
        self.assertEqual(result.get("exchange"), "pushed", result)
        # A different pushurl is a different destination: unknown until allowed or asked again.
        self._git(repo, "remote", "set-url", "--push", "origin", second)
        store_mod.Store(found).change(
            lambda read: ({"notes/n2.json": {"id": "n2", "kind": "note", "text": "two", "at": project.now(), "by": "tester", "done": None}}, None),
            "note two")
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[private]):
            result = sync.sync(found, "tester", force=False)
        self.assertFalse(result.get("exchange") == "pushed", result)
        self.assertEqual(self._git(second, "for-each-ref", "--format=%(refname)", "refs/heads/board").strip(), "")
        project.allow(found, None)
        allowed = project.read_json(os.path.join(self.config, "allow.json"))
        self.assertEqual(allowed[found.id]["push"], hashlib.sha256(second.encode()).hexdigest())
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[private]):
            result = sync.sync(found, "tester", force=False)
        self.assertEqual(result.get("exchange"), "pushed", result)
        self.assertTrue(self._git(second, "rev-parse", "--verify", "--quiet", "refs/heads/board"))
        # Visibility older than 30 minutes is asked again; if the answer is public, no push.
        record = project.read_json(record_path)
        record["visibilityAt"] = (datetime.now().astimezone() - timedelta(minutes=45)).isoformat(timespec="seconds")
        project.write_json(record_path, record)
        calls.clear()
        def public(p, s, b):
            calls.append(project.push_url(found))
            return {"private": False}
        public_adapter = types.SimpleNamespace(NAME="github", EVERY=100000, detect=lambda p, s: True, collect=public)
        store_mod.Store(found).change(
            lambda read: ({"notes/n3.json": {"id": "n3", "kind": "note", "text": "three", "at": project.now(), "by": "tester", "done": None}}, None),
            "note three")
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[public_adapter]):
            result = sync.sync(found, "tester", force=False)
        self.assertTrue(calls, result)
        self.assertEqual(result.get("exchange"), "local only: the project is public", result)

    # Finding 7: content-addressed install with files.json and verification.
    def test_engine_install_is_staged_hashed_named_and_verified(self):
        source = os.path.join(self.root, "skill-src")
        write(os.path.join(source, "engine", "__init__.py"), 'VERSION = "%s"\n' % VERSION)
        write(os.path.join(source, "engine", "cli.py"), "def main(): return 0\n")
        write(os.path.join(source, "engine", "adapters", "extra.py"), "NAME='extra'\n")
        write(os.path.join(source, "forms", "note.md"), "note\n")
        write(os.path.join(source, "page", "index.html"), "page\n")
        write(os.path.join(source, "board"), "#!/usr/bin/env python3\n")
        os.chmod(os.path.join(source, "board"), 0o755)
        dest = setup_extra.engine_copy(source)
        name = os.path.basename(dest)
        manifest_path = os.path.join(dest, "files.json")
        self.assertTrue(name.startswith(VERSION + "-"), name)
        self.assertTrue(os.path.isfile(manifest_path))
        manifest = project.read_json(manifest_path, {})
        with open(manifest_path, "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()[:8]
        self.assertEqual(name, VERSION + "-" + digest)
        files = manifest.get("files") if isinstance(manifest.get("files"), dict) else manifest
        self.assertEqual(files["engine/cli.py"], hashlib.sha256(b"def main(): return 0\n").hexdigest())
        self.assertNotIn("files.json", files)
        self.assertTrue(setup_extra.verify(dest)[0])
        os.unlink(os.path.join(dest, "engine", "cli.py"))
        self.assertFalse(setup_extra.verify(dest)[0])
        repaired = setup_extra.engine_copy(source)
        self.assertTrue(setup_extra.verify(repaired)[0])
        write(os.path.join(repaired, "engine", "extra.py"), "x=1\n")
        self.assertFalse(setup_extra.verify(repaired)[0])
        rebuilt = setup_extra.engine_copy(source)
        self.assertTrue(setup_extra.verify(rebuilt)[0])
        self.assertFalse(os.path.exists(os.path.join(rebuilt, "engine", "extra.py")))
        self.assertEqual([n for n in os.listdir(os.path.join(self.home, "engine")) if n.startswith(".new-")], [])

    # Finding 10: roots only from mainRef/remote default/HEAD, never the board branch.
    def test_roots_exclude_board_history_and_missing_roots_give_a_reason(self):
        repo = self.repo()
        main_root = self._git(repo, "rev-list", "--max-parents=0", "HEAD").strip()
        found = self.board_for(repo)
        saved = project.read_json(os.path.join(self.home, "projects", found.id + ".json"))["roots"]
        self.assertEqual(saved, [main_root])
        board_root = self._git(repo, "rev-list", "--max-parents=0", "refs/heads/board").strip()
        self.assertNotEqual(board_root, main_root)
        # A replacement that merely carries the old board branch must be refused.
        moved = os.path.join(self.root, "moved-original")
        os.rename(repo, moved)
        os.makedirs(repo)
        self._git(repo, "init", "-q")
        self._git(repo, "config", "user.name", "T")
        self._git(repo, "config", "user.email", "t@localhost")
        write(os.path.join(repo, "other.txt"), "unrelated\n")
        self._git(repo, "add", "other.txt")
        self._git(repo, "commit", "-q", "-m", "other root")
        self._git(repo, "fetch", "-q", moved, "refs/heads/board:refs/heads/board")
        result = sync.sync(found, "tester")
        self.assertFalse(result["ok"], result)
        self.assertIn("not found since", result["note"])
        # No roots to compare is not a silent pass, and says why.
        shutil.rmtree(repo)
        os.makedirs(repo)
        self._git(repo, "init", "-q")
        result = sync.sync(found, "tester")
        self.assertFalse(result["ok"], result)
        self.assertIn("not found since", result["note"])
        self.assertIn("root", result["note"].lower())

    # Finding 11: setup requests verify registration and marker; retries have no limit; pending/quarantined visible.
    def test_failed_saves_retry_without_quarantine_and_show_pending_and_refusals(self):
        found = self.board_for(self.repo())
        inbox.put(found.id, found.repo, "note", {"text": "Keep me"}, "tester")
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[]), \
                mock.patch.object(sync_inbox, "_now_text", return_value="2026-01-01T00:00:00+00:00", create=True), \
                mock.patch.object(cli_apply(), "apply", side_effect=project.GitError("git is locked")):
            for _ in range(12):
                sync.sync(found, "tester")
            pending = inbox.take(found.id)
            self.assertEqual(len(pending), 1)
            self.assertFalse(os.path.isdir(os.path.join(self.inbox, found.id, "bad")))
            state = project.read_json(os.path.join(found.state_dir, "sync.json"))
            self.assertEqual(state["pending"], 1)
            self.assertEqual(state["quarantined"], [])
            self.assertTrue(any("wait to be filed" in str(row.get("what")) for row in self.risks(found)))
        inbox.put(found.id, found.repo, "note", {"text": ""}, "tester")
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[]), \
                mock.patch.object(sync_inbox, "_now_text", return_value="2026-01-01T00:00:00+00:00", create=True):
            sync.sync(found, "tester")
        state = project.read_json(os.path.join(found.state_dir, "sync.json"))
        self.assertEqual(state["pending"], 1)  # the failing save still waits
        self.assertEqual(len(state["quarantined"]), 1)
        row = state["quarantined"][0]
        self.assertEqual((row["op"], "why" in row, "at" in row, "id" in row), ("note", True, True, True))
        self.assertIn("could not be filed", json.dumps(self.risks(found)))

    def test_setup_request_finishes_only_after_registration_and_record_marker(self):
        repo = self.repo()
        found = project.find(repo)
        inbox.put(found.id, found.repo, "setup", {"repo": repo, "path": repo}, "tester")
        # setup.run that only reports a sandbox warning must not acknowledge the request.
        with mock.patch.object(setup, "run", return_value=["made: left a setup request for the next refresh"]), \
                mock.patch.object(sync_inbox, "_now_text", return_value="2026-01-01T00:00:00+00:00", create=True):
            sync.sync_all()
            self.assertEqual(len(inbox.entries(found.id)), 1)
            sync.sync_all()
            self.assertEqual(len(inbox.entries(found.id)), 1)
        # A network failure is retried forever, not quarantined after five tries.
        with mock.patch.object(setup, "run", side_effect=project.GitError("network down")), \
                mock.patch.object(sync_inbox, "_now_text", return_value="2026-01-01T00:00:00+00:00", create=True):
            for _ in range(7):
                # move the retry clock forward far enough that every attempt runs
                state = os.path.join(self.home, "state", found.id, "inbox-tries.json")
                project.write_json(state, {})
                sync.sync_all()
        self.assertEqual(len(inbox.entries(found.id)), 1)
        self.assertFalse(os.path.isdir(os.path.join(self.inbox, found.id, "bad")))

    # Finding 12: exchange result persisted and shown; timer monitored; quotes cleaned.
    def test_exchange_result_timer_risk_and_diagnostics_are_sanitized(self):
        repo = self.repo()
        found = self.board_for(repo)
        broken = os.path.join(self.root, "no-such-remote.git")
        self._git(repo, "remote", "set-url", "origin", broken)
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[]), \
                mock.patch.object(ring, "ring", return_value="nothing new"), \
                mock.patch.object(fetching, "run", return_value={"ok": True, "note": "", "at": project.now()}):
            result = sync.sync(found, "tester")  # the branches were read, the board still cannot be sent
        state = project.read_json(os.path.join(found.state_dir, "sync.json"))
        self.assertIsInstance(state.get("exchange"), dict)
        self.assertEqual(sorted(state["exchange"]), ["at", "okAt", "result"])
        self.assertTrue(str(state["exchange"]["result"]).startswith(("failed:", "local only:")), state)
        risks = self.risks(found)
        self.assertTrue(any(str(row.get("what", "")).startswith("The board could not be sent to the remote since ")
                            for row in risks), risks)
        # Timer not run: risk sentence with the clock time.
        moment = datetime.now().astimezone() - timedelta(minutes=25)
        stamp = moment.isoformat(timespec="seconds")
        state["lastTimer"] = stamp
        project.write_json(os.path.join(found.state_dir, "sync.json"), state)
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[]), \
                mock.patch.object(ring, "ring", return_value="nothing new"):
            sync.sync(found, "tester")
        expected = "The timer has not run since %s." % moment.strftime("%H:%M")
        self.assertIn(expected, [row.get("what") for row in self.risks(found)])
        # Two hours of failed exchange rings once with the stopped reason.
        old = (datetime.now().astimezone() - timedelta(hours=3)).isoformat(timespec="seconds")
        state = project.read_json(os.path.join(found.state_dir, "sync.json"))
        state["exchange"]["okAt"] = old
        project.write_json(os.path.join(found.state_dir, "sync.json"), state)
        seen = []
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[]), \
                mock.patch.object(ring, "ring", side_effect=lambda f, w, s, timeout=None: seen.append(s)):
            sync.sync(found, "tester")
        self.assertTrue(seen and seen[0], seen)
        self.assertIn("could not be sent", str(seen[0]))
        # Git/GH diagnostics with credentials are cleaned before they are stored.
        credential = "https://user:" + "s3cr3tPass" + "@example.invalid/repo.git"
        failing = types.SimpleNamespace(NAME="github", EVERY=1, detect=lambda p, s: True,
                                        collect=lambda p, s, b: (_ for _ in ()).throw(project.GitError("fatal: " + credential)))
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[failing]):
            sync.sync(found, "tester", force=True)
        with open(os.path.join(found.state_dir, "sources", "github.json"), encoding="utf-8") as handle:
            raw = handle.read()
        self.assertNotIn("s3cr3tPass", raw)
        with open(os.path.join(found.state_dir, "sync.json"), encoding="utf-8") as handle:
            self.assertNotIn("s3cr3tPass", handle.read())
        # board sync exits 1 with one line when sending failed.
        cli_run = subprocess.run([BOARD, "sync"], cwd=repo, capture_output=True, text=True,
                                 timeout=30, env=os.environ.copy())
        self.assertEqual(cli_run.returncode, 1, cli_run.stderr)
        lines = cli_run.stdout.strip().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith("The board could not be sent to the remote since "), lines)

    def test_timer_install_checks_active_and_enabled_and_repairs(self):
        calls = []
        repaired = {"done": False}
        def systemctl(kind, args, timeout=20, check=True):
            calls.append(list(args))
            if args[0] == "is-active":
                return "active\n" if repaired["done"] else "inactive\n"
            if args[0] == "is-enabled":
                return "enabled\n" if repaired["done"] else "disabled\n"
            if args[0] == "enable":
                repaired["done"] = True
            return ""
        with mock.patch.object(timer, "_systemctl", side_effect=systemctl):
            first = timer.install()
            self.assertIn("made the timer", first)
            calls.clear()
            repaired["done"] = False
            second = timer.install()
        self.assertIn("is-active", [call[0] for call in calls])
        self.assertIn("is-enabled", [call[0] for call in calls])
        self.assertIn("enable", [call[0] for call in calls])
        self.assertIn("repaired", second.lower())
        self.assertIn("KillMode=control-group", timer._service(self.bin))

    # Finding 13: failed counts are null/uncached and empty configured sources give a note and risk.
    def test_failed_git_count_is_null_not_cached_and_empty_source_has_note_and_risk(self):
        repo = self.repo(remote=False)
        self._git(repo, "checkout", "-q", "-b", "feature")
        for number in range(2):
            write(os.path.join(repo, "f%d.txt" % number), "x\n")
            self._git(repo, "add", "f%d.txt" % number)
            self._git(repo, "commit", "-q", "-m", "feature %d" % number)
        self._git(repo, "checkout", "-q", "main")
        found = self.board_for(repo)
        real = git_adapter.pj.git
        def failing_git(project_arg, *args, **kwargs):
            if "rev-list" in args and "--count" in args:
                return ""
            return real(project_arg, *args, **kwargs)
        with mock.patch.object(git_adapter.pj, "git", side_effect=failing_git):
            facts = git_adapter.collect(found, {"mainRef": "main"}, None)
        feature = next(row for row in facts["branches"] if row["name"] == "feature")
        self.assertIsNone(feature["unpushed"])
        self.assertIn("not known", facts.get("note", ""))
        cache_path = os.path.join(found.state_dir, ".git-unpushed.json")
        cache = project.read_json(cache_path, {"counts": {}}) if os.path.exists(cache_path) else {"counts": {}}
        self.assertNotEqual(cache.get("counts", {}).get(feature["sha"]), 0)
        with mock.patch.object(git_adapter.pj, "git", side_effect=failing_git):
            again = git_adapter.collect(found, {"mainRef": "main"}, None)
        again_feature = next(row for row in again["branches"] if row["name"] == "feature")
        self.assertIsNone(again_feature["unpushed"])
        facts = git_adapter.collect(found, {"mainRef": "main"}, None)
        feature = next(row for row in facts["branches"] if row["name"] == "feature")
        self.assertEqual(feature["unpushed"], 3)
        empty = types.SimpleNamespace(NAME="lists", EVERY=1, detect=lambda p, s: True, collect=lambda p, s, b: {"lists": []})
        cfg = settings()
        cfg["adapters"] = {"lists": {"on": True, "lists": [{"path": "README.md"}]}}
        found2 = project.find(self.repo("lists-demo"))
        project.register(found2, "tester")
        store_mod.Store(found2).create(cfg)
        with mock.patch.object(sync_sources, "adapters", return_value=[empty]):
            sync.sync(found2, "tester", force=True)
        source = project.read_json(os.path.join(found2.state_dir, "sources", "lists.json"))
        self.assertEqual(source["note"], "nothing found with these settings")
        self.assertIn("nothing found with these settings", json.dumps(self.risks(found2)))

    # Finding 14: adapter process groups are killed on every exit, timer has control-group, pdeathsig.
    def test_adapter_children_are_killed_after_normal_return_and_timer_kills_group(self):
        repo = self.repo()
        found = self.board_for(repo)
        pid_file = os.path.join(self.root, "late-child.pid")
        path = os.path.join(self.root, "returning_adapter.py")
        write(path, "import subprocess, sys\n"
                    "NAME, EVERY = 'returning', 1\n"
                    "def detect(p, s): return True\n"
                    "def collect(p, s, before):\n"
                    "    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],\n"
                    "                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
                    "    open(%r, 'w').write(str(child.pid))\n"
                    "    return {'ok': True}\n" % pid_file)
        mod = types.SimpleNamespace(NAME="returning", EVERY=1, __file__=path, detect=lambda p, s: True,
                                    collect=lambda p, s, b: {"ok": True})
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[mod]):
            result = sync.sync(found, "tester", force=True)
        self.assertTrue(result["ok"], result)
        for _ in range(20):
            if os.path.exists(pid_file):
                break
            time.sleep(0.05)
        with open(pid_file, "r", encoding="utf-8") as handle:
            pid = int(handle.read().strip())
        time.sleep(0.2)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.assertIn("KillMode=control-group", timer._service(self.bin))
        with open(BOARD, encoding="utf-8") as handle:
            board_text = handle.read()
        self.assertIn("prctl", board_text)


def cli_apply():
    from engine import cli
    return cli


if __name__ == "__main__":
    import unittest
    unittest.main()
