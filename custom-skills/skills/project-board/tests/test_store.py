"""Tests for engine.store: reading and changing the record."""
import hashlib
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from tests.base import BoardTest, SKILL_ROOT

from engine import project, store


def settings(name="demo", **extra):
    data = {"projectBoard": 1, "name": name, "mainRef": "main", "readRefs": [], "denyPaths": [],
            "adapters": {}, "lanes": [{"id": "core", "name": "Core", "serial": True}],
            "limits": {"recordBehindMinutes": 60, "questionHours": 24, "silentMinutes": 20}, "push": True}
    data.update(extra)
    return data


def note(ident, at="2026-01-01T00:00:00+00:00"):
    return {"id": ident, "kind": "note", "text": ident, "at": at, "by": "tester", "done": None}


def digest(path):
    try:
        with open(path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()
    except OSError:
        return None


def untouched(test, repo):
    """What no call may change: working folder, index, HEAD, FETCH_HEAD and refs/remotes/*."""
    found = project.find(repo)
    state = {"refs/remotes": test._git(repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/remotes")}
    paths = [os.path.join(found.common, name) for name in ("HEAD", "index", "FETCH_HEAD")]
    worktrees = os.path.join(found.common, "worktrees")
    if os.path.isdir(worktrees):
        for name in sorted(os.listdir(worktrees)):
            paths += [os.path.join(worktrees, name, part) for part in ("HEAD", "index")]
    for root, folders, names in os.walk(repo):
        folders[:] = [folder for folder in folders if folder != ".git"]
        paths += [os.path.join(root, name) for name in names if name != ".git"]
    for path in paths:
        state[path] = digest(path)
    return state


WRITER = """
import sys, time
from engine import project, store
path, start, ident = sys.argv[1], float(sys.argv[2]), sys.argv[3]
while time.time() < start:
    time.sleep(0.005)
s = store.Store(project.find(path))
def write(read):
    item = {"id": ident, "kind": "note", "text": ident, "at": "2026-01-01T00:00:00+00:00", "by": "worker", "done": None}
    return ({"notes/%s.json" % ident: item}, ident)
print(s.change(write, "note " + ident), flush=True)
"""

FIELD = """
import sys, time
from engine import project, store
path, start, field = sys.argv[1], float(sys.argv[2]), sys.argv[3]
while time.time() < start:
    time.sleep(0.005)
s = store.Store(project.find(path))
def write(read):
    item = dict(read("parts/p1.json"))
    item[field] = "set by " + field
    return ({"parts/p1.json": item}, field)
print(s.change(write, "set " + field), flush=True)
"""


class StoreCase(BoardTest):
    def register(self, repo, public=False):
        found = project.find(repo)
        project.register(found, "tester")
        path = os.path.join(self.home, "projects", found.id + ".json")
        record = project.read_json(path, {})
        record["public"] = public
        project.write_json(path, record)
        return found

    def open_store(self, repo, public=False):
        return store.Store(self.register(repo, public))

    def clone(self, source, name):
        target = os.path.join(self.root, "clones", name)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        self._git(os.path.dirname(target), "clone", "-q", source, target)
        return target

    def remote_of(self, repo):
        return self._git(repo, "remote", "get-url", "origin").strip()

    def workers(self, script, jobs, timeout=90):
        start = time.time() + 0.8
        procs = [subprocess.Popen([sys.executable, "-c", script, path, str(start)] + list(args),
                                  cwd=SKILL_ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, env=os.environ.copy())
                 for path, args in jobs]
        results = []
        for proc in procs:
            out, err = proc.communicate(timeout=timeout)
            self.assertEqual(proc.returncode, 0, err)
            results.append(out.strip())
        return results


class ReadWriteTest(StoreCase):
    def test_nothing_yet(self):
        s = store.Store(project.find(self.repo()))
        self.assertIsNone(s.branch())
        self.assertIsNone(s.head())
        self.assertIsNone(s.read("board.json"))
        self.assertEqual(s.all(), {})
        self.assertEqual(s.log(5), [])
        self.assertIsNone(s.at("2030-01-01T00:00:00+00:00"))
        self.assertTrue(s.writable())

    def test_create_change_read_all_and_log(self):
        repo = self.repo()
        s = self.open_store(repo)
        self.assertEqual(s.create(settings()), "board")
        first = s.head()
        self.assertEqual(s.create(settings()), "board")
        self.assertEqual(s.head(), first)
        self.assertEqual(s.read("board.json"), settings())
        self.assertIsNone(s.read("notes/none.json"))
        self.assertEqual(s.change(lambda read: ({"notes/n1.json": note("n1")}, "saved"), "note n1"), "saved")
        self.assertNotEqual(s.head(), first)
        self.assertEqual(sorted(s.all()), ["board.json", "notes/n1.json"])
        self.assertEqual(sorted(s.all("notes/")), ["notes/n1.json"])
        self.assertEqual(s.all("notes/")["notes/n1.json"], note("n1"))
        rows = s.log(5)
        self.assertEqual([row["subject"] for row in rows], ["note n1", "board: first record"])
        self.assertRegex(rows[0]["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        raw = self._git(repo, "show", "refs/heads/board:notes/n1.json")
        self.assertEqual(raw, json.dumps(note("n1"), sort_keys=True, indent=2) + "\n")
        self.assertEqual(self._git(repo, "log", "-1", "--format=%an <%ae>", "refs/heads/board").strip(),
                         "project-board <project-board@localhost>")
        self.assertIn("Signed-off-by: project-board <project-board@localhost>",
                      self._git(repo, "log", "-1", "--format=%B", "refs/heads/board"))

    def test_no_change_makes_no_commit(self):
        repo = self.repo()
        s = self.open_store(repo)
        s.create(settings())
        s.change(lambda read: ({"notes/n1.json": note("n1")}, None), "note n1")
        head = s.head()
        self.assertIsNone(s.change(lambda read: ({}, None), "nothing"))
        self.assertEqual(s.change(lambda read: ({"notes/n1.json": read("notes/n1.json")}, "same"), "again"), "same")
        self.assertEqual(s.change(lambda read: ({"notes/gone.json": None}, "gone"), "delete what is not there"), "gone")
        self.assertEqual(s.head(), head)
        self.assertEqual(s.change(lambda read: ({"notes/n1.json": None}, "removed"), "remove n1"), "removed")
        self.assertEqual(s.all(), {"board.json": settings()})
        self.assertEqual(self._git(repo, "rev-list", "--count", "refs/heads/board").strip(), "3")

    def test_a_path_outside_the_record_is_refused(self):
        s = self.open_store(self.repo())
        s.create(settings())
        head = s.head()
        for path in ("../escape.json", "/etc/passwd", "notes/../../x.json", "", "notes//x.json"):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    s.change(lambda read, path=path: ({path: {"a": 1}}, None), "bad path")
        self.assertEqual(s.head(), head)

    def test_at_gives_the_record_of_a_time(self):
        s = self.open_store(self.repo())
        s.create(settings())
        first = s.head()
        time.sleep(1.1)
        s.change(lambda read: ({"notes/n1.json": note("n1")}, None), "note n1")
        second = s.head()
        rows = s.log(5)
        self.assertEqual(len(rows), 2)
        self.assertEqual(s.at(rows[0]["at"]), second)
        self.assertEqual(s.at(rows[1]["at"]), first)
        self.assertIsNone(s.at("2000-01-01T00:00:00+00:00"))
        self.assertEqual(s.at("2030-01-01T00:00:00+00:00"), second)

    def test_thirty_processes_write_thirty_files_from_three_worktrees(self):
        repo = self.repo()
        trees = [repo, self.worktree(repo, "one"), self.worktree(repo, "two")]
        self.assertEqual(len({project.find(tree).id for tree in trees}), 1)
        s = self.open_store(repo)
        s.create(settings())
        names = ["n%02d" % number for number in range(30)]
        done = self.workers(WRITER, [(trees[number % 3], [names[number]]) for number in range(30)])
        self.assertEqual(sorted(done), names)
        record = s.all("notes/")
        self.assertEqual(len(record), 30)
        for name in names:
            self.assertEqual(record["notes/%s.json" % name]["text"], name)

    def test_twelve_processes_change_twelve_fields_of_one_item(self):
        repo = self.repo()
        s = self.open_store(repo)
        s.create(settings())
        item = {"id": "p1", "name": "One", "lane": "core", "order": 1, "after": [], "goal": "",
                "state": "idea", "steps": [], "tickets": [], "branches": [], "plan": None,
                "bug": None, "note": "", "at": "2026-01-01T00:00:00+00:00", "by": "tester"}
        s.change(lambda read: ({"parts/p1.json": item}, None), "part p1")
        fields = ["f%02d" % number for number in range(12)]
        done = self.workers(FIELD, [(repo, [field]) for field in fields])
        self.assertEqual(sorted(done), fields)
        saved = s.read("parts/p1.json")
        for field in fields:
            self.assertEqual(saved[field], "set by " + field)
        self.assertEqual(saved["name"], "One")
        self.assertEqual(saved["at"], "2026-01-01T00:00:00+00:00")

    def test_first_write_from_a_fresh_clone_continues_the_remote(self):
        repo = self.repo()
        s = self.open_store(repo)
        s.create(settings())
        s.change(lambda read: ({"notes/a.json": note("a")}, None), "note a")
        self.assertEqual(s.exchange(), "pushed")
        clone = self.clone(repo, "fresh")
        found = project.find(clone)
        s2 = store.Store(found)
        self.assertEqual(project.git(found, "rev-parse", "--verify", "--quiet", "refs/heads/board", check=False), "")
        self.assertEqual(s2.branch(), "board")
        self.assertEqual(s2.head(), s.head())
        self.assertEqual(sorted(s2.all()), ["board.json", "notes/a.json"])
        s2.change(lambda read: ({"notes/b.json": note("b")}, None), "note b")
        roots = self._git(clone, "rev-list", "--max-parents=0", "refs/heads/board").split()
        self.assertEqual(len(roots), 1)
        self.assertEqual(self._git(clone, "rev-list", "--max-parents=0", "refs/remotes/origin/board").split(), roots)
        self.assertEqual([row["subject"] for row in s2.log(10)],
                         ["note b", "note a", "board: first record"])
        self.assertEqual(sorted(s2.all("notes/")), ["notes/a.json", "notes/b.json"])

    def test_a_foreign_board_branch_is_left_alone(self):
        repo = self.repo()
        tree = self._git(repo, "rev-parse", "HEAD^{tree}").strip()
        foreign = self._git(repo, "commit-tree", tree, "-m", "somebody else's board").strip()
        self._git(repo, "update-ref", "refs/heads/board", foreign)
        s = self.open_store(repo)
        self.assertIsNone(s.branch())
        self.assertEqual(s.create(settings()), "project-board")
        self.assertEqual(s.branch(), "project-board")
        s.change(lambda read: ({"notes/n1.json": note("n1")}, None), "note n1")
        self.assertEqual(self._git(repo, "rev-parse", "refs/heads/board").strip(), foreign)
        self.assertEqual(s.exchange(), "pushed")
        self.assertEqual(self._git(repo, "rev-parse", "refs/heads/board").strip(), foreign)
        self.assertEqual(self._git(self.remote_of(repo), "for-each-ref", "--format=%(refname)", "refs/heads"),
                         "refs/heads/main\nrefs/heads/project-board\n")
        self.assertEqual(sorted(s.all()), ["board.json", "notes/n1.json"])

    @unittest.skipIf(os.geteuid() == 0, "root writes into a read-only folder")
    def test_writable_is_false_when_the_objects_folder_is_read_only(self):
        found = project.find(self.repo())
        s = store.Store(found)
        self.assertTrue(s.writable())
        os.chmod(os.path.join(found.common, "objects"), 0o500)
        self.assertFalse(s.writable())

    def test_writable_follows_the_objects_folder(self):
        found = project.find(self.repo())
        s = store.Store(found)
        self.assertTrue(s.writable())
        with mock.patch.object(store.os, "access", side_effect=lambda path, mode: not str(path).endswith("objects")):
            self.assertFalse(s.writable())
        with mock.patch.object(store.os, "access", side_effect=lambda path, mode: str(path).endswith("objects")):
            self.assertFalse(s.writable())
        self.assertTrue(s.writable())


if __name__ == "__main__":
    unittest.main()
