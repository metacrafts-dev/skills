"""Final git fixes: one push address, fetch as its own step, clock ages, record blob cap, per-worktree filters."""
import datetime
import hashlib
import os
import shutil
import subprocess
import sys
import time
from unittest import mock

from tests.base import BoardTest

from engine import clock, fetching, gitrun, project, store as store_mod, store_tree, sync_guard
from engine.adapters import git as git_adapter, github as gh, git_trees


def settings(name="demo", **extra):
    data = {"projectBoard": 1, "name": name, "mainRef": "main", "readRefs": [], "denyPaths": [],
            "adapters": {}, "lanes": [{"id": "core", "name": "Core", "serial": True}],
            "limits": {"recordBehindMinutes": 60, "questionHours": 24, "silentMinutes": 20}, "push": True}
    data.update(extra)
    return data


def note(ident, at="2026-01-01T00:00:00+00:00"):
    return {"id": ident, "kind": "note", "text": ident, "at": at, "by": "tester", "done": None}


def iso(**delta):
    moment = datetime.datetime.now().astimezone() + datetime.timedelta(**delta)
    return moment.replace(microsecond=0).isoformat(timespec="seconds")


def bare(test, name):
    path = os.path.join(test.root, "remotes", name + ".git")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    test._git(os.path.dirname(path), "init", "-q", "--bare", path)
    test._git(path, "symbolic-ref", "HEAD", "refs/heads/main")
    return path


def git_argv_log(test):
    """A git shim in front of PATH that logs every argument list and then runs the real git."""
    log = os.path.join(test.root, "argv.log")
    real = shutil.which("git")
    shim_dir = os.path.join(test.root, "shim")
    os.makedirs(shim_dir, exist_ok=True)
    shim = os.path.join(shim_dir, "git")
    with open(shim, "w", encoding="utf-8") as handle:
        handle.write("#!%s\nimport os, sys\n"
                     "with open(%r, 'a') as out:\n"
                     "    out.write('\\0'.join(sys.argv[1:]) + '\\n')\n"
                     "os.execv(%r, ['git'] + sys.argv[1:])\n" % (sys.executable, log, real))
    os.chmod(shim, 0o755)
    old = os.environ.get("PATH")
    os.environ["PATH"] = shim_dir + os.pathsep + os.environ.get("PATH", "")

    def restore():
        if old is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = old

    return log, restore


def argv_lines(log):
    with open(log, "r", encoding="utf-8") as handle:
        return [line.split("\0") for line in handle.read().splitlines()]


class PushAddressTest(BoardTest):
    """Point 3: one function gives THE push address; more than one = no push; GitHub is asked about it."""

    def test_get_url_all_gives_one_address_or_none_with_a_reason(self):
        repo = self.repo()
        found = project.find(repo)
        first = self._git(repo, "remote", "get-url", "--push", "origin").strip()
        address, why = sync_guard.push_address(found)
        self.assertEqual((address, why), (first, ""))
        self.assertEqual(sync_guard.push_url(found), first)
        self.assertEqual(sync_guard.address_hash(found), hashlib.sha256(first.encode()).hexdigest())
        second = bare(self, "second")
        self._git(repo, "remote", "set-url", "--push", "--add", "origin", first)
        self._git(repo, "remote", "set-url", "--push", "--add", "origin", second)
        lines = self._git(repo, "remote", "get-url", "--push", "--all", "origin").strip().splitlines()
        self.assertEqual(len(lines), 2)
        address, why = sync_guard.push_address(found)
        self.assertIsNone(address)
        self.assertEqual(why, "the remote has more than one push address")
        self.assertIsNone(sync_guard.push_url(found))
        self.assertIsNone(sync_guard.address_hash(found))

    def test_more_than_one_address_means_no_push_anywhere(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        store = store_mod.Store(found)
        store.create(settings())
        first = bare(self, "first")
        second = bare(self, "second")
        self._git(repo, "remote", "set-url", "--push", "origin", first)
        self._git(repo, "remote", "set-url", "--push", "--add", "origin", second)
        result = store.exchange()
        self.assertEqual(result, "local only: the remote has more than one push address", result)
        for remote in (first, second):
            self.assertEqual(self._git(remote, "for-each-ref", "--format=%(refname)", "refs/heads/board").strip(), "")
        self.assertEqual(project.may_push(found), (False, "the remote has more than one push address"))

    def test_one_insteadof_rule_gives_the_address_it_points_to(self):
        repo = self.repo()
        found = project.find(repo)
        origin = self._git(repo, "remote", "get-url", "origin").strip()
        other = bare(self, "instead")
        self._git(repo, "config", "url.%s.insteadOf" % other, origin)
        self.assertEqual(sync_guard.push_address(found), (other, ""))

    def test_a_second_rule_that_would_rewrite_the_address_again_is_refused(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        store = store_mod.Store(found)
        store.create(settings())
        first = bare(self, "rewrite-first")
        second = bare(self, "rewrite-second")
        origin = self._git(repo, "remote", "get-url", "origin").strip()
        self._git(repo, "config", "url.%s.insteadOf" % first, origin)
        self._git(repo, "config", "url.%s.insteadOf" % second, first)
        self.assertEqual(sync_guard.push_address(found), (None, sync_guard.REWRITTEN))
        self.assertIsNone(sync_guard.address_hash(found))
        self.assertEqual(sync_guard.may_push(found), (False, sync_guard.REWRITTEN))
        self.assertEqual(store.exchange(), "local only: " + sync_guard.REWRITTEN)
        for remote in (first, second):
            self.assertEqual(self._git(remote, "for-each-ref", "--format=%(refname)", "refs/heads/board").strip(), "")

    def test_an_insteadof_rule_with_an_empty_value_is_refused_and_pushes_nowhere(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        store = store_mod.Store(found)
        store.create(settings())
        origin = self._git(repo, "remote", "get-url", "origin").strip()
        second = bare(self, "empty-second")
        self._git(repo, "config", "url.%s.insteadOf" % second, "")
        shown = self._git(repo, "remote", "get-url", "--push", "--all", "origin").strip()
        # this git applies the empty rule once here; a git that skips it shows the origin: the guard refuses both ways
        self.assertIn(shown, (origin, second + origin))
        self.assertEqual(sync_guard.push_address(found), (None, sync_guard.REWRITTEN))
        self.assertTrue(store.exchange().startswith("local only: "))
        self.assertEqual(self._git(second, "for-each-ref", "--format=%(refname)", "refs/heads/board").strip(), "")

    def test_a_second_pushinsteadof_rule_is_refused_too(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        store = store_mod.Store(found)
        store.create(settings())
        first = bare(self, "pushfirst")
        second = bare(self, "pushsecond")
        origin = self._git(repo, "remote", "get-url", "origin").strip()
        self._git(repo, "config", "url.%s.insteadOf" % first, origin)
        self._git(repo, "config", "url.%s.pushInsteadOf" % second, first)
        self.assertEqual(sync_guard.push_address(found), (None, sync_guard.REWRITTEN))
        self.assertEqual(store.exchange(), "local only: " + sync_guard.REWRITTEN)
        for remote in (first, second):
            self.assertEqual(self._git(remote, "for-each-ref", "--format=%(refname)", "refs/heads/board").strip(), "")

    def test_github_is_asked_about_exactly_the_push_address(self):
        repo = self.repo(remote=True)
        fetch = bare(self, "fetchside")
        push = bare(self, "pushside")
        self._git(repo, "remote", "set-url", "origin", fetch)
        self._git(repo, "remote", "set-url", "--push", "origin", "https://github.com/owner/pushdemo.git")
        found = project.find(repo)
        self.assertTrue(gh.detect(found, {}))
        seen = []

        def run(program, args, input=None, timeout=20):
            seen.append(list(args))
            return "{}"

        with mock.patch.object(project, "run", side_effect=run):
            with self.assertRaises(RuntimeError):
                gh.collect(found, {}, None)
        variables = " ".join(arg for arg in seen[0] if arg.startswith(("owner=", "name=")))
        self.assertIn("owner=owner", variables)
        self.assertIn("name=pushdemo", variables)
        self.assertNotIn("fetchside", variables)

    def test_the_push_goes_to_exactly_that_string_through_the_environment_remote(self):
        repo = self.repo(remote=False)
        fetch = bare(self, "fetchside")
        push = bare(self, "pushside")
        self._git(repo, "remote", "add", "origin", fetch)
        self._git(repo, "remote", "set-url", "--push", "origin", push)
        found = project.find(repo)
        project.register(found, "tester")
        project.allow(found, None)  # a local address is pushed to only with `board allow --push`
        store = store_mod.Store(found)
        store.create(settings())
        store.change(lambda read: ({"notes/n1.json": note("n1")}, None), "note n1")
        log, restore = git_argv_log(self)
        try:
            self.assertEqual(store.exchange(), "pushed")
        finally:
            restore()
        self.assertEqual(self._git(push, "rev-parse", "--verify", "refs/heads/board").strip(),
                         store.head())
        self.assertEqual(self._git(fetch, "for-each-ref", "--format=%(refname)", "refs/heads/board").strip(), "")
        calls = [line for line in argv_lines(log) if line and "push" in line and "project-board-push" in line]
        self.assertEqual(len(calls), 1, calls)
        self.assertIn("project-board-push", calls[0])
        self.assertNotIn(push, " ".join(calls[0]))


class RecordBlobTest(BoardTest):
    """Point 6 (half): record blobs over 256 KB are not read; parse failures count as unreadable."""

    def test_a_record_blob_over_256kb_is_not_read_but_noted(self):
        repo = self.repo(remote=False)
        found = project.find(repo)
        store = store_mod.Store(found)
        store.create(settings())
        big = "x" * (store_tree.MAX_BLOB + 64)
        store.change(lambda read: ({"notes/big.json": {"id": "big", "kind": "note", "text": big,
                                                       "at": "2026-01-01T00:00:00+00:00", "by": "tester", "done": None},
                                    "notes/small.json": note("n1")}, None), "two notes")
        sent = []
        real = store._ok

        def spy(args, input=None, **kwargs):
            sent.append((list(args), input))
            return real(args, input=input, **kwargs)

        with mock.patch.object(store, "_ok", side_effect=spy):
            record = store.all()
        self.assertNotIn("notes/big.json", record)
        self.assertIn("notes/small.json", record)
        self.assertEqual(set(getattr(store, "too_large", set())), {"notes/big.json"})
        big_oid = self._git(repo, "rev-parse", "%s:notes/big.json" % store.head()).strip()
        small_oid = self._git(repo, "rev-parse", "%s:notes/small.json" % store.head()).strip()
        batch = [(args, data) for args, data in sent if args[:2] == ["cat-file", "--batch"]]
        check = [(args, data) for args, data in sent if args[:2] == ["cat-file", "--batch-check"]]
        self.assertTrue(batch and check)
        asked_for = " ".join((data or b"").decode("ascii", "replace") for _args, data in batch)
        measured = " ".join((data or b"").decode("ascii", "replace") for _args, data in check)
        self.assertNotIn(big_oid, asked_for)  # the contents of the big blob were never asked for
        self.assertIn(big_oid, measured)  # only its size
        self.assertIn(small_oid, asked_for)
        self.assertIsNone(store.read("notes/big.json"))
        self.assertEqual(store.read("notes/small.json")["id"], "n1")

    def test_deep_nesting_and_memory_failures_count_as_unreadable(self):
        deep = b"[" * 50000 + b"]" * 50000
        self.assertIsNone(store_tree.load(deep))
        with mock.patch.object(store_tree.json, "loads", side_effect=MemoryError("too big")):
            self.assertIsNone(store_tree.load(b'{"a": 1}'))
        with mock.patch.object(store_tree.json, "loads", side_effect=RecursionError("deep")):
            self.assertIsNone(store_tree.load(b'{"a": 1}'))
        self.assertEqual(store_tree.load(b'{"a": 1}'), {"a": 1})


def write_file(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class WorktreeFiltersTest(BoardTest):
    """Point 12 (half): per-worktree filter settings are asked per worktree; a failed question or status is never clean."""

    def _worktree_config_repo(self):
        repo = self.repo()
        self._git(repo, "config", "extensions.worktreeConfig", "true")
        wt = self.worktree(repo, "feat")
        self._git(wt, "config", "--worktree", "filter.wt.clean", "cat")  # creates config.worktree
        return repo, wt

    def test_worktree_scoped_filters_do_not_run_and_are_isolated(self):
        repo, wt = self._worktree_config_repo()
        marker = os.path.join(self.root, "filter-ran")
        self._git(wt, "config", "--worktree", "filter.wt.clean", "touch '%s'" % marker)
        write_file(os.path.join(wt, ".gitattributes"), "README.md filter=wt\n")
        write_file(os.path.join(wt, "README.md"), "# changed\n")
        found = project.find(repo)
        rows, notes = git_trees.worktrees_with_notes(found)
        self.assertEqual(notes, [])
        by_path = {os.path.realpath(row["path"]): row for row in rows}
        self.assertTrue(by_path[os.path.realpath(wt)]["dirty"])
        self.assertFalse(by_path[os.path.realpath(repo)]["dirty"])
        self.assertFalse(os.path.exists(marker), "the worktree filter ran during status")
        # a filter name that is not safe in the worktree scope leaves the state unknown there
        self._git(wt, "config", "--worktree", "filter.bad@name.clean", "touch '%s'" % marker)
        rows, notes = git_trees.worktrees_with_notes(found)
        by_path = {os.path.realpath(row["path"]): row for row in rows}
        self.assertIsNone(by_path[os.path.realpath(wt)]["dirty"])
        self.assertFalse(os.path.exists(marker))

    def test_a_failed_per_worktree_question_is_dirty_unknown(self):
        repo, wt = self._worktree_config_repo()
        found = project.find(repo)
        with mock.patch.object(gitrun, "worktree_config", return_value=(False, [])):
            rows, notes = git_trees.worktrees_with_notes(found)
        by_path = {os.path.realpath(row["path"]): row for row in rows}
        self.assertIsNone(by_path[os.path.realpath(wt)]["dirty"])
        self.assertFalse(by_path[os.path.realpath(repo)]["dirty"])

    def test_a_failed_status_is_dirty_null_and_gives_a_note(self):
        repo, wt = self._worktree_config_repo()
        found = project.find(repo)
        real = gitrun.run_git

        def failing(cwd, args, **kwargs):
            if "status" in [str(arg) for arg in args]:
                return subprocess.CompletedProcess(args, 1, "", "fatal: bad object")
            return real(cwd, args, **kwargs)

        with mock.patch.object(gitrun, "run_git", side_effect=failing):
            rows, notes = git_trees.worktrees_with_notes(found)
            self.assertTrue(notes, notes)
            for row in rows:
                self.assertIsNone(row["dirty"])
            facts = git_adapter.collect(found, {"mainRef": "main"}, None)
        self.assertTrue("status" in facts.get("note", ""), facts.get("note"))
        self.assertTrue(all(row["dirty"] is None for row in facts["worktrees"]))
        self.assertTrue(all(row["dirty"] is None for row in facts["worktrees"]))


class FetchStepTest(BoardTest):
    """Point 2: the fetch is its own refresh step: 60 s limit, group kill, tmp sweep, backoff, --no-recurse-submodules."""

    def test_run_fetches_refs_writes_fetch_json_and_paces_itself(self):
        repo = self.repo()
        found = project.find(repo)
        remote_path = self._git(repo, "remote", "get-url", "origin").strip()
        self._git(remote_path, "branch", "side", "main")
        result = fetching.run(found, {}, 120)
        self.assertEqual(sorted(result), ["at", "note", "ok"])
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["note"], result["at"]), ("", result["at"]))
        self.assertEqual(project.read_json(fetching.json_path(found)), result)
        self.assertTrue(project.git(found, "rev-parse", "--verify", "--quiet",
                                    "refs/project-board/heads/side", check=False))
        self._git(remote_path, "branch", "side2", "main")
        again = fetching.run(found, {}, 120)
        self.assertTrue(again["ok"], again)
        self.assertFalse(project.git(found, "rev-parse", "--verify", "--quiet",
                                     "refs/project-board/heads/side2", check=False),
                         "fetched again within five minutes")

    def test_fetch_commands_carry_no_recurse_submodules_and_no_unpack_limits(self):
        repo = self.repo()
        found = project.find(repo)
        log, restore = git_argv_log(self)
        try:
            fetching.run(found, {}, 120)
        finally:
            restore()
        fetches = [line for line in argv_lines(log) if "fetch" in line]
        self.assertTrue(fetches, argv_lines(log))
        self.assertIn("--no-recurse-submodules", fetches[0])
        self.assertNotIn("transfer.unpackLimit", " ".join(fetches[0]))
        self.assertNotIn("fetch.unpackLimit", " ".join(fetches[0]))

    def test_a_failed_fetch_is_marked_and_backs_off(self):
        repo = self.repo()
        found = project.find(repo)
        self._git(repo, "remote", "set-url", "origin", os.path.join(self.root, "missing.git"))
        first = fetching.run(found, {}, 120)
        self.assertFalse(first["ok"], first)
        self.assertTrue(first["note"].startswith("Branches on the remote could not be read since "), first)
        self.assertEqual(project.read_json(fetching.json_path(found)), first)
        self.assertIn("as it was last read", git_adapter.collect(found, {"mainRef": "main"}, None)["note"])
        # the next tries wait five minutes: no fetch is started
        log, restore = git_argv_log(self)
        try:
            second = fetching.run(found, {}, 120)
        finally:
            restore()
        self.assertEqual(second, first)
        self.assertEqual([line for line in argv_lines(log) if "fetch" in line], [])
        state = project.read_json(fetching.state_path(found))
        self.assertEqual(state["failures"], 1)
        wait = clock.age(first["at"], state["next"])
        self.assertGreater(wait, 240.0, state)
        self.assertLess(wait, 340.0, state)
        # once the wait is over it tries again, and a second failure waits half an hour
        state["next"] = iso(seconds=-1)
        project.write_json(fetching.state_path(found), state)
        third = fetching.run(found, {}, 120)
        self.assertFalse(third["ok"], third)
        self.assertEqual(third["note"], first["note"], "the since time of the failure stays")
        later = project.read_json(fetching.state_path(found))
        self.assertEqual(later["failures"], 2)
        wait = clock.age(third["at"], later["next"])
        self.assertGreater(wait, 1700.0, later)
        self.assertLess(wait, 1900.0, later)

    def test_a_timed_out_fetch_is_terminated_by_its_group(self):
        repo = self.repo()
        found = project.find(repo)
        self._git(repo, "config", "protocol.ext.allow", "always")
        marker = "30.%d" % os.getpid()  # other programs on this computer sleep 30 seconds too
        self._git(repo, "remote", "set-url", "origin", "ext::sleep " + marker)
        started = time.monotonic()
        with mock.patch.object(fetching, "FETCH_SECONDS", 2):
            result = fetching.run(found, {}, 120)
        self.assertLess(time.monotonic() - started, 15.0)
        self.assertFalse(result["ok"], result)
        self.assertTrue(result["note"].startswith("Branches on the remote could not be read since "), result)
        state = project.read_json(fetching.state_path(found))
        self.assertEqual(state["failures"], 1)
        self.assertIn("did not finish", state.get("why", ""))
        alive = []
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            try:
                with open("/proc/%s/cmdline" % name, "rb") as handle:
                    if marker.encode() in handle.read():
                        alive.append(name)
            except OSError:
                continue
        self.assertEqual(alive, [], "the killed fetch left a process behind")

    def test_the_adapter_only_reads_fetch_json(self):
        repo = self.repo(remote=False)
        found = project.find(repo)
        facts = git_adapter.collect(found, {"mainRef": "main"}, None)
        self.assertNotIn("note", facts)
        project.write_json(fetching.json_path(found), {"ok": True, "note": "a note from the fetch", "at": project.now()})
        facts = git_adapter.collect(found, {"mainRef": "main"}, None)
        self.assertEqual(facts.get("note"), "a note from the fetch")
        project.write_json(fetching.json_path(found),
                           {"ok": False, "note": "Branches on the remote could not be read since X", "at": project.now()})
        facts = git_adapter.collect(found, {"mainRef": "main"}, None)  # local facts never wait for the remote
        self.assertIn("as it was last read", facts["note"])


class AddressVisibilityTest(BoardTest):
    """Point 4 (half): every visibility age goes through clock.age; a future time is not fresh."""

    def test_visibility_stale_after_thirty_minutes_and_in_the_future(self):
        from tests.test_store import settings as store_settings
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        store_mod.Store(found).create(store_settings())
        address = sync_guard.push_url(found)
        record_path = os.path.join(self.home, "projects", found.id + ".json")
        record = project.read_json(record_path)
        record["public"] = False
        record["publicFor"] = sync_guard.address_hash(found)
        record["visibilityAt"] = iso(minutes=-45)
        project.write_json(record_path, record)
        ok, why = project.may_push(found)
        self.assertFalse(ok)
        self.assertIn("could not be asked again", why)
        record = project.read_json(record_path)
        record["visibilityAt"] = iso(minutes=+5)  # the clock jumped: not fresh, never fresh
        project.write_json(record_path, record)
        ok, why = project.may_push(found)
        self.assertFalse(ok)
        self.assertIn("not checked in the last 30 minutes", why)
        record = project.read_json(record_path)
        record["visibilityAt"] = project.now()
        project.write_json(record_path, record)
        self.assertEqual(project.may_push(found), (True, ""))

    def test_clock_age_reads_unknown_future_and_normal_times(self):
        self.assertEqual(clock.age(None, project.now()), float("inf"))
        self.assertEqual(clock.age("not a time", project.now()), float("inf"))
        self.assertEqual(clock.age(iso(minutes=+5), project.now()), float("inf"))
        self.assertAlmostEqual(clock.age(iso(seconds=-90), project.now()), 90.0, delta=5)
        self.assertLessEqual(clock.age(iso(seconds=-10), project.now()), 15.0)


if __name__ == "__main__":
    import unittest
    unittest.main()
