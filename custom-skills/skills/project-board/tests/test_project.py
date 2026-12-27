"""Tests for engine.project."""
import json
import os
import re
import subprocess
import sys
import time
import unittest
from unittest import mock

from tests.base import BoardTest, SKILL_ROOT, fake

from engine import project


class ProjectTest(BoardTest):
    def test_same_id_from_two_worktrees(self):
        repo = self.repo()
        tree = self.worktree(repo, "feature")
        sub = os.path.join(repo, "sub")
        os.makedirs(sub)
        first = project.find(repo)
        second = project.find(tree)
        third = project.find(sub)
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertIsNotNone(third)
        self.assertRegex(first.id, r"^[0-9a-f]{12}$")
        self.assertEqual(first.id, second.id)
        self.assertEqual(first.id, third.id)
        self.assertEqual(first.common, second.common)
        self.assertEqual(first.repo, second.repo)
        self.assertEqual(first.slug, second.slug)
        self.assertEqual(first.state_dir, os.path.join(self.home, "state", first.id))
        self.assertEqual(first.site_dir, os.path.join(self.home, "site", first.slug))

    def test_slug_clash(self):
        first_repo = self.repo()
        second_repo = self.repo()
        first = project.find(first_repo)
        second = project.find(second_repo)
        project.register(first, "tester")
        project.register(second, "tester")
        self.assertEqual(first.slug, "demo")
        self.assertEqual(second.slug, "demo-" + second.id[:4])
        self.assertNotEqual(first.site_dir, second.site_dir)
        self.assertEqual(second.site_dir, os.path.join(self.home, "site", second.slug))
        record = project.read_json(
            os.path.join(self.home, "projects", second.id + ".json"), None
        )
        self.assertEqual(record["slug"], second.slug)
        self.assertIsNone(record["public"])
        self.assertEqual(record["commonDir"], second.common)
        mode = os.stat(os.path.join(self.home, "projects", second.id + ".json")).st_mode & 0o777
        self.assertEqual(mode, 0o600)
        home_mode = os.stat(self.home).st_mode & 0o777
        self.assertEqual(home_mode, 0o700)

    def test_four_processes_register_at_once(self):
        repos = [self.repo() for _ in range(4)]
        ready_at = time.time() + 0.8
        script = (
            "import sys, time\n"
            "import engine.project as p\n"
            "target = float(sys.argv[2])\n"
            "repo = p.find(sys.argv[1])\n"
            "while time.time() < target:\n"
            "    time.sleep(0.005)\n"
            "p.register(repo, 'worker')\n"
            "print(repo.id + ' ' + repo.slug, flush=True)\n"
        )
        procs = [
            subprocess.Popen(
                [sys.executable, "-c", script, repo, str(ready_at)],
                cwd=SKILL_ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=os.environ.copy(),
            )
            for repo in repos
        ]
        results = []
        for proc in procs:
            out, err = proc.communicate(timeout=20)
            self.assertEqual(proc.returncode, 0, err)
            results.append(out.strip().split())
        self.assertEqual(len(results), 4)
        ids = [parts[0] for parts in results]
        slugs = [parts[1] for parts in results]
        self.assertEqual(len(set(ids)), 4)
        self.assertEqual(len(set(slugs)), 4)
        self.assertEqual(slugs.count("demo"), 1)
        for pid, slug in results:
            if slug != "demo":
                self.assertEqual(slug, "demo-" + pid[:4])
        for pid, slug in results:
            path = os.path.join(self.home, "projects", pid + ".json")
            self.assertTrue(os.path.exists(path))
            data = project.read_json(path, None)
            self.assertEqual(data["id"], pid)
            self.assertEqual(data["slug"], slug)
        self.assertEqual(len(project.registered()), 4)

    def test_run_stub(self):
        self.assertEqual(project.run("systemctl", ["is-active", "project-board.timer"]), "")
        log_path = os.path.join(self.home, "dry.log")
        with open(log_path, "r", encoding="utf-8") as handle:
            log = handle.read()
        self.assertIn("systemctl 2", log)

        os.makedirs(os.path.join(self.home, "dry"), exist_ok=True)
        project.write_json(os.path.join(self.home, "dry", "systemctl.json"), "active\n")
        self.assertEqual(project.run("systemctl", ["is-active", "project-board.timer"]), "active\n")
        project.write_json(
            os.path.join(self.home, "dry", "gh.json"),
            {"data": {"repository": {"name": "demo"}}},
        )
        gh_out = project.run("gh", ["api", "graphql"])
        self.assertEqual(json.loads(gh_out)["data"]["repository"]["name"], "demo")
        secret = fake("ghp_", "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5")
        project.run("curl", ["--config", "-"], input=secret)
        with open(log_path, "r", encoding="utf-8") as handle:
            self.assertNotIn(secret, handle.read())
        with self.assertRaises(ValueError):
            project.run("sh", ["-c", "true"])

    def test_find_outside_repository_returns_none(self):
        outside = os.path.join(self.root, "outside")
        os.makedirs(outside)
        self.assertIsNone(project.find(outside))
        self.assertIsNone(project.find(os.path.join(self.root, "missing")))

    def test_inherited_git_environment_does_not_disturb_git(self):
        repo = self.repo()
        found = project.find(repo)
        head = project.git(found, "rev-parse", "HEAD")
        self.assertRegex(head, r"^[0-9a-f]{40}$")
        poison = {
            "GIT_DIR": os.path.join(self.root, "bogus.git"),
            "GIT_INDEX_FILE": os.path.join(self.root, "bogus.index"),
            "GIT_WORK_TREE": os.path.join(self.root, "bogus-work"),
            "GIT_COMMON_DIR": os.path.join(self.root, "bogus-common"),
        }
        with mock.patch.dict(os.environ, poison, clear=False):
            self.assertEqual(project.git(found, "rev-parse", "HEAD"), head)
            self.assertEqual(project.git(found, "status", "--porcelain"), "")
            self.assertEqual(project.find(repo).id, found.id)
        with self.assertRaises(project.GitError) as caught:
            project.git(found, "rev-parse", "does-not-exist")
        self.assertTrue(caught.exception.stderr)
        self.assertIn("does-not-exist", str(caught.exception))

    def test_paths_json_tool_and_remove(self):
        found_paths = project.paths()
        self.assertEqual(found_paths["home"], self.home)
        self.assertEqual(found_paths["bin"], self.bin)
        self.assertEqual(found_paths["units"], self.units)
        self.assertEqual(found_paths["inbox"], self.inbox)
        self.assertEqual(found_paths["config"], self.config)
        self.assertEqual(found_paths["user_home"], self.user_home)

        target = os.path.join(self.root, "nested", "data.json")
        project.write_json(target, {"b": [1, 2], "a": "é"})
        with open(target, "r", encoding="utf-8") as handle:
            raw = handle.read()
        self.assertEqual(raw, '{\n  "a": "é",\n  "b": [\n    1,\n    2\n  ]\n}\n')
        self.assertEqual(os.stat(target).st_mode & 0o777, 0o600)
        self.assertEqual(project.read_json(target, None), {"a": "é", "b": [1, 2]})
        self.assertEqual(project.read_json(os.path.join(self.root, "absent.json"), {"x": 1}), {"x": 1})
        self.assertRegex(project.now(), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")

        with mock.patch.object(project, "_tool_in_parents", return_value="claude"):
            self.assertEqual(project.tool(), "claude")
        with mock.patch.object(project, "_tool_in_parents", return_value=None):
            os.environ["PROJECT_BOARD_BY"] = "custom-tool"
            self.assertEqual(project.tool(), "custom-tool")
            os.environ.pop("PROJECT_BOARD_BY")
            self.assertEqual(project.tool(), "terminal")

        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        self.assertEqual([p.id for p in project.registered()], [found.id])
        self.assertTrue(project.remove(found.id))
        self.assertEqual(project.registered(), [])
        self.assertFalse(project.remove("../etc/passwd"))

    def test_git_safe_blocks_repository_hooks_and_fsmonitor(self):
        repo = self.repo()
        found = project.find(repo)
        hook_mark = os.path.join(self.root, "hook-ran")
        fs_mark = os.path.join(self.root, "fsmonitor-ran")
        hook = os.path.join(repo, ".git", "hooks", "reference-transaction")
        with open(hook, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\ntouch %s\n" % hook_mark)
        os.chmod(hook, 0o755)
        monitor = os.path.join(self.root, "fsmonitor.sh")
        with open(monitor, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\ntouch %s\nexit 0\n" % fs_mark)
        os.chmod(monitor, 0o755)
        self._git(repo, "config", "core.fsmonitor", monitor)
        head = self._git(repo, "rev-parse", "HEAD").strip()
        project.git(found, "update-ref", "refs/heads/hooked", head)
        project.git(found, "status", "--porcelain")
        self.assertFalse(os.path.exists(hook_mark))
        self.assertFalse(os.path.exists(fs_mark))

    def test_allowed_allow_may_push_and_board_allow(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        record = project.read_json(os.path.join(self.home, "projects", found.id + ".json"))
        self.assertTrue(record["roots"])
        self.assertIsNone(record["publicFor"])
        outside = os.path.join(self.root, "outside")
        os.makedirs(outside)
        note = os.path.join(outside, "note.md")
        with open(note, "w", encoding="utf-8") as handle:
            handle.write("hello\n")
        self.assertTrue(project.allowed(found, os.path.join(repo, "README.md")))
        self.assertFalse(project.allowed(found, note))
        self.assertFalse(project.allowed(found, outside))
        project.allow(found, os.path.join(outside, "*"))
        self.assertTrue(project.allowed(found, note))
        link = os.path.join(outside, "escape.md")
        os.symlink(note, link)
        self.assertTrue(project.allowed(found, link))
        elsewhere = os.path.join(self.root, "elsewhere.md")
        with open(elsewhere, "w", encoding="utf-8") as handle:
            handle.write("no\n")
        escape = os.path.join(outside, "to-elsewhere.md")
        os.symlink(elsewhere, escape)
        self.assertFalse(project.allowed(found, escape))
        realdir = os.path.join(self.root, "realnotes")
        os.makedirs(realdir)
        linked = os.path.join(self.root, "linkednotes")
        os.symlink(realdir, linked)
        in_real = os.path.join(realdir, "todo.md")
        with open(in_real, "w", encoding="utf-8") as handle:
            handle.write("ok\n")
        self.assertFalse(project.allowed(found, in_real))
        project.allow(found, os.path.join(linked, "*"))
        self.assertTrue(project.allowed(found, os.path.join(linked, "todo.md")))
        self.assertTrue(project.allowed(found, in_real))
        self.assertFalse(project.allowed(found, elsewhere))
        self.assertEqual(project.may_push(found), (False, "it is unknown whether this project is public"))
        code, out = self.board("allow", "--push", cwd=repo)
        self.assertEqual(code, 0, out)
        self.assertEqual(project.may_push(found), (True, ""))
        code, out = self.board("allow", os.path.join(outside, "other", "*"), cwd=repo)
        self.assertEqual(code, 0, out)
        data = project.read_json(os.path.join(self.config, "allow.json"))
        self.assertIn(found.id, data)
        self.assertIn(os.path.join(outside, "other", "*"), data[found.id]["files"])
        path = os.path.join(self.home, "projects", found.id + ".json")
        record = project.read_json(path)
        record["public"] = True
        project.write_json(path, record)
        self.assertFalse(project.may_push(found)[0])
        record["public"] = False
        project.write_json(path, record)
        self.assertEqual(project.may_push(found), (True, ""))
