"""Tests for engine.sync: locking, adapters, changes, sync_all and the joined build."""
import importlib.util, json, os, shutil, subprocess, sys, time, types, unittest
from unittest import mock
from tests.base import BoardTest, SKILL_ROOT
import engine
from engine import inbox, project, setup, store as store_mod, sync, sync_sources

WORKER = """
import sys, time, types
import engine
from engine import project, sync, sync_sources
repo, marker, nap, start = sys.argv[1], sys.argv[2], float(sys.argv[3]), float(sys.argv[4])
stub = types.ModuleType("engine.combine")
def build(record, facts, sources, before, now):
    notes = [{"kind": "note", "text": v.get("text"), "at": v.get("at"), "done": v.get("done")}
             for k, v in sorted(record.items()) if k.startswith("notes/") and isinstance(v, dict)]
    return ({"meta": {"project": "demo", "generated": now, "sources": []}, "waiting": [], "parts": [], "risks": [], "notes": notes}, [], {"now": now})
stub.build = build
sys.modules["engine.combine"] = stub
engine.combine = stub
class Ad:
    NAME, EVERY = "slow", 1
    def detect(self, p, s): return True
    def collect(self, p, s, before):
        if marker != "-":
            with open(marker, "a", encoding="utf-8") as handle: handle.write("x\\n")
        time.sleep(nap)
        return {"seen": True}
sync_sources.adapters = lambda: [Ad()]
while time.time() < start: time.sleep(0.005)
res = sync.sync(project.find(repo), "worker")
print("skipped" if isinstance(res, dict) and res.get("skipped") else "worked", flush=True)
"""

def settings():
    return {"projectBoard": 1, "name": "demo", "mainRef": "main", "readRefs": [], "denyPaths": [],
            "adapters": {}, "lanes": [{"id": "core", "name": "Core", "serial": True}],
            "limits": {"recordBehindMinutes": 60, "questionHours": 24, "silentMinutes": 20}, "push": True}

def read_text(path):
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()

def read_assign(path, key):
    prefix = "window.BOARD.%s = " % key
    for line in read_text(path).splitlines():
        if line.startswith(prefix):
            return json.loads(line[len(prefix):].rstrip(";"))
    raise AssertionError(key)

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
    def __init__(self, name, collect, detect=None):
        self.NAME, self.EVERY = name, 1
        self.collect, self.detect = collect, detect or (lambda p, s: True)

class SyncTest(BoardTest):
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

    def script(self):
        path = os.path.join(self.root, "worker.py")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(WORKER)
        return path

    def test_six_processes_one_works_and_a_save_during_run_is_on_page(self):
        repo = self.repo()
        found = self.board_for(repo)
        marker = os.path.join(self.root, "marker")
        start = time.time() + 1.0
        procs = [subprocess.Popen([sys.executable, self.script(), repo, marker, "1.2", str(start)],
                                  cwd=SKILL_ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, env=self.env()) for _ in range(6)]
        for _ in range(400):
            if os.path.exists(marker):
                break
            time.sleep(0.02)
        self.assertTrue(os.path.exists(marker))
        code, out = self.board("note", "Saved during run", cwd=repo)
        self.assertEqual(code, 0, out)
        results = []
        for proc in procs:
            stdout, stderr = proc.communicate(timeout=40)
            self.assertEqual(proc.returncode, 0, stderr)
            results.append(stdout.strip())
        self.assertEqual(results.count("worked"), 1, results)
        notes = read_assign(os.path.join(found.site_dir, "data", "notes.js"), "notes")
        self.assertIn("Saved during run", [n["text"] for n in notes])

    def test_holder_killed_next_process_works(self):
        repo = self.repo()
        found = self.board_for(repo)
        marker = os.path.join(self.root, "kill-marker")
        proc = subprocess.Popen([sys.executable, self.script(), repo, marker, "30", str(time.time())],
                                cwd=SKILL_ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, env=self.env())
        for _ in range(400):
            if os.path.exists(marker):
                break
            time.sleep(0.02)
        self.assertTrue(os.path.exists(marker))
        proc.kill(); proc.wait(timeout=10)
        second = subprocess.run([sys.executable, self.script(), repo, "-", "0.05", str(time.time())],
                                cwd=SKILL_ROOT, capture_output=True, text=True, timeout=30, env=self.env())
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stdout.strip(), "worked")
        self.assertTrue(os.path.isfile(os.path.join(found.state_dir, "sync.json")))

    def test_failing_and_hanging_adapters_keep_last_good_facts_with_old_time(self):
        repo = self.repo()
        found = self.board_for(repo)
        sources = os.path.join(found.state_dir, "sources")
        old = {"facts": {"good": 1}, "at": "2020-01-01T00:00:00+00:00", "ok": True, "note": ""}
        for name in ("fail", "hang"):
            project.write_json(os.path.join(sources, name + ".json"), old)
        def fail(p, s, before): raise RuntimeError("boom")
        def hang(p, s, before): time.sleep(2); return {"late": True}
        adapters = [Adapter("fail", fail), Adapter("hang", hang), Adapter("ok", lambda p, s, b: {"n": 2})]
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=adapters), \
                mock.patch.object(sync_sources, "ADAPTER_TIMEOUT", 0.4):
            result = sync.sync(found, "tester", force=True)
        self.assertTrue(result["ok"], result)
        for name in ("fail", "hang"):
            saved = project.read_json(os.path.join(sources, name + ".json"))
            self.assertEqual(saved["facts"], {"good": 1})
            self.assertEqual(saved["at"], old["at"])
            self.assertFalse(saved["ok"])
            self.assertTrue(saved["note"])
        hung = project.read_json(os.path.join(sources, "hang.json"))
        self.assertIn("timed out", hung["note"])
        good = project.read_json(os.path.join(sources, "ok.json"))
        self.assertEqual(good["facts"], {"n": 2})
        self.assertTrue(good["ok"])

    def test_sync_all_keeps_going_and_marks_missing_folder(self):
        good_repo = self.repo("good")
        gone_repo = self.repo("gone")
        good = self.board_for(good_repo)
        gone = project.find(gone_repo)
        project.register(gone, "tester")
        shutil.rmtree(gone_repo)
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[]):
            results = sync.sync_all()
        marked = project.read_json(os.path.join(gone.state_dir, "sync.json"), {})
        self.assertFalse(marked["ok"])
        self.assertIn("not found since", marked["note"])
        self.assertIn("notFoundSince", marked)
        self.assertTrue(os.path.isfile(os.path.join(good.site_dir, "data", "meta.js")))
        self.assertTrue(any(r.get("id") == gone.id and not r.get("ok") for r in results))
        self.assertTrue(any(r.get("id") == good.id for r in results))

    def test_sync_all_runs_only_valid_unregistered_setup_requests(self):
        repo = self.repo()
        found = project.find(repo)
        inbox.put(found.id, found.repo, "setup", {"repo": found.repo, "path": repo}, "tester")
        inbox.put("other-id", "", "note", {"text": "keep me"}, "tester")
        inbox.put("bad-id", "", "setup", {"repo": os.path.join(self.root, "absent")}, "bad")
        calls = []
        def fake_setup(path):
            calls.append(path)
            other = project.find(path)
            project.register(other, "tester")
            store_mod.Store(other).create(settings())
            return []
        with mock.patch.object(setup, "run", side_effect=fake_setup), \
                mock.patch.object(sync, "sync", return_value={"ok": True}):
            results = sync.sync_all()
        self.assertEqual(calls, [repo])
        self.assertTrue(any(r.get("setup") == repo for r in results))
        folder = os.path.join(self.inbox, "other-id")
        names = [n for n in os.listdir(folder) if n.endswith(".json")]
        self.assertEqual(len(names), 1, "other-id")
        self.assertEqual(inbox.entries("bad-id"), [])
        bad = os.path.join(self.inbox, "bad-id", "bad")
        self.assertEqual(len(os.listdir(bad)), 1)

    @unittest.skipUnless(importlib.util.find_spec("engine.combine") is not None, "engine.combine is missing")
    def test_joined_with_real_combine_and_git_adapter(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        cfg = settings()
        names = ("github", "agents", "docs", "runbook", "decisions", "lists", "testlogs", "lessons", "reports", "guesses")
        cfg["adapters"] = dict({"git": {"on": True}}, **{name: {"on": False} for name in names})
        store_mod.Store(found).create(cfg)
        result = sync.sync(found, "tester", force=True)
        self.assertTrue(result["ok"], result)
        meta = read_assign(os.path.join(found.site_dir, "data", "meta.js"), "meta")
        self.assertEqual(meta["slug"], found.slug)
        self.assertTrue(any(s["name"] == "git" and s["ok"] for s in meta["sources"]))
        self.assertTrue(os.path.isfile(os.path.join(found.state_dir, "sync.json")))
