"""Tests for engine.store_merge: exchange, merge and push."""
import os
import shutil
import sys
import threading
import time
import unittest

from tests.base import fake
from tests.test_store import StoreCase, note, settings, untouched

from engine import project, store


def part(ident, at="2026-01-01T00:00:00+00:00"):
    return {"id": ident, "name": ident.title(), "lane": "core", "order": 1, "after": [], "goal": "",
            "state": "idea", "steps": [], "tickets": [], "branches": [], "plan": None, "bug": None,
            "note": "", "at": at, "by": "tester"}


class ExchangeCase(StoreCase):
    def setUp(self):
        super().setUp()
        self.origin = self.repo()
        self.remote = self.remote_of(self.origin)

    def seed(self, *files):
        """A record on the remote that every clone starts from."""
        s = self.open_store(self.origin)
        s.create(settings())
        for path, value in files:
            s.change(lambda read, path=path, value=value: ({path: value}, None), "seed " + path)
        self.assertEqual(s.exchange(), "pushed")
        return s

    def two_clones(self):
        """Two clones of the bare remote, so that both push to the same place."""
        return self.clone(self.remote, "a"), self.clone(self.remote, "b")

    def notes(self, letter, count):
        for number in range(count):
            name = "%s%02d" % (letter, number)
            yield {"notes/%s.json" % name: note(name)}, "note " + name

    def set_field(self, s, path, field, value, at):
        def write(read):
            item = dict(read(path))
            item[field] = value
            item["at"] = at
            return ({path: item}, None)
        s.change(write, "set %s of %s" % (field, path))

    def at_once(self, *stores):
        start = time.time() + 0.3
        results, errors = [None] * len(stores), []

        def run(index, s):
            try:
                while time.time() < start:
                    time.sleep(0.005)
                results[index] = s.exchange()
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=run, args=(index, s)) for index, s in enumerate(stores)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(90)
        if errors:
            raise errors[0]
        return results

    def settle(self, *stores):
        results = []
        for _ in range(6):
            results = [s.exchange() for s in stores]
            if all(result == "same" for result in results):
                break
        return results


class ExchangeTest(ExchangeCase):
    def test_two_clones_exchange_ten_changes_each_at_once(self):
        self.seed()
        a, b = self.two_clones()
        sa, sb = self.open_store(a), self.open_store(b)
        for changes, message in self.notes("a", 10):
            sa.change(lambda read, changes=changes: (changes, None), message)
        for changes, message in self.notes("b", 10):
            sb.change(lambda read, changes=changes: (changes, None), message)
        results = self.at_once(sa, sb)
        self.assertTrue(all(result in ("pushed", "same") for result in results), results)
        self.settle(sa, sb)
        expected = sorted(["notes/a%02d.json" % number for number in range(10)]
                          + ["notes/b%02d.json" % number for number in range(10)])
        self.assertEqual(sorted(sa.all("notes/")), expected)
        self.assertEqual(sorted(sb.all("notes/")), expected)
        fresh = store.Store(project.find(self.clone(self.remote, "check")))
        self.assertEqual(sorted(fresh.all("notes/")), expected)

    def test_a_clone_that_worked_offline_catches_up(self):
        self.seed()
        a, b = self.two_clones()
        sa, sb = self.open_store(a), self.open_store(b)
        for changes, message in self.notes("a", 5):
            sa.change(lambda read, changes=changes: (changes, None), message)
        for changes, message in self.notes("b", 5):
            sb.change(lambda read, changes=changes: (changes, None), message)
        self.assertEqual(sb.exchange(), "pushed")
        self.assertEqual(sa.exchange(), "pushed")
        self.assertEqual(sb.exchange(), "same")
        self.assertEqual(len(sa.all("notes/")), 10)
        self.assertEqual(len(sb.all("notes/")), 10)

    def test_different_fields_of_one_item_both_stay(self):
        self.seed(("parts/p1.json", part("p1")))
        a, b = self.two_clones()
        sa, sb = self.open_store(a), self.open_store(b)
        self.set_field(sa, "parts/p1.json", "goal", "ship it", "2026-01-01T10:00:00+00:00")
        self.set_field(sb, "parts/p1.json", "note", "watch the queue", "2026-01-02T10:00:00+00:00")
        self.assertEqual(sa.exchange(), "pushed")
        self.assertEqual(sb.exchange(), "pushed")
        self.settle(sa, sb)
        for s in (sa, sb):
            item = s.read("parts/p1.json")
            self.assertEqual(item["goal"], "ship it")
            self.assertEqual(item["note"], "watch the queue")
            self.assertEqual(item["name"], "P1")
            self.assertEqual(item["at"], "2026-01-02T10:00:00+00:00")

    def test_the_same_field_goes_to_the_later_record(self):
        self.seed(("parts/p1.json", part("p1")), ("parts/p2.json", part("p2")))
        a, b = self.two_clones()
        sa, sb = self.open_store(a), self.open_store(b)
        self.set_field(sa, "parts/p1.json", "note", "from a", "2026-01-01T10:00:00+00:00")
        self.set_field(sb, "parts/p1.json", "note", "from b", "2026-01-02T10:00:00+00:00")
        self.set_field(sa, "parts/p2.json", "note", "from a", "2026-01-03T10:00:00+00:00")
        self.set_field(sb, "parts/p2.json", "note", "from b", "2026-01-01T10:00:00+00:00")
        self.assertEqual(sa.exchange(), "pushed")
        self.assertEqual(sb.exchange(), "pushed")
        self.settle(sa, sb)
        for s in (sa, sb):
            self.assertEqual(s.read("parts/p1.json")["note"], "from b")
            self.assertEqual(s.read("parts/p2.json")["note"], "from a")

    def test_two_records_created_without_knowing_each_other_are_merged(self):
        a, b = self.two_clones()
        sa, sb = self.open_store(a), self.open_store(b)
        self.assertIsNone(sa.branch())
        self.assertIsNone(sb.branch())
        self.assertEqual(sa.create(settings(name="from a")), "board")
        sa.change(lambda read: ({"notes/a.json": note("a")}, None), "note a")
        self.assertEqual(sb.create(settings(name="from b")), "board")
        sb.change(lambda read: ({"notes/b.json": note("b")}, None), "note b")
        self.assertEqual(sa.exchange(), "pushed")
        self.assertEqual(sb.exchange(), "pushed")
        self.settle(sa, sb)
        for s in (sa, sb):
            self.assertEqual(s.read("board.json"), settings(name="from a"))
            self.assertEqual(sorted(s.all("notes/")), ["notes/a.json", "notes/b.json"])
        fresh = store.Store(project.find(self.clone(self.remote, "check")))
        self.assertEqual(fresh.read("board.json"), settings(name="from a"))
        self.assertEqual(sorted(fresh.all("notes/")), ["notes/a.json", "notes/b.json"])

    def test_a_foreign_board_branch_on_the_remote_is_left_alone(self):
        tree = self._git(self.origin, "rev-parse", "HEAD^{tree}").strip()
        foreign = self._git(self.origin, "commit-tree", tree, "-m", "somebody else's board").strip()
        self._git(self.origin, "update-ref", "refs/heads/board", foreign)
        self._git(self.origin, "push", "-q", "origin", "refs/heads/board:refs/heads/board")
        clone = self.clone(self.remote, "fresh")
        s = self.open_store(clone)
        self.assertIsNone(s.branch())
        self.assertEqual(s.create(settings()), "project-board")
        self.assertEqual(s.branch(), "project-board")
        self.assertEqual(s.exchange(), "pushed")
        self.assertEqual(self._git(self.remote, "rev-parse", "refs/heads/board").strip(), foreign)
        self.assertEqual(self._git(clone, "rev-parse", "refs/remotes/origin/board").strip(), foreign)
        self.assertEqual(sorted(s.all()), ["board.json"])

    def test_exchange_leaves_the_repository_alone(self):
        self.seed(("notes/seed.json", note("seed")))
        a, b = self.two_clones()
        sa, sb = self.open_store(a), self.open_store(b)
        side = self.worktree(b, "side")
        sa.change(lambda read: ({"notes/a.json": note("a")}, None), "note a")
        sb.change(lambda read: ({"notes/b.json": note("b")}, None), "note b")
        before = (untouched(self, a), untouched(self, b), untouched(self, side))
        self.assertEqual(sa.exchange(), "pushed")
        self.assertEqual(sb.exchange(), "pushed")
        self.settle(sa, sb)
        self.assertEqual((untouched(self, a), untouched(self, b), untouched(self, side)), before)
        self.assertEqual(len(sa.all("notes/")), 3)
        self.assertEqual(len(sb.all("notes/")), 3)

    def test_no_call_touches_the_working_folder_index_head_or_remote_refs(self):
        s = self.open_store(self.origin)
        s.create(settings())
        s.change(lambda read: ({"notes/n1.json": note("n1")}, None), "note n1")
        side = self.worktree(self.origin, "side")
        before, before_side = untouched(self, self.origin), untouched(self, side)
        s.read("board.json")
        s.all()
        s.log(5)
        s.at("2030-01-01T00:00:00+00:00")
        s.create(settings())
        s.change(lambda read: ({"notes/n2.json": note("n2")}, None), "note n2")
        self.assertEqual(s.exchange(), "pushed")
        self.assertEqual(s.exchange(), "same")
        self.assertEqual(untouched(self, self.origin), before)
        self.assertEqual(untouched(self, side), before_side)
        self.assertEqual(sorted(s.all("notes/")), ["notes/n1.json", "notes/n2.json"])

    def test_push_off_no_remote_and_public_stay_local(self):
        s = self.open_store(self.origin)
        s.create(settings(push=False))
        result = s.exchange()
        self.assertTrue(result.startswith("local only"), result)
        self.assertEqual(self._git(self.remote, "for-each-ref", "--format=%(refname)", "refs/heads/board"), "")

        solo = self.repo(remote=False)
        s2 = self.open_store(solo)
        s2.create(settings())
        self.assertTrue(s2.exchange().startswith("local only"))

        public = self.repo()
        s3 = self.open_store(public, public=True)
        s3.create(settings())
        self.assertTrue(s3.exchange().startswith("local only"))
        self.assertEqual(self._git(self.remote_of(public), "for-each-ref", "--format=%(refname)", "refs/heads/board"), "")

        unknown = self.repo()
        s4 = store.Store(project.find(unknown))
        s4.create(settings())
        self.assertTrue(s4.exchange().startswith("local only"))

        gone = self.repo()
        s5 = self.open_store(gone)
        s5.create(settings())
        self._git(gone, "remote", "set-url", "origin", os.path.join(self.root, "nowhere.git"))
        result = s5.exchange()
        self.assertTrue(result.startswith("local only"), result)
        self.assertEqual(sorted(s5.all()), ["board.json"])

    def test_the_push_address_never_shows_in_the_arguments(self):
        repo = self.repo(remote=False)
        secret = fake("tok-", "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5")
        bare = os.path.join(self.root, "remotes", secret + ".git")
        os.makedirs(os.path.dirname(bare), exist_ok=True)
        self._git(os.path.dirname(bare), "init", "-q", "--bare", bare)
        self._git(repo, "remote", "add", "origin", bare)
        s = self.open_store(repo)
        s.create(settings())
        log = os.path.join(self.root, "argv.log")
        real = shutil.which("git")
        shim_dir = os.path.join(self.root, "shim")
        os.makedirs(shim_dir)
        shim = os.path.join(shim_dir, "git")
        with open(shim, "w", encoding="utf-8") as handle:
            handle.write("#!%s\nimport os, sys\n"
                         "with open(%r, 'a') as out:\n"
                         "    out.write('\\0'.join(sys.argv[1:]) + '\\n')\n"
                         "os.execv(%r, ['git'] + sys.argv[1:])\n" % (sys.executable, log, real))
        os.chmod(shim, 0o755)
        os.environ["PATH"] = shim_dir + os.pathsep + os.environ["PATH"]
        self.assertEqual(s.exchange(), "pushed")
        with open(log, "r", encoding="utf-8") as handle:
            calls = handle.read()
        self.assertIn("push", calls)
        self.assertIn("project-board-push", calls)
        self.assertNotIn(secret, calls)
        self.assertNotIn(bare, calls)
        self.assertEqual(self._git(bare, "for-each-ref", "--format=%(refname)", "refs/heads/board").strip(),
                         "refs/heads/board")


if __name__ == "__main__":
    unittest.main()
