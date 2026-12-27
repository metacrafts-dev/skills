"""Tests for engine.adapters.testlogs."""
import datetime
import os

from tests.base import BoardTest

from engine import project
from engine.adapters import testlogs as tl


def _iso(seconds):
    return datetime.datetime.fromtimestamp(seconds).astimezone().replace(microsecond=0).isoformat()


class TestlogsAdapterTest(BoardTest):
    def _log(self, repo, name, text, mtime):
        folder = os.path.join(repo, "logs")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.utime(path, (mtime, mtime))
        return path

    def test_detect_needs_settings(self):
        repo = self.repo()
        found = project.find(repo)
        self.assertFalse(tl.detect(found, None))
        self.assertFalse(tl.detect(found, {}))
        self.assertFalse(tl.detect(found, {"board": {"adapters": {"testlogs": {"on": True}}}}))
        cfg = {"glob": "logs/*.log"}
        self.assertTrue(tl.detect(found, cfg))
        wrapped = {"board": {"adapters": {"testlogs": cfg}}}
        self.assertTrue(tl.detect(found, wrapped))
        logs = self._log(repo, "a.log", "ok", 1000)
        facts = tl.collect(found, wrapped, None)
        self.assertEqual(len(facts["runs"]), 1)

    def test_patterns_name_commit_and_order(self):
        repo = self.repo()
        now = int(datetime.datetime.now().timestamp())
        old_path = self._log(repo, "old.log", "1 failed\ncommit abcdef1\n", now - 30)
        mid_path = self._log(repo, "middle.log", "all passed\ncommit 1234567\n", now - 20)
        new_path = self._log(repo, "newest.log", "nothing here\n", now - 10)
        cfg = {"glob": "logs/*.log", "pass": r"passed", "fail": r"failed",
               "commit": r"commit ([0-9a-f]{7,40})", "name": r"logs/([a-z]+)\.log$"}
        facts = tl.collect(project.find(repo), cfg, None)
        runs = facts["runs"]
        self.assertEqual([row["name"] for row in runs], ["newest", "middle", "old"])
        self.assertEqual([row["ok"] for row in runs], [None, True, False])
        self.assertEqual([row["commit"] for row in runs], [None, "1234567", "abcdef1"])
        self.assertEqual([row["path"] for row in runs], [new_path, mid_path, old_path])
        self.assertEqual([row["at"] for row in runs], [_iso(now - 10), _iso(now - 20), _iso(now - 30)])
        self.assertEqual(set(runs[0]), {"name", "at", "ok", "commit", "path"})

    def test_only_last_64kb_and_newest_50_files(self):
        repo = self.repo()
        now = int(datetime.datetime.now().timestamp())
        big = "passed\ncommit 1111111\n" + "x" * 300000 + "\nend\n"
        big_path = self._log(repo, "big.log", big, now - 1)
        cfg = {"glob": "logs/*.log", "pass": r"passed", "fail": r"failed",
               "commit": r"commit ([0-9a-f]{7,40})", "name": r"logs/([a-z0-9]+)\.log$"}
        facts = tl.collect(project.find(repo), cfg, None)
        self.assertEqual(len(facts["runs"]), 1)
        self.assertIsNone(facts["runs"][0]["ok"])
        self.assertIsNone(facts["runs"][0]["commit"])
        self.assertEqual(facts["runs"][0]["path"], big_path)

        for index in range(60):
            self._log(repo, "n%02d.log" % index, "passed\ncommit %07d\n" % index, now + index)
        cfg = {"glob": "logs/n*.log", "pass": r"passed", "commit": r"commit (\d+)",
               "name": r"logs/(n[0-9]+)\.log$"}
        facts = tl.collect(project.find(repo), cfg, None)
        self.assertEqual(len(facts["runs"]), 50)
        names = [row["name"] for row in facts["runs"]]
        self.assertEqual(names[0], "n59")
        self.assertEqual(names[-1], "n10")
        self.assertNotIn("n09", names)
        self.assertTrue(all(row["ok"] is True for row in facts["runs"]))
        self.assertEqual(facts["runs"][0]["commit"], "0000059")

    def test_empty_settings_and_no_matches(self):
        repo = self.repo()
        found = project.find(repo)
        self.assertEqual(tl.collect(found, {}, None), {"runs": []})
        self.assertEqual(tl.collect(found, None, None), {"runs": []})
        self.assertEqual(tl.collect(found, {"glob": "logs/*.log"}, None), {"runs": []})
