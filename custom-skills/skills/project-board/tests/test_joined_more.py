"""The joined test, part two: many processes at once, a refresh killed in the middle, the inbox, a second clone."""
import json, os, signal, subprocess, sys
from unittest import mock
from tests.base import BOARD, SKILL_ROOT
from tests.joined_base import JoinedTest, KEYS, RAW, read_assign, stamp
from engine import VERSION, inbox, project as P, setup, store as store_mod, sync

DYING = """
import os, signal, sys
from engine import project, render, sync
real = render._write_text
def dying(path, text):
    if path.endswith("notes.js") and os.sep + "days" + os.sep not in path:
        with open(os.path.join(os.path.dirname(path), ".tmp-killed"), "w", encoding="utf-8") as handle:
            handle.write(text[:len(text) // 2])
        os.kill(os.getpid(), signal.SIGKILL)
    return real(path, text)
render._write_text = dying
sync.sync(project.find(sys.argv[1]), "dying")
"""
QUESTION = {"id": "race-question", "kind": "decision", "ask": "Which lane gets the race part?",
            "explain": "The part was saved while other saves were running, so it has to arrive like the others.",
            "options": [{"id": "a", "do": "Put it in the core lane", "gain": "it ships with the core", "cost": "the core waits"},
                        {"id": "b", "do": "Put it in the side lane", "gain": "the core moves on", "cost": "one more lane"}],
            "pick": "b", "because": "nothing else waits for it", "undo": "easy"}
PART = {"id": "race-part", "name": "Race part", "lane": "core", "order": 3, "goal": "Prove that nothing is lost", "state": "idea"}


class JoinedRaceTest(JoinedTest):
    def test_eight_saves_from_two_worktrees_while_three_refreshes_run(self):
        repo = self.joined()
        before = self.worktree_state()
        setup.run(repo)
        found = P.find(repo)
        saves = [
            (repo, ["note", "First note from the main worktree"], ""),
            (self.trees[2], ["note", "--task", "Task from the second worktree"], ""),
            (repo, ["ask", "-"], json.dumps(QUESTION)),
            (self.trees[1], ["note", "Note from the checkout worktree"], ""),
            (repo, ["part", "-"], json.dumps(PART)),
            (self.trees[2], ["note", "Second note from the second worktree"], ""),
            (repo, ["note", "Second note from the main worktree"], ""),
            (self.trees[1], ["note", "Third note from the checkout worktree"], ""),
        ]
        env = os.environ.copy()
        procs = [subprocess.Popen([BOARD] + args, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, env=env) for cwd, args, _ in saves]
        refreshes = [subprocess.Popen([BOARD, "sync"], cwd=repo, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True, env=env) for _ in range(3)]
        for proc, (_cwd, _args, stdin) in zip(procs, saves):
            out, err = proc.communicate(input=stdin, timeout=90)
            self.assertEqual(proc.returncode, 0, out + err)
        for proc in refreshes:
            out, err = proc.communicate(timeout=90)
            self.assertEqual(proc.returncode, 0, out + err)
        result = self.settle(found)
        self.assertTrue(result.get("ok"), result)
        record = store_mod.Store(found).all()
        texts = sorted(value["text"] for path, value in record.items() if path.startswith("notes/"))
        self.assertEqual(len(texts), 6)
        self.assertIn("decisions/race-question.json", record)
        self.assertIn("parts/race-part.json", record)
        page = self.complete()
        self.assertEqual(sorted(row["text"] for row in page["notes"]), texts)
        self.assertIn("race-question", [row["id"] for row in page["waiting"]])
        self.assertIn("race-part", [row["id"] for row in page["parts"]])
        self.assert_untouched(before)

    def test_a_refresh_killed_in_the_middle_leaves_no_half_written_file(self):
        repo = self.joined()
        before = self.worktree_state()
        setup.run(repo)
        found = P.find(repo)
        code, out = self.save(["note", "Saved before the kill"])
        self.assertEqual(code, 0, out)
        worker = os.path.join(self.root, "dying.py")
        with open(worker, "w", encoding="utf-8") as handle:
            handle.write(DYING)
        env = os.environ.copy()
        env["PYTHONPATH"] = SKILL_ROOT
        proc = subprocess.run([sys.executable, worker, repo], cwd=SKILL_ROOT, capture_output=True, text=True, timeout=90, env=env)
        self.assertEqual(proc.returncode, -signal.SIGKILL, proc.stderr)
        data = os.path.join(found.site_dir, "data")
        self.assertTrue([name for name in os.listdir(data) if name.startswith(".tmp-")])
        for name in KEYS:
            read_assign(os.path.join(data, name + ".js"), name)
        self.assertEqual(read_assign(os.path.join(data, "notes.js"), "notes"), [])
        result = sync.sync(found, "tester")
        self.assertTrue(result.get("ok"), result)
        page = self.complete()
        self.assertEqual([row["text"] for row in page["notes"]], ["Saved before the kill"])
        self.assert_untouched(before)


class JoinedPathsTest(JoinedTest):
    def test_inbox_clock_clone_public_and_unregistered(self):
        repo = self.joined()
        before = self.worktree_state()
        setup.run(repo)
        found = P.find(repo)

        with mock.patch.object(store_mod.Store, "writable", return_value=False):
            code, out = self.save(["note", "Arrived through the inbox"])
        self.assertEqual(code, 0, out)
        self.assertEqual(len(inbox.entries(found.id)), 1)
        self.assertNotIn("notes/arrived-through-the-inbox.json", store_mod.Store(found).all())
        result = sync.sync(found, "tester")
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(inbox.entries(found.id), [])
        self.assertIn("notes/arrived-through-the-inbox.json", store_mod.Store(found).all())
        self.assertIn("Arrived through the inbox", [row["text"] for row in self.complete()["notes"]])

        inbox.put(found.id, found.repo, "note", {"text": ""}, "tester")
        result = sync.sync(found, "tester")
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(inbox.entries(found.id), [])
        self.assertTrue(os.path.isdir(os.path.join(self.inbox, found.id, "bad")))
        self.assertIn("1 saved item could not be filed", [row["what"] for row in self.complete()["risks"]])

        old = stamp(hours=2)
        P.write_json(os.path.join(found.state_dir, "sync.json"), {"at": old, "ok": True, "version": VERSION, "lastTimer": None})
        folder = os.path.join(found.state_dir, "sources")
        for name in os.listdir(folder):
            P.write_json(os.path.join(folder, name), {"at": old, "ok": True, "facts": {}})
        code, out = self.save(["check"])
        self.assertEqual(code, 0, out)
        self.assertIn("The refresh stopped: the facts are older than 10 minutes.", out)

        clone = os.path.join(self.root, "clone")
        self._git(self.root, "clone", "-q", self.bare, clone)
        self._git(clone, "config", "url.%s.insteadOf" % self.bare, RAW)
        self._git(clone, "remote", "set-url", "origin", RAW)
        lines = setup.run(clone)
        self.assertIn("already there: the board branch", lines)
        other = P.find(clone)
        self.assertIn("notes/arrived-through-the-inbox.json", store_mod.Store(other).all())
        clone_before = self.worktree_state([clone])
        code, out = self.save(["note", "Written at home"])
        self.assertEqual(code, 0, out)
        result = sync.sync(found, "tester")
        self.assertEqual(result["exchange"], "pushed", result)
        code, out = self.save(["note", "Written in the clone"], cwd=clone)
        self.assertEqual(code, 0, out)
        result = sync.sync(other, "tester")
        self.assertEqual(result["exchange"], "pushed", result)
        result = sync.sync(found, "tester")
        self.assertEqual(result["exchange"], "same", result)
        self.assertIn("notes/written-in-the-clone.json", store_mod.Store(found).all())
        self.assertIn("notes/written-at-home.json", store_mod.Store(other).all())

        self.gh_stub("PUBLIC")
        result = sync.sync(found, "tester", force=True)
        self.assertTrue(result.get("ok"), result)
        self.assertIs(P.read_json(os.path.join(self.home, "projects", found.id + ".json"))["public"], True)
        head = self._git(self.bare, "rev-parse", "refs/heads/board").strip()
        code, out = self.save(["note", "Never leaves this computer"])
        self.assertEqual(code, 0, out)
        result = sync.sync(found, "tester")
        self.assertEqual(result["exchange"], "local only: the project is public", result)
        self.assertEqual(self._git(self.bare, "rev-parse", "refs/heads/board").strip(), head)
        self.assertIn("notes/never-leaves-this-computer.json", store_mod.Store(found).all())

        stranger = self.repo("stranger")
        theirs = P.find(stranger)
        with mock.patch.object(store_mod.Store, "writable", return_value=False):
            lines = setup.run(stranger)
        self.assertIn("made: left a setup request for the next refresh", lines)
        self.assertEqual(len(inbox.entries(theirs.id)), 1)
        self.assertFalse(os.path.isfile(os.path.join(self.home, "projects", theirs.id + ".json")))
        results = sync.sync_all()
        self.assertTrue(any(row.get("setup") == stranger for row in results), results)
        self.assertTrue(os.path.isfile(os.path.join(self.home, "projects", theirs.id + ".json")))
        self.assertEqual(inbox.entries(theirs.id), [])
        self.assertEqual(store_mod.Store(theirs).branch(), "board")
        self.assertTrue(os.path.isfile(os.path.join(theirs.site_dir, "data", "meta.js")))
        self.assert_untouched(before)
        self.assert_untouched(clone_before, [clone])
