"""Tests for engine.inbox."""
import os
import unittest
from unittest import mock

from tests.base import BoardTest

from engine import inbox, project


class InboxTest(BoardTest):
    def test_put_take_and_ids(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        other = "b" * 12
        self.assertEqual(inbox.ids(), [])
        inbox.put(found.id, repo, "ask", {"id": "q1"}, "tester")
        inbox.put(found.id, repo, "note", {"text": "hello"}, "tester")
        inbox.put(other, repo, "setup", {}, "tester")
        self.assertEqual(inbox.ids(), sorted([found.id, other]))
        folder = os.path.join(self.inbox, found.id)
        self.assertEqual(os.stat(self.inbox).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700)
        names = sorted(os.listdir(folder))
        self.assertEqual(len(names), 2)
        self.assertTrue(all(name.endswith(".json") for name in names))
        self.assertEqual(os.stat(os.path.join(folder, names[0])).st_mode & 0o777, 0o600)
        taken = inbox.take(found.id)
        self.assertEqual(sorted(item["op"] for item in taken), ["ask", "note"])
        ask = next(item for item in taken if item["op"] == "ask")
        self.assertEqual(ask["args"], {"id": "q1"})
        self.assertEqual(ask["by"], "tester")
        self.assertEqual(ask["repo"], repo)
        self.assertRegex(ask["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        self.assertEqual(inbox.take(found.id), [])
        self.assertEqual(inbox.ids(), [other])
        request = inbox.take(other)[0]
        self.assertEqual(request["op"], "setup")
        self.assertEqual(request["repo"], repo)
        self.assertEqual(inbox.ids(), [])
        self.assertEqual(os.listdir(folder), [])
        self.assertEqual(inbox.take("c" * 12), [])
        inbox.put(found.id, repo, "note", {"text": "by project"}, "tester")
        self.assertEqual([item["op"] for item in inbox.take(found)], ["note"])

    def test_take_gives_the_oldest_first(self):
        repo = self.repo()
        pid = "a" * 12
        for number in range(5):
            inbox.put(pid, repo, "note", {"n": number}, "tester")
        taken = inbox.take(pid)
        self.assertEqual([item["args"]["n"] for item in taken], [0, 1, 2, 3, 4])

    def test_a_folder_that_is_not_ours_is_refused(self):
        pid = "c" * 12
        folder = os.path.join(self.inbox, pid)
        os.makedirs(folder)
        os.chmod(self.inbox, 0o700)
        os.chmod(folder, 0o700)
        inbox.put(pid, "/repo", "ask", {}, "tester")
        os.chmod(folder, 0o755)
        with self.assertRaises(inbox.InboxError) as caught:
            inbox.take(pid)
        self.assertIn("0700", str(caught.exception))
        with self.assertRaises(inbox.InboxError):
            inbox.put(pid, "/repo", "ask", {}, "tester")
        self.assertNotIn(pid, inbox.ids())
        self.assertEqual(len(os.listdir(folder)), 1)
        os.chmod(folder, 0o700)
        self.assertEqual(len(inbox.take(pid)), 1)

        link = os.path.join(self.inbox, "d" * 12)
        os.symlink(folder, link)
        with self.assertRaises(inbox.InboxError) as caught:
            inbox.take("d" * 12)
        self.assertIn("link", str(caught.exception))
        self.assertNotIn("d" * 12, inbox.ids())

        with mock.patch.object(inbox.os, "geteuid", return_value=os.geteuid() + 1):
            with self.assertRaises(inbox.InboxError) as caught:
                inbox.take(pid)
            self.assertIn("uid", str(caught.exception))
        if os.geteuid() == 0:
            os.chown(folder, 12345, -1)
            with self.assertRaises(inbox.InboxError) as caught:
                inbox.take(pid)
            self.assertIn("belongs to uid 12345", str(caught.exception))

    def test_the_inbox_itself_must_be_ours(self):
        os.makedirs(self.inbox, mode=0o755)
        with self.assertRaises(inbox.InboxError) as caught:
            inbox.put("e" * 12, "/repo", "ask", {}, "tester")
        self.assertIn("0700", str(caught.exception))
        self.assertEqual(inbox.ids(), [])
        with self.assertRaises(inbox.InboxError):
            inbox.put("../escape", "/repo", "ask", {}, "tester")
        with self.assertRaises(inbox.InboxError):
            inbox.take("not an id")

    def test_a_file_that_cannot_be_read_goes_to_bad(self):
        repo = self.repo()
        pid = "f" * 12
        inbox.put(pid, repo, "ask", {"id": "q1"}, "tester")
        folder = os.path.join(self.inbox, pid)
        planted = os.path.join(self.root, "planted.json")
        with open(planted, "w", encoding="utf-8") as handle:
            handle.write('{"op": "ask", "args": {"id": "planted"}, "by": "x", "at": "x", "repo": "/x"}')
        with open(os.path.join(folder, "20200101T000000000000-00000001.json"), "w", encoding="utf-8") as handle:
            handle.write("{not json")
        with open(os.path.join(folder, "20200101T000000000001-00000002.json"), "w", encoding="utf-8") as handle:
            handle.write('["not", "a", "record"]')
        os.symlink(planted, os.path.join(folder, "20200101T000000000002-00000003.json"))
        taken = inbox.take(pid)
        self.assertEqual([item["args"] for item in taken], [{"id": "q1"}])
        bad = os.path.join(folder, "bad")
        self.assertEqual(os.stat(bad).st_mode & 0o777, 0o700)
        self.assertEqual(sorted(os.listdir(bad)), ["20200101T000000000000-00000001.json",
                                                   "20200101T000000000001-00000002.json",
                                                   "20200101T000000000002-00000003.json"])
        self.assertEqual(inbox.take(pid), [])
        self.assertEqual(len(os.listdir(bad)), 3)
        self.assertTrue(os.path.exists(planted))


if __name__ == "__main__":
    unittest.main()
