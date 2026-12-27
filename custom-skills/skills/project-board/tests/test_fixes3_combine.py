"""Fixes round 3: combine live, later, commit prefixes, denied docs and paths."""
import datetime
import json
import os
from unittest import mock

from tests.base import BoardTest
from engine import combine, project, render


class _Base(BoardTest):
    def put(self, repo, path, content):
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        mode = "wb" if isinstance(content, bytes) else "w"
        kwargs = {} if isinstance(content, bytes) else {"encoding": "utf-8"}
        with open(full, mode, **kwargs) as handle:
            handle.write(content)

    def commit(self, repo, message="add"):
        self._git(repo, "add", "-A")
        self._git(repo, "commit", "-q", "-m", message)

    def add(self, repo, files):
        for path, text in files.items():
            self.put(repo, path, text)
        self.commit(repo)

    def proj(self, repo):
        return project.find(repo)

    def stamp(self, minutes_ago=10):
        moment = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes_ago)
        return moment.isoformat(timespec="seconds")


class CombineMoreTest(_Base):
    NOW_AT = datetime.datetime(2026, 3, 10, 12, 0, tzinfo=datetime.timezone.utc)
    NOW = NOW_AT.isoformat()

    def ago(self, hours):
        return (self.NOW_AT - datetime.timedelta(hours=hours)).isoformat()

    def part(self, pid="a", **extra):
        return {"parts/%s.json" % pid: dict({
            "id": pid, "name": pid.capitalize(), "lane": "core", "order": 1, "after": [], "goal": "goal",
            "state": "planned", "steps": [], "tickets": [], "branches": [], "plan": None, "bug": None, "at": self.ago(100)}, **extra)}

    def decision(self, qid, **extra):
        return {"decisions/%s.json" % qid: dict({
            "id": qid, "kind": "decision", "ask": "question " + qid, "explain": "x" * 50, "terms": {}, "options": [], "steps": [],
            "pick": "", "because": "", "adviceFrom": None, "undo": None, "blocks": [], "about": [], "asked": self.ago(1),
            "by": "terminal", "state": "waiting", "answer": None, "home": None, "doneAt": None, "why": None, "missing": []}, **extra)}

    def facts(self, **extra):
        base = {"git": {"branches": [], "worktrees": [], "tags": [], "commits24h": 0, "merges24h": 0},
                "agents": {"agents": []}, "testlogs": {"runs": []}, "docs": {"docs": [], "hidden": []},
                "github": {"repo": "example/demo", "private": False, "url": "https://github.com/example/demo", "issues": [], "prs": []}}
        base.update(extra)
        return base

    def page_of(self, record, fx=None):
        return combine.build(record, fx or self.facts(), {"git": {"ok": True}, "github": {"ok": True}}, None, self.NOW)[0]

    def test_denied_docs_only_counted_and_names_never_reach_page(self):
        fx = self.facts(docs={"docs": [], "hidden": [
            {"path": "secrets/keys.md", "why": "denied path"},
            {"path": "docs/huge.md", "why": "too large"}], "deniedCount": 2})
        result = self.page_of({}, fx)
        self.assertEqual(result["meta"]["deniedDocs"], 3)
        blob = repr(result)
        for name in ("secrets/keys.md", "docs/huge.md"):
            self.assertNotIn(name, blob)
        self.assertEqual([d["id"] for d in result["docs"]], [])

    def test_live_field_sets_note_and_never_changes_state(self):
        record = self.part(steps=[{"name": "one", "done": self.ago(2)}], live="on")
        row = self.page_of(record)["parts"][0]
        self.assertEqual((row["state"], row["stateNote"]), ("completed", "live"))
        record = self.part(steps=[{"name": "one", "done": self.ago(2)}], live="off")
        row = self.page_of(record)["parts"][0]
        self.assertEqual((row["state"], row["stateNote"]), ("completed", "live, switched off"))
        gh = {"url": None, "issues": [], "prs": [{"number": 5, "title": "pr", "state": "merged", "draft": False, "branch": "feat/5",
                                                   "closes": [], "createdAt": self.ago(30), "updatedAt": self.ago(2),
                                                   "mergedAt": self.ago(20), "mergeSha": None, "url": None}]}
        fx = self.facts(github=gh, git={"branches": [], "worktrees": [],
                                        "tags": [{"name": "1.2", "at": self.ago(2), "sha": "t"}], "commits24h": 0, "merges24h": 0})
        record = self.part(tickets=[5], steps=[{"name": "one", "done": self.ago(30)}], live="on")
        row = self.page_of(record, fx)["parts"][0]
        self.assertEqual((row["state"], row["stateNote"]), ("released", "in version 1.2, live"))

    def test_test_run_matches_branch_prefix_at_least_7_and_only_unique(self):
        sha = "abcdef1234567890" * 2 + "abcdef12"
        branch = {"name": "feat/7", "sha": sha, "at": self.ago(3), "ahead": 1, "behind": 0, "remote": True, "unpushed": 0}
        def run(commit):
            return self.facts(git={"branches": [branch], "worktrees": [], "tags": [], "commits24h": 0, "merges24h": 0},
                              testlogs={"runs": [{"name": "unit", "at": self.ago(1), "ok": True, "commit": commit, "path": "/tmp/x"}]})
        row = self.page_of(self.part(tickets=[7]), run(sha[:12]))["parts"][0]
        self.assertEqual(row["state"], "tested")
        row = self.page_of(self.part(tickets=[7]), run(sha[:6]))["parts"][0]
        self.assertNotEqual(row["state"], "tested")
        other = dict(branch, name="feat/9", sha=sha[:10] + "9999" + sha[14:])
        fx = self.facts(git={"branches": [branch, other], "worktrees": [], "tags": [], "commits24h": 0, "merges24h": 0},
                        testlogs={"runs": [{"name": "unit", "at": self.ago(1), "ok": True, "commit": sha[:8], "path": "/tmp/x"}]})
        row = self.page_of(self.part(tickets=[7]), fx)["parts"][0]
        self.assertNotEqual(row["state"], "tested")
        tree = {"path": "/home/someone/work/feat/7", "branch": "feat/7", "sha": sha, "movedAt": self.ago(1), "dirty": False}
        fx = self.facts(git={"branches": [], "worktrees": [tree], "tags": [], "commits24h": 0, "merges24h": 0},
                        testlogs={"runs": [{"name": "unit", "at": self.ago(1), "ok": True, "commit": sha[:12], "path": "/tmp/x"}]})
        result = self.page_of(self.part(tickets=[7]), fx)
        self.assertEqual(result["parts"][0]["state"], "tested")
        self.assertEqual(result["tests"][0]["part"], "a")

    def test_waiting_later_comes_after_all_others(self):
        record = {}
        record.update(self.decision("q-late", asked=self.ago(1), blocks=["a"], later=True))
        record.update(self.decision("q-normal", asked=self.ago(50)))
        record.update(self.part("a"))
        rows = self.page_of(record)["waiting"]
        self.assertEqual([r["id"] for r in rows], ["q-normal", "q-late"])
        self.assertEqual([r["later"] for r in rows], [False, True])

    def test_urls_with_login_are_stripped_on_the_page(self):
        gh = {"url": "https://user:pass@github.com/example/demo", "issues": [], "prs": []}
        record = self.part(tickets=[7])
        result = self.page_of(record, self.facts(github=gh))
        self.assertNotIn("user:pass", repr(result))
        self.assertIn("https://github.com/example/demo/issues/7", result["parts"][0]["links"][0]["url"])

    def test_absolute_paths_never_reach_any_data_file(self):
        repo = self.repo()
        found = self.proj(repo)
        project.register(found, "tester")
        sha = "a" * 40
        fx = self.facts(
            git={"branches": [{"name": "feat/7", "sha": sha, "at": self.ago(3), "ahead": 1, "behind": 0,
                               "remote": True, "unpushed": 0}],
                 "worktrees": [{"path": "/home/someone/work/feat/7", "branch": "feat/7", "sha": sha,
                                "movedAt": self.ago(1), "dirty": True}], "tags": [], "commits24h": 3, "merges24h": 0},
            agents={"agents": [{"tool": "claude", "cwd": "/home/someone/work/feat/7", "branch": "feat/7",
                                "status": "working", "movedAt": self.ago(0.1)}]},
            testlogs={"runs": [{"name": "unit", "at": self.ago(1), "ok": False, "commit": sha[:12],
                                "path": "/home/someone/logs/unit.log"}]})
        result = self.page_of(self.part(tickets=[7]), fx)
        render.write(found, result, {}, fx)
        data_root = os.path.join(found.site_dir, "data")
        for root, _dirs, names in os.walk(data_root):
            for name in names:
                path = os.path.join(root, name)
                with open(path, "r", encoding="utf-8", errors="ignore") as handle:
                    text = handle.read()
                self.assertNotIn("/home/someone", text, path)
