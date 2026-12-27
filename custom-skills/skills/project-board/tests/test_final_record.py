"""One record only, and a broken remote that stops nothing: setup against a remote, the fetch, the timer's refresh."""
import datetime, os
from unittest import mock

from tests.base import BoardTest
from tests.joined_base import read_assign
from engine import cli, fetching, project, setup, store as store_mod, store_merge, sync, sync_inbox

CANNOT = "needs you: the remote cannot be reached; a second record would appear"


def moment(seconds):
    now = datetime.datetime.now().astimezone().replace(microsecond=0)
    return (now + datetime.timedelta(seconds=seconds)).isoformat()


class OneRecordTest(BoardTest):
    def first(self):
        """A project whose record, with one note, is on the remote."""
        repo = self.repo()
        self.bare = self._git(repo, "remote", "get-url", "origin").strip()
        early = os.path.join(self.root, "early")  # cloned before the record exists: no origin/board here
        self._git(self.root, "clone", "-q", self.bare, early)
        found = project.find(repo)
        project.register(found, "tester")
        project.allow(found, None)
        store = store_mod.Store(found)
        store.create({"name": "demo", "mainRef": "main", "push": True})
        store.change(lambda read: ({"notes/first-note.json": {"text": "first"}}, None), "note")
        self.assertEqual(store.exchange(), "pushed")
        return early

    def assert_one_record(self, clone):
        for path in (clone, self.bare):
            roots = self._git(path, "rev-list", "--max-parents=0", "refs/heads/board").split()
            self.assertEqual(len(roots), 1, path)
        self.assertIn("notes/first-note.json", store_mod.Store(project.find(clone)).all())

    def setup_clone(self, clone):
        with mock.patch.object(setup, "_first_refresh", return_value=[]):
            return setup.run(clone)

    def test_a_clone_without_the_record_fetches_and_adopts_it(self):
        clone = self.first()
        self.assertIn("already there: the board branch", self.setup_clone(clone))
        self.assert_one_record(clone)

    def test_two_push_addresses_still_read_the_remote(self):
        clone = self.first()
        for url in (self.bare, os.path.join(self.root, "other.git")):
            self._git(clone, "config", "--add", "remote.origin.pushurl", url)
        self.assertIn("already there: the board branch", self.setup_clone(clone))
        self.assert_one_record(clone)

    def test_a_remote_out_of_reach_makes_no_record(self):
        clone = self.first()
        self._git(clone, "remote", "set-url", "origin", os.path.join(self.root, "gone.git"))
        self.assertEqual(self.setup_clone(clone), [CANNOT])
        self.assertIsNone(store_mod.Store(project.find(clone)).branch())


class BrokenRemoteTest(BoardTest):
    def broken(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        store_mod.Store(found).create({"name": "demo", "mainRef": "main"})
        self._git(repo, "remote", "set-url", "origin", os.path.join(self.root, "gone.git"))
        return found

    def test_a_failed_fetch_still_renders_the_page(self):
        found = self.broken()
        result = sync.sync(found, "tester")
        self.assertTrue(result.get("ok"), result)
        self.assertTrue(os.path.isfile(os.path.join(found.site_dir, "data", "meta.js")))

    def test_the_fetch_is_tried_again_long_after_the_wait_ended(self):
        found = self.broken()
        fetching.run(found, {}, 90)
        state = project.read_json(fetching.state_path(found))
        project.write_json(fetching.state_path(found), dict(state, next=moment(-600)))
        fetching.run(found, {}, 90)
        self.assertEqual(project.read_json(fetching.state_path(found))["failures"], 2)
        project.write_json(fetching.state_path(found), dict(state, next=moment(10 * 86400)))  # the clock jumped
        fetching.run(found, {}, 90)
        self.assertEqual(project.read_json(fetching.state_path(found))["failures"], 2)

    def test_a_failed_and_a_cut_off_fetch_leave_the_files_of_git_alone(self):
        found = self.broken()
        left = os.path.join(found.common, "objects", "pack", "tmp_pack_left")
        os.makedirs(os.path.dirname(left), exist_ok=True)
        real = fetching._start
        for command, seconds in (("exit 1", 90), ("sleep 30", 0.3)):
            with self.subTest(command=command):
                def start(*args):
                    with open(left, "w") as handle:
                        handle.write("x")
                    return real(*args)
                self._git(found.repo, "config", "core.sshCommand", command + " #")
                self._git(found.repo, "remote", "set-url", "origin", "git@example.invalid:a/b.git")
                project.write_json(fetching.state_path(found), {})
                with mock.patch.object(fetching, "_start", side_effect=start):
                    fetching.run(found, {}, seconds)
                self.assertTrue(os.path.exists(left))

    def test_sync_all_records_the_tick_of_the_timer(self):
        found = self.broken()
        results = sync.sync_all()
        self.assertTrue(results[0]["id"] == found.id, results)
        data = project.read_json(os.path.join(found.state_dir, "sync.json"))
        self.assertIsNotNone(data.get("lastTimer"), data)

    def test_a_failed_refresh_of_the_timer_exits_1(self):
        found = self.broken()
        with mock.patch.object(sync, "sync", return_value={"ok": False}), mock.patch.object(os, "getcwd", return_value=found.repo):
            self.assertEqual(cli.main(["sync", "--timer"]), 1)

    def test_the_exchange_leaves_time_for_the_page(self):
        found = self.broken()
        for ok, most in ((True, sync.PROJECT_TIME * 0.75), (False, 10)):
            answer = {"ok": ok, "note": "", "at": project.now()}
            with mock.patch.object(fetching, "run", return_value=answer), \
                    mock.patch.object(store_mod.Store, "exchange", return_value="same") as exchange:
                sync.sync(found, "tester")
            self.assertLessEqual(exchange.call_args.kwargs["timeout"], most, ok)
            self.assertGreater(exchange.call_args.kwargs["timeout"], most - 15 if ok else 0, ok)


class RemoteGoneTest(BoardTest):
    def test_gone_for_five_hours_local_facts_stay_fresh_and_one_risk_shows(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        project.allow(found, None)
        store_mod.Store(found).create({"name": "demo", "mainRef": "main"})
        tree = self.worktree(repo, "feat/old")
        self.assertTrue(sync.sync(found, "tester").get("ok"))
        self._git(repo, "remote", "set-url", "origin", os.path.join(self.root, "gone.git"))
        since = moment(-5 * 3600)
        project.write_json(fetching.state_path(found), {"failures": 4, "since": since, "next": moment(3600), "at": since})
        state = os.path.join(found.state_dir, "sync.json")
        data = project.read_json(state)
        data["exchange"] = {"at": since, "result": "same", "okAt": since}
        project.write_json(state, data)
        path = os.path.join(found.state_dir, "sources", "git.json")
        project.write_json(path, dict(project.read_json(path), at=moment(-180)))  # due again after 120 s
        self._git(repo, "branch", "feat/new")
        with open(os.path.join(tree, "new-file.txt"), "w") as handle:
            handle.write("changed")
        self.assertTrue(sync.sync(found, "tester").get("ok"))
        facts = project.read_json(path)["facts"]
        self.assertIn("feat/new", {row["name"] for row in facts["branches"]})
        self.assertEqual([row["dirty"] for row in facts["worktrees"] if row["branch"] == "feat/old"], [True])
        page = os.path.join(found.site_dir, "data")
        risks = read_assign(os.path.join(page, "risks.js"), "risks")
        self.assertEqual([row["what"] for row in risks], ["Branches on the remote could not be read since %s." % since])
        sources = read_assign(os.path.join(page, "meta.js"), "meta")["sources"]
        self.assertEqual([row["name"] for row in sources if row["missing"]], ["remote"])

    def test_the_first_refresh_gives_a_hung_remote_less_time_and_counts_it_as_a_failure(self):
        self.assertEqual(fetching.FIRST_FETCH_SECONDS, 20)
        repo = self.repo()
        found = project.find(repo)
        self._git(repo, "config", "core.sshCommand", "sleep 30 #")
        self._git(repo, "remote", "set-url", "origin", "git@example.invalid:a/b.git")
        with mock.patch.object(fetching, "FIRST_FETCH_SECONDS", 0.3):
            result = fetching.run(found, {}, 60)
        self.assertFalse(result["ok"], result)
        self.assertEqual(project.read_json(fetching.state_path(found))["failures"], 1)


class SavedItemWaitTest(BoardTest):
    def test_a_saved_item_waits_only_within_the_slow_window(self):
        tries = {"k": {"n": 1, "next": moment(120)}}  # a normal retry wait: still due later, not now
        self.assertFalse(sync_inbox._due(tries, "k"))
        tries["k"]["next"] = moment(86400)  # the clock jumped
        self.assertTrue(sync_inbox._due(tries, "k"))
        tries["k"]["next"] = moment(-5)
        self.assertTrue(sync_inbox._due(tries, "k"))
        del tries["k"]["next"]
        self.assertTrue(sync_inbox._due(tries, "k"))


class LockedRefTest(BoardTest):
    def test_a_lock_file_is_named_by_the_exchange(self):
        repo = self.repo()
        found = project.find(repo)
        store = store_mod.Store(found)
        store.create({"name": "demo", "mainRef": "main"})
        old = self._git(repo, "rev-parse", "board").strip()
        store.change(lambda read: ({"notes/later-note.json": {"text": "later"}}, None), "note")
        self._git(repo, "push", "-q", "origin", "board")
        self._git(repo, "update-ref", "refs/heads/board", old)  # the remote is ahead: a fast-forward is due
        with open(os.path.join(found.common, "refs", "heads", "board.lock"), "w") as handle:
            handle.write("")
        with mock.patch.object(store_merge, "LOCK_WAIT", 0.1):
            self.assertIn("is locked by", store.exchange())
