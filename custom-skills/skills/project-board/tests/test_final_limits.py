"""Final limits: the hard per-project refresh limit, the one clock, the lock, the timer unit, the keep limits."""
import importlib.machinery, importlib.util, json, os, shutil, subprocess, sys, threading, time, types, unittest
from datetime import datetime, timedelta, timezone
from unittest import mock
from tests.base import BOARD, BoardTest, SKILL_ROOT
import engine
from engine import cli_check, inbox, project, store as store_mod, sync, sync_inbox, sync_report, sync_sources, timer

WORKER = """
import importlib.machinery, importlib.util, sys, time
loader = importlib.machinery.SourceFileLoader("board-armed", sys.argv[1])
spec = importlib.util.spec_from_file_location("board-armed", sys.argv[1], loader=loader)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
def stop():
    with open(sys.argv[2], "w", encoding="utf-8") as handle: handle.write("stopped")
mod._limit_stop = stop
mod._sync_watchdog(float(sys.argv[3]))
time.sleep(1.0)
"""


def settings():
    return {"projectBoard": 1, "name": "demo", "mainRef": "main", "readRefs": [], "denyPaths": [],
            "adapters": {}, "lanes": [{"id": "core", "name": "Core", "serial": True}],
            "limits": {"recordBehindMinutes": 60, "questionHours": 24, "silentMinutes": 20}, "push": True}


def stub_build(record, facts, sources, before, now):
    return ({"meta": {"project": "demo", "generated": now, "sources": []}, "waiting": [], "parts": [], "risks": []},
            [], {"now": now})


class CombineStub:
    def __enter__(self):
        self.mod = types.ModuleType("engine.combine")
        self.mod.build = stub_build
        self.mods = mock.patch.dict(sys.modules, {"engine.combine": self.mod})
        self.attr = mock.patch.object(engine, "combine", self.mod, create=True)
        self.mods.__enter__(); self.attr.__enter__()
        return self

    def __exit__(self, *exc):
        self.attr.__exit__(*exc); self.mods.__exit__(*exc)


class Adapter:
    def __init__(self, name, collect, every=600):
        self.NAME, self.EVERY = name, every
        self.collect = collect
        self.detect = lambda p, s: True


def read_json(path):
    return project.read_json(path, None)


def future(minutes=60):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(timespec="seconds")


class FinalLimits(BoardTest):
    def board_for(self, repo):
        found = project.find(repo)
        project.register(found, "tester")
        store_mod.Store(found).create(settings())
        return found

    def env(self):
        env = os.environ.copy()
        old = env.get("PYTHONPATH")
        env["PYTHONPATH"] = SKILL_ROOT + (os.pathsep + old if old else "")
        return env

    def risks(self, found):
        path = os.path.join(found.site_dir, "data", "risks.js")
        try:
            with open(path, "r", encoding="utf-8") as handle:
                text = handle.read()
        except OSError:
            return []
        for line in text.splitlines():
            if line.startswith("window.BOARD.risks = "):
                return json.loads(line[len("window.BOARD.risks = "):].rstrip(";"))
        return []

    def board_module(self):
        loader = importlib.machinery.SourceFileLoader("board-final", BOARD)
        spec = importlib.util.spec_from_file_location("board-final", BOARD, loader=loader)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def without_fetching(self):
        """Hide the fetching module for a while, whoever put it there."""
        had = hasattr(engine, "fetching")
        attr = getattr(engine, "fetching", None)
        module = sys.modules.pop("engine.fetching", None)
        if had:
            delattr(engine, "fetching")
        path_patch = mock.patch.object(engine, "__path__", [])
        path_patch.__enter__()
        def restore():
            path_patch.__exit__(None, None, None)
            if module is not None:
                sys.modules["engine.fetching"] = module
            if had:
                setattr(engine, "fetching", attr)
        return restore

    def lock_of(self, repo, name):
        common = self._git(repo, "rev-parse", "--git-common-dir").strip()
        if not os.path.isabs(common):
            common = os.path.join(repo, common)
        return os.path.join(common, "refs", "heads", name + ".lock")

    # Points 6 and 8: the timer unit carries the resource limits and names its service.

    def test_timer_unit_names_the_service_and_carries_the_limits(self):
        service = timer._service(self.bin)
        self.assertIn("MemoryMax=1G", service)
        self.assertIn("TasksMax=64", service)
        self.assertIn("Unit=project-board.service", timer._timer())

    # Point 1b: every project refresh runs in its own process group and is killed after 120 s.

    def test_sync_all_runs_projects_in_own_groups_and_kills_the_stuck_one(self):
        good = self.board_for(self.repo("good"))
        gone = project.find(self.repo("gone"))
        project.register(gone, "tester")
        shutil.rmtree(gone.repo)
        real_popen = subprocess.Popen
        hanging = {}

        class FakeProc:
            def __init__(self, pid):
                self.pid, self.returncode = pid, None

            def wait(self, timeout=None):
                raise subprocess.TimeoutExpired(cmd="board sync", timeout=timeout)

        def fake_popen(cmd, **kwargs):
            if str(kwargs.get("cwd") or "").endswith("good"):
                sleeper = real_popen(["sleep", "30"], start_new_session=True, cwd=kwargs.get("cwd"))
                hanging["proc"] = sleeper
                return FakeProc(sleeper.pid)
            return real_popen(cmd, **kwargs)

        with mock.patch.object(sync, "LIMIT_SECONDS", 1.0, create=True), \
                mock.patch.object(sync.subprocess, "Popen", side_effect=fake_popen), \
                mock.patch.object(sync_sources, "adapters", return_value=[]):
            results = sync.sync_all()
        self.assertTrue(any(row.get("id") == good.id and row.get("stopped") for row in results), results)
        self.assertTrue(any(row.get("id") == gone.id and not row.get("ok") for row in results), results)
        for _ in range(100):
            if hanging["proc"].poll() is not None:
                break
            time.sleep(0.05)
        self.assertIsNotNone(hanging["proc"].poll(), "the killed group must be gone")
        marked = read_json(os.path.join(good.state_dir, "sync.json"))
        self.assertEqual(marked["stopped"]["why"], sync_report.STOP_TEXT)
        # The killed project shows the risk on its next refresh, and sync.json keeps saying so until then.
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[]):
            sync.sync(good, "tester")
        self.assertTrue(any(row.get("what") == sync_report.STOP_TEXT for row in self.risks(good)), self.risks(good))
        marked = read_json(os.path.join(good.state_dir, "sync.json"))
        self.assertNotIn("stopped", marked)

    def test_board_watchdog_marks_stopped_and_ends_the_group(self):
        repo = self.repo()
        found = self.board_for(repo)
        mod = self.board_module()
        old = os.getcwd()
        os.chdir(repo)
        try:
            with mock.patch("os.killpg") as killpg, mock.patch("os.kill") as kill:
                mod._limit_stop()
        finally:
            os.chdir(old)
        self.assertTrue(killpg.called or kill.called)
        data = read_json(os.path.join(found.state_dir, "sync.json")) or {}
        self.assertEqual((data.get("stopped") or {}).get("why"), sync_report.STOP_TEXT)

    def test_a_refresh_started_by_a_save_arms_the_watchdog(self):
        self.repo()
        marker = os.path.join(self.root, "watchdog-marker")
        worker = os.path.join(self.root, "watchdog.py")
        with open(worker, "w", encoding="utf-8") as handle:
            handle.write(WORKER)
        proc = subprocess.Popen([sys.executable, worker, BOARD, marker, "0.3"], cwd=SKILL_ROOT,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.env())
        out, err = proc.communicate(timeout=15)
        self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(os.path.exists(marker), True, err)

    # Point 9: `sync --all` says every problem on one line and exits 1.

    def test_sync_all_prints_one_line_per_problem_and_exits_1(self):
        code, out = self.board("sync", "--all", cwd=self.root)
        self.assertEqual((code, out), (0, ""))
        gone = project.find(self.repo("gone"))
        project.register(gone, "tester")
        shutil.rmtree(gone.repo)
        code, out = self.board("sync", "--all", cwd=self.root)
        self.assertEqual(code, 1)
        lines = [line for line in out.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1, out)
        self.assertIn(gone.id, lines[0])
        self.assertIn("the refresh failed", lines[0])

    def test_all_lines_reports_failed_killed_push_and_full_disk(self):
        lines = sync_report.all_lines([
            {"id": "a", "ok": False, "stopped": True, "note": sync_report.STOP_TEXT},
            {"id": "b", "ok": False, "push": False, "note": "the board could not be sent to the remote"},
            {"id": "c", "ok": False, "note": "No space left on device"},
            {"id": "d", "ok": True},
        ])
        self.assertEqual(len(lines), 4, lines)
        self.assertIn("stopped after 2 minutes", lines[0])
        self.assertIn("could not be sent", lines[1])
        self.assertIn("the refresh failed", lines[2])
        self.assertEqual(lines[3], "the disk is full")

    # Point 4: every age goes through clock.age; a jumped clock means due and one risk.

    def test_a_future_source_time_is_due_and_gives_one_jumped_risk(self):
        found = self.board_for(self.repo())
        sources = os.path.join(found.state_dir, "sources")
        project.write_json(os.path.join(sources, "slow.json"), {"facts": {"n": 1}, "at": future(), "ok": True, "note": ""})
        adapter = Adapter("slow", lambda p, s, b: {"n": 2}, every=3600)
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[adapter]):
            sync.sync(found, "tester")  # not forced: the future time must look due on its own
        saved = read_json(os.path.join(sources, "slow.json"))
        self.assertEqual(saved["facts"], {"n": 2})
        self.assertEqual(len([row for row in self.risks(found) if row.get("what") == "The clock of this computer jumped"]), 1)

    def test_combine_flags_a_jumped_clock_once(self):
        from engine import combine
        moment = future()
        record = {"board.json": settings()}
        facts = {"git": {"branches": [{"name": "main", "sha": "a" * 40, "at": moment, "ahead": 3, "remote": False}]}}
        sources = {"git": {"at": moment, "ok": True, "note": ""}}
        page, _changes, _snapshot = combine.build(record, facts, sources, None, project.now())
        jumped = [row for row in page["risks"] if row.get("what") == "The clock of this computer jumped"]
        self.assertEqual(len(jumped), 1, page["risks"])

    def test_a_future_timer_tick_is_old_and_jumped(self):
        found = self.board_for(self.repo())
        path = os.path.join(found.state_dir, "sync.json")
        data = read_json(path) or {}
        data["lastTimer"] = future()
        project.write_json(path, data)
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[]):
            sync.sync(found, "tester")
        risks = self.risks(found)
        self.assertTrue(any("The timer has not run since" in str(row.get("what")) for row in risks), risks)
        self.assertTrue(any(row.get("what") == "The clock of this computer jumped" for row in risks), risks)

    def test_stale_refresh_treats_a_future_stamp_as_old(self):
        found = self.board_for(self.repo())
        path = os.path.join(found.state_dir, "sync.json")
        data = read_json(path) or {}
        data["at"] = future()
        project.write_json(path, data)
        woke = []
        with mock.patch.object(sync, "wake", side_effect=lambda item: woke.append(item.id)):
            self.assertTrue(sync.stale_refresh(found))
        self.assertEqual(woke, [found.id])

    def test_check_question_hours_treat_a_future_time_as_overdue(self):
        repo = self.repo()
        found = self.board_for(repo)
        store = store_mod.Store(found)
        moment = future(120)
        row = {"id": "fut-one", "kind": "decision", "ask": "Which one?", "state": "waiting", "asked": moment}
        store.change(lambda read: ({"decisions/fut-one.json": row}, "queued"), "test future")
        code, out = self.board("check", cwd=repo)
        self.assertEqual(code, 0, out)
        self.assertIn("Question fut-one is not confirmed for 24 hours", out)

    # Point 14: the fetching module runs before the adapters, inside the limit, only when it exists.

    def test_fetching_runs_before_the_adapters_within_the_limit(self):
        found = self.board_for(self.repo())
        order, calls = [], {}

        def run(item, cfg, seconds):
            order.append("fetch")
            calls.update({"seconds": seconds, "settings": cfg, "id": item.id})
            return {"ok": True, "note": "", "at": project.now()}

        fake = types.ModuleType("engine.fetching")
        fake.run = run
        adapter = Adapter("slow", lambda p, s, b: order.append("adapter") or {"n": 1})
        with mock.patch.dict(sys.modules, {"engine.fetching": fake}), \
                mock.patch.object(engine, "fetching", fake, create=True), \
                CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[adapter]):
            sync.sync(found, "tester", force=True)
        self.assertEqual(order, ["fetch", "adapter"])
        self.assertLessEqual(calls["seconds"], 60.0)
        self.assertEqual(calls["id"], found.id)
        self.assertIn("mainRef", calls["settings"])
        saved = read_json(os.path.join(found.state_dir, "sources", "remote.json"))
        self.assertTrue(saved["ok"])

    def test_a_failing_fetch_is_a_risk_and_a_missing_module_is_silent(self):
        found = self.board_for(self.repo())
        fake = types.ModuleType("engine.fetching")
        fake.run = lambda item, cfg, seconds: {"ok": False, "note": "the fetcher broke", "at": project.now()}
        with mock.patch.dict(sys.modules, {"engine.fetching": fake}), \
                mock.patch.object(engine, "fetching", fake, create=True), \
                mock.patch.object(sync_sources, "adapters", return_value=[]):
            sync.sync(found, "tester", force=True)
        self.assertTrue(any("Could not read branches on the remote" in str(row.get("what")) for row in self.risks(found)),
                        self.risks(found))
        restore = self.without_fetching()
        try:
            with mock.patch.object(sync_sources, "adapters", return_value=[]):
                sync.sync(found, "tester", force=True)
        finally:
            restore()
        self.assertFalse(os.path.exists(os.path.join(found.state_dir, "sources", "remote.json")))

    # Point 7: a lock file on the record branch is waited out, then named.

    def test_change_waits_out_a_lock_file_and_says_so(self):
        repo = self.repo()
        found = self.board_for(repo)
        store = store_mod.Store(found)
        lock = self.lock_of(repo, store.branch())
        os.makedirs(os.path.dirname(lock), exist_ok=True)
        with open(lock, "w", encoding="utf-8") as handle:
            handle.write("")
        started = time.time()
        with self.assertRaises(store_mod.Locked) as caught:
            store.change(lambda read: ({"notes/locked.json": {"id": "locked", "kind": "note", "text": "t",
                                                              "at": project.now(), "by": "tester", "done": None}},
                                       "queued"), "note locked")
        self.assertGreaterEqual(time.time() - started, 4.5)
        message = str(caught.exception)
        self.assertTrue(message.startswith("The record is locked by %s (since " % lock), message)
        self.assertTrue(message.endswith(". If no git command runs, remove it."), message)
        lines = cli_check.run(found, store_mod.Store(found), now=project.now(), by="tester")
        self.assertTrue(any("The record is locked by %s" % lock in line for line in lines), lines)

    def test_change_saves_when_the_lock_goes_away_in_time(self):
        repo = self.repo()
        found = self.board_for(repo)
        store = store_mod.Store(found)
        lock = self.lock_of(repo, store.branch())
        os.makedirs(os.path.dirname(lock), exist_ok=True)
        with open(lock, "w", encoding="utf-8") as handle:
            handle.write("")
        clock = threading.Timer(0.5, lambda: os.unlink(lock))
        clock.daemon = True
        clock.start()
        result = store.change(lambda read: ({"notes/quick.json": {"id": "quick", "kind": "note", "text": "t",
                                                                  "at": project.now(), "by": "tester", "done": None}},
                                             "queued"), "note quick")
        clock.join()
        self.assertEqual(result, "queued")

    # Point 11: the keep limits of the state folder.

    def test_changes_jsonl_keeps_the_newest_2000_lines(self):
        found = self.board_for(self.repo())
        os.makedirs(found.state_dir, exist_ok=True)
        path = os.path.join(found.state_dir, "changes.jsonl")
        row = {"at": "2026-01-01T00:00:00+00:00", "kind": "started", "part": "p", "text": "t", "label": None, "url": None}
        with open(path, "w", encoding="utf-8") as handle:
            for n in range(2050):
                handle.write(json.dumps(dict(row, id="old-%d" % n), sort_keys=True, ensure_ascii=False) + "\n")
        sync_report.append_changes(found, [], project.now())
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        self.assertEqual(len(lines), 2000)
        self.assertIn("old-2049", lines[-1])
        self.assertEqual(lines[0], json.dumps(dict(row, id="old-50"), sort_keys=True, ensure_ascii=False))
        sync_report.append_changes(found, [dict(row, id="new-1", at=project.now())], project.now())
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        self.assertEqual(len(lines), 2000)
        self.assertIn("new-1", lines[-1])
        self.assertEqual([name for name in os.listdir(found.state_dir) if name.startswith(".changes")], [])

    def test_stale_engine_staging_folders_are_swept(self):
        parent = os.path.join(self.home, "engine")
        os.makedirs(parent, exist_ok=True)
        old, fresh = os.path.join(parent, ".new-abc"), os.path.join(parent, ".new-def")
        os.makedirs(old); os.makedirs(fresh)
        stamp = time.time() - 2 * 3600
        os.utime(old, (stamp, stamp))
        code, out = self.board("sync", "--all", cwd=self.root)
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(fresh))

    def test_refused_requests_older_than_30_days_are_removed(self):
        found = self.board_for(self.repo())
        inbox.put(found.id, found.repo, "note", {"text": "old trouble"}, "tester")
        old_entry = inbox.take(found.id)[0]
        inbox.reject(old_entry, "not allowed")
        bad = os.path.join(self.inbox, found.id, "bad")
        old_name = os.listdir(bad)[0]
        stamp = time.time() - 31 * 86400
        os.utime(os.path.join(bad, old_name), (stamp, stamp))
        inbox.put(found.id, found.repo, "note", {"text": "new trouble"}, "tester")
        fresh_entry = inbox.take(found.id)[0]
        inbox.reject(fresh_entry, "still refused")
        names = os.listdir(bad)
        self.assertEqual(len(names), 2, names)
        fresh_name = next(name for name in names if name != old_name)
        sync_inbox.apply(found, "tester")
        self.assertEqual(sorted(os.listdir(bad)), sorted([fresh_name]))

    # guides/design.md must say the same things the engine now does, and stay under 2900 words.

    def test_design_document_matches_the_limits(self):
        path = os.path.join(SKILL_ROOT, "guides", "design.md")
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertLess(len(text.split()), 2900)
        for needle in ("clock.age", "The refresh was stopped after 2 minutes", "process group",
                       "MemoryMax=1G", "TasksMax=64", "Unit=project-board.service", "the disk is full",
                       "2000 lines", ".new-", "30 days", "fetching"):
            self.assertIn(needle, text, needle)


if __name__ == "__main__":
    unittest.main()
