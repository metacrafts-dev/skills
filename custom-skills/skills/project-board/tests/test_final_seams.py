"""Closing the seams: GIT_SAFE everywhere, request ids and trailers, remaining time."""
import ast, os, subprocess, time
from unittest import mock

from tests.base import BoardTest, SKILL_ROOT
from tests.test_sync import CombineStub, settings
from engine import cli_ops, inbox, mdtext, project, render, store as store_mod, sync, sync_inbox, sync_sources
from engine.adapters import docs as docs_adapter


class FinalSeamsTest(BoardTest):
    def board_for(self, repo):
        found = project.find(repo)
        project.register(found, "tester")
        store_mod.Store(found).create(settings())
        return found

    def test_no_engine_file_starts_git_without_git_safe(self):
        root = os.path.join(SKILL_ROOT, "engine")
        bad = []
        for base, _dirs, names in os.walk(root):
            for name in names:
                if not name.endswith(".py"):
                    continue
                path = os.path.join(base, name)
                with open(path, "r", encoding="utf-8") as handle:
                    source = handle.read()
                tree = ast.parse(source, path)
                for node in ast.walk(tree):
                    if not isinstance(node, ast.stmt):
                        continue
                    starts_git = any(
                        isinstance(sub, ast.List) and sub.elts
                        and isinstance(sub.elts[0], ast.Constant) and sub.elts[0].value == "git"
                        for sub in ast.walk(node))
                    if starts_git and "GIT_SAFE" not in ast.unparse(node):
                        bad.append("%s:%d" % (os.path.relpath(path, SKILL_ROOT), getattr(node, "lineno", 0)))
        self.assertEqual(bad, [], "git is started without project.GIT_SAFE")

    def _install_hooks(self, repo, marks):
        hookdir = os.path.join(repo, ".git", "hooks")
        os.makedirs(hookdir, exist_ok=True)
        for name in ("reference-transaction", "pre-push"):
            hook = os.path.join(hookdir, name)
            with open(hook, "w", encoding="utf-8") as handle:
                handle.write("#!/bin/sh\ntouch '%s'\n" % marks[name])
            os.chmod(hook, 0o755)
        monitor = os.path.join(self.root, "fsmonitor.sh")
        with open(monitor, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\ntouch '%s'\nexit 0\n" % marks["fsmonitor"])
        os.chmod(monitor, 0o755)
        self._git(repo, "config", "core.fsmonitor", monitor)

    def test_hooks_do_not_run_for_save_exchange_and_docs_read(self):
        repo = self.repo()
        docs_dir = os.path.join(repo, "docs")
        os.makedirs(docs_dir)
        with open(os.path.join(docs_dir, "guide.md"), "w", encoding="utf-8") as handle:
            handle.write("# Guide\n\nThe guide explains how the board reads documents.\n")
        self._git(repo, "add", "docs/guide.md")
        self._git(repo, "commit", "-q", "-m", "docs")
        found = project.find(repo)
        project.register(found, "tester")
        store = store_mod.Store(found)
        store.create(settings())
        project.allow(found, None)
        marks = {name: os.path.join(self.root, name + "-ran")
                 for name in ("reference-transaction", "pre-push", "fsmonitor")}
        self._install_hooks(repo, marks)
        cli_apply_entry = {"id": "req-save.json", "project": found.id, "op": "note",
                           "args": {"text": "Saved while hooks exist"}, "by": "tester"}
        from engine import cli
        cli.apply(found, cli_apply_entry)
        self.assertFalse(os.path.exists(marks["reference-transaction"]))
        self.assertEqual(store.exchange(timeout=30), "pushed")
        self.assertFalse(os.path.exists(marks["pre-push"]))
        self.assertFalse(os.path.exists(marks["reference-transaction"]))
        facts = docs_adapter.collect(found, {"readRefs": ["main"]}, None)
        self.assertTrue(facts["docs"])
        self.assertFalse(os.path.exists(marks["fsmonitor"]))
        head = self._git(repo, "rev-parse", "HEAD").strip()
        mdtext._git_raw(found, ["update-ref", "refs/heads/probe", head])
        self.assertFalse(os.path.exists(marks["reference-transaction"]))

    def test_request_saved_before_kill_is_not_filed_twice(self):
        found = self.board_for(self.repo())
        inbox.put(found.id, found.repo, "note", {"text": "Only once"}, "tester")
        entry = inbox.take(found.id)[0]
        store = store_mod.Store(found)
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[]), \
                mock.patch.object(sync_inbox, "_finish", side_effect=RuntimeError("killed after save")):
            sync.sync(found, "tester")
        self.assertEqual(len(inbox.entries(found.id)), 1)
        self.assertEqual(len(store.all("notes/")), 1)
        message = self._git(found.repo, "log", "-n", "1", "--format=%B", store.head()).strip()
        self.assertIn("Request: " + entry["id"], message)
        self.assertTrue(store.filed(entry["id"]))
        head = store.head()
        with CombineStub(), mock.patch.object(sync_sources, "adapters", return_value=[]), \
                mock.patch.object(cli_ops, "compute", side_effect=AssertionError("filed a second time")):
            sync.sync(found, "tester")
        self.assertEqual(store.head(), head)
        self.assertEqual(len(store.all("notes/")), 1)
        self.assertEqual(inbox.entries(found.id), [])

    def test_exchange_honours_remaining_time(self):
        found = self.board_for(self.repo())
        store = store_mod.Store(found)
        start = time.monotonic()
        self.assertEqual(store.exchange(timeout=0), "local only: out of time")
        self.assertLess(time.monotonic() - start, 2.0)
        seen = []
        def slow_run(command, **kwargs):
            seen.append(kwargs.get("timeout"))
            time.sleep(0.2)
            raise subprocess.TimeoutExpired(command, kwargs.get("timeout"))
        with mock.patch.object(store_mod.subprocess, "run", side_effect=slow_run):
            result = store.exchange(timeout=0.12)
        self.assertEqual(result, "local only: out of time")
        self.assertTrue(seen)
        self.assertLessEqual(max(value for value in seen if value is not None), 0.121)

    def test_render_honours_remaining_time_and_passes_it_to_docs_git(self):
        found = self.board_for(self.repo())
        with self.assertRaises(TimeoutError):
            render.write(found, {}, {}, {}, timeout=0)
        rows = [{"id": "guide", "path": "docs/guide.md", "ref": "main", "blob": "0" * 40}]
        calls = []
        def slow(project_arg, shas, timeout=40):
            calls.append(timeout)
            time.sleep(0.2)
            return {}
        with mock.patch.object(mdtext, "read_blobs", side_effect=slow):
            with self.assertRaises(TimeoutError):
                render.write(found, {"meta": {}, "docs": rows}, {}, {"docs": {"docs": rows, "hidden": []}}, timeout=0.06)
        self.assertTrue(calls)
        self.assertLessEqual(calls[0], 0.07)
