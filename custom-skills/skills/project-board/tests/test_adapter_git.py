"""Tests for engine.adapters.git."""
import datetime
import os
import time
from unittest import mock

from tests.base import BoardTest

from engine import fetching, project
from engine.adapters import git as git_adapter


def _iso(seconds):
    return datetime.datetime.fromtimestamp(seconds).astimezone().replace(microsecond=0).isoformat()


def _commit(gt, path, name, message):
    with open(os.path.join(path, name), "w", encoding="utf-8") as handle:
        handle.write(message + "\n")
    gt._git(path, "add", name)
    gt._git(path, "commit", "-q", "-m", message)
    return gt._git(path, "rev-parse", "HEAD").strip()


class GitAdapterTest(BoardTest):
    def _project(self, path=None):
        path = path or self.repo()
        found = project.find(path)
        self.assertIsNotNone(found)
        return path, found

    def test_detect_branches_tags_and_main_ref(self):
        repo, found = self._project()
        remote_path = self._git(repo, "remote", "get-url", "origin").strip()
        self._git(repo, "tag", "-a", "v1", "-m", "one", "HEAD")
        old = self._git(repo, "rev-parse", "HEAD").strip()
        self._git(repo, "branch", "old", old)
        self._git(repo, "checkout", "-q", "-b", "div")
        _commit(self, repo, "d.txt", "diverged")
        self._git(repo, "checkout", "-q", "main")
        _commit(self, repo, "r.txt", "remote advance")
        self._git(repo, "push", "-q", "origin", "main")
        self._git(repo, "checkout", "-q", "-b", "local")
        _commit(self, repo, "l.txt", "local only")
        self._git(repo, "checkout", "-q", "main")
        self.assertTrue(git_adapter.detect(found, {}))
        self.assertTrue(fetching.run(found, {}, 60)["ok"])
        facts = git_adapter.collect(found, {"mainRef": "origin/main"}, None)
        self.assertEqual(facts["mainRef"], "origin/main")
        self.assertEqual(facts["mainSha"], self._git(repo, "rev-parse", "main").strip())
        branches = {row["name"]: row for row in facts["branches"]}
        self.assertTrue(branches["main"]["remote"])
        self.assertEqual((branches["main"]["ahead"], branches["main"]["behind"]), (0, 0))
        self.assertEqual(branches["main"]["unpushed"], 0)
        self.assertEqual((branches["div"]["ahead"], branches["div"]["behind"]), (1, 1))
        self.assertEqual((branches["div"]["remote"], branches["div"]["unpushed"]), (False, 1))
        self.assertEqual((branches["old"]["ahead"], branches["old"]["behind"]), (0, 1))
        self.assertEqual(branches["old"]["unpushed"], 0)
        self.assertEqual((branches["local"]["ahead"], branches["local"]["behind"]), (1, 0))
        self.assertEqual(branches["local"]["unpushed"], 1)
        self.assertEqual([tag["name"] for tag in facts["tags"]], ["v1"])
        self.assertEqual(facts["tags"][0]["sha"], old)
        self.assertTrue(facts["tags"][0]["at"])
        self.assertGreaterEqual(facts["commits24h"], 4)
        self.assertEqual(facts["merges24h"], 0)
        refs = git_adapter.resolve_read_refs(found, ["origin/main", {"ref": "origin/main", "paths": ["docs/*"]}])
        self.assertEqual(refs[0], "refs/project-board/heads/main")
        self.assertEqual(refs[1]["ref"], "refs/project-board/heads/main")
        self.assertEqual(len(project.git(found, "rev-parse", "--verify", "refs/project-board/heads/main").strip()), 40)
        self._git(remote_path, "branch", "remote-only", "main")
        os.unlink(fetching.stamp_path(found))  # the five minutes of the last fetch are over
        self.assertTrue(fetching.run(found, {}, 60)["ok"])
        facts = git_adapter.collect(found, {"mainRef": "main"}, None)
        names = {row["name"]: row for row in facts["branches"]}
        self.assertIn("remote-only", names)
        self.assertTrue(names["remote-only"]["remote"])
        self.assertEqual(names["remote-only"]["unpushed"], 0)

    def test_fetch_is_a_step_of_the_refresh_and_a_failure_marks_the_source(self):
        repo, found = self._project()
        remote_path = self._git(repo, "remote", "get-url", "origin").strip()
        self._git(remote_path, "branch", "late", "main")
        # the adapter does not fetch: the new branch is not read before the fetch step ran
        facts = git_adapter.collect(found, {"mainRef": "main"}, None)
        self.assertNotIn("note", facts)
        self.assertNotIn("late", {row["name"] for row in facts["branches"]})
        self.assertTrue(fetching.run(found, {}, 60)["ok"])
        facts = git_adapter.collect(found, {"mainRef": "main"}, None)
        self.assertIn("late", {row["name"] for row in facts["branches"]})
        # a failed fetch writes fetch.json and the adapter marks the git source failed with it
        self._git(repo, "remote", "set-url", "origin", os.path.join(self.root, "missing.git"))
        os.unlink(fetching.stamp_path(found))  # due again, the five minutes of the first fetch are over
        result = fetching.run(found, {}, 60)
        self.assertFalse(result["ok"], result)
        self.assertTrue(result["note"].startswith("Branches on the remote could not be read since "), result)
        with self.assertRaises(RuntimeError) as caught:
            git_adapter.collect(found, {"mainRef": "main"}, None)
        self.assertIn("Branches on the remote could not be read since", str(caught.exception))

    def test_old_git_fallback_matches_ahead_behind(self):
        repo, found = self._project()
        self._git(repo, "checkout", "-q", "-b", "feat")
        _commit(self, repo, "f.txt", "feat")
        self._git(repo, "checkout", "-q", "main")
        _commit(self, repo, "m.txt", "main")
        with mock.patch.object(git_adapter, "_modern", return_value=False):
            facts = git_adapter.collect(found, {"mainRef": "main"}, None)
        rows = {row["name"]: row for row in facts["branches"]}
        self.assertEqual((rows["feat"]["ahead"], rows["feat"]["behind"]), (1, 1))
        self.assertEqual((rows["main"]["ahead"], rows["main"]["behind"]), (0, 0))

    def test_worktrees_clean_dirty_and_nested(self):
        repo, found = self._project()
        clean = self.worktree(repo, "clean")
        dirty = self.worktree(repo, "dirty")
        with open(os.path.join(dirty, "work.txt"), "w", encoding="utf-8") as handle:
            handle.write("change\n")
        stamp = int(time.time()) + 500
        os.utime(os.path.join(dirty, "work.txt"), (stamp, stamp))
        nested = os.path.join(dirty, "inner")
        self._git(repo, "worktree", "add", "-q", "-b", "nested", nested)
        facts = git_adapter.collect(found, {"mainRef": "main"}, None)
        rows = {row["path"]: row for row in facts["worktrees"]}
        self.assertIn(os.path.realpath(clean), {os.path.realpath(p) for p in rows})
        self.assertIn(os.path.realpath(nested), {os.path.realpath(p) for p in rows})
        clean_row = rows[clean]
        dirty_row = rows[dirty]
        self.assertEqual(clean_row["branch"], "clean")
        self.assertFalse(clean_row["dirty"])
        self.assertTrue(dirty_row["dirty"])
        self.assertEqual(dirty_row["branch"], "dirty")
        self.assertEqual(dirty_row["movedAt"], _iso(stamp))
        self.assertRegex(dirty_row["sha"], r"^[0-9a-f]{40}$")
        self.assertFalse(rows[nested]["dirty"])

    def test_merge_count_and_unborn_repository(self):
        repo, found = self._project()
        self._git(repo, "checkout", "-q", "-b", "merged")
        _commit(self, repo, "mf.txt", "merged file")
        self._git(repo, "checkout", "-q", "main")
        _commit(self, repo, "mm.txt", "main file")
        self._git(repo, "merge", "-q", "--no-ff", "merged", "-m", "merge merged")
        facts = git_adapter.collect(found, {"mainRef": "main"}, None)
        self.assertEqual(facts["merges24h"], 1)
        self.assertGreaterEqual(facts["commits24h"], 3)

        unborn_path = os.path.join(self.root, "unborn")
        os.makedirs(unborn_path)
        self._git(unborn_path, "init", "-q")
        self._git(unborn_path, "symbolic-ref", "HEAD", "refs/heads/main")
        self._git(unborn_path, "config", "user.name", "Board Test")
        self._git(unborn_path, "config", "user.email", "board-test@localhost")
        with open(os.path.join(unborn_path, "new.txt"), "w", encoding="utf-8") as handle:
            handle.write("new\n")
        unborn = project.find(unborn_path)
        facts = git_adapter.collect(unborn, {"mainRef": "main"}, None)
        self.assertIsNone(facts["mainSha"])
        self.assertEqual(facts["branches"], [])
        self.assertEqual(facts["tags"], [])
        self.assertEqual(facts["commits24h"], 0)
        self.assertEqual(len(facts["worktrees"]), 1)
        self.assertTrue(facts["worktrees"][0]["dirty"])
        self.assertTrue(facts["worktrees"][0]["movedAt"])

    def test_many_branches_and_worktrees_second_run_is_cached_and_cheap(self):
        repo, found = self._project()
        for n in range(200):
            self._git(repo, "branch", "b%03d" % n)
        for n in range(30):
            self.worktree(repo, "wt%02d" % n)
        first = git_adapter.collect(found, {"mainRef": "main"}, None)
        self.assertEqual(len(first["worktrees"]), 31)
        calls = []
        real = project.git
        def counted(found_arg, *args, **kwargs):
            calls.append(args)
            return real(found_arg, *args, **kwargs)
        start = time.monotonic()
        with mock.patch.object(project, "git", side_effect=counted):
            second = git_adapter.collect(found, {"mainRef": "main"}, None)
        elapsed = time.monotonic() - start
        self.assertEqual(len(second["branches"]), len(first["branches"]))
        self.assertEqual(second["worktrees"][0]["movedAt"], first["worktrees"][0]["movedAt"])
        self.assertLess(len(calls), 45, len(calls))
        self.assertLess(elapsed, 2.0, elapsed)
