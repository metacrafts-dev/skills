"""Tests for engine.adapters.github."""
import datetime
import json
import os
from unittest import mock

from tests.base import BoardTest

from engine import project
from engine.adapters import github as gh


def _ago(days=0, hours=0):
    moment = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days, hours=hours)
    return moment.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _issue(n, **extra):
    node = {"number": n, "title": "Issue %d" % n, "state": "OPEN", "stateReason": None,
            "labels": {"nodes": []}, "createdAt": _ago(1), "updatedAt": _ago(1), "closedAt": None,
            "url": "https://github.com/owner/demo/issues/%d" % n, "body": "body %d" % n,
            "parent": None, "blockedBy": {"nodes": []}}
    node.update(extra)
    return node


def _pr(n, **extra):
    node = {"number": n, "title": "PR %d" % n, "state": "OPEN", "isDraft": False,
            "headRefName": "branch-%d" % n, "createdAt": _ago(1), "updatedAt": _ago(1),
            "mergedAt": None, "mergeCommit": None, "url": "https://github.com/owner/demo/pull/%d" % n,
            "body": "", "closingIssuesReferences": {"nodes": []}}
    node.update(extra)
    return node


def _payload(open_issues=(), open_prs=(), merged_prs=(), closed_issues=(), next_cursor=None):
    return {"data": {"repository": {
        "visibility": "PRIVATE", "url": "https://github.com/owner/demo", "nameWithOwner": "owner/demo",
        "issues": {"pageInfo": {"hasNextPage": bool(next_cursor), "endCursor": next_cursor},
                   "nodes": list(open_issues)},
        "openPrs": {"nodes": list(open_prs)}, "mergedPrs": {"nodes": list(merged_prs)},
        "closedIssues": {"nodes": list(closed_issues)}}}}


class GithubAdapterTest(BoardTest):
    def _setup(self, url="https://github.com/owner/demo.git"):
        repo = self.repo()
        self._git(repo, "remote", "set-url", "origin", url)
        return repo, project.find(repo)

    def _set_gh(self, payload):
        project.write_json(os.path.join(self.home, "dry", "gh.json"), payload)

    def _sequence(self, payloads):
        real, items, calls = project.run, list(payloads), []
        def run(program, args, input=None, timeout=20):
            calls.append(list(args))
            if items:
                self._set_gh(items.pop(0))
            return real(program, args, input, timeout)
        return calls, mock.patch.object(project, "run", side_effect=run)

    def test_detect_remote_password_and_non_github(self):
        cred = self.fake("s3cr", "etpw")
        repo, found = self._setup("https://user:" + cred + "@github.com/owner/demo.git")
        self.assertTrue(gh.detect(found, {}))
        self._set_gh(_payload(open_issues=[_issue(1)]))
        facts = gh.collect(found, {}, None)
        self.assertEqual(facts["repo"], "owner/demo")
        self.assertNotIn(cred, json.dumps(facts))
        with open(os.path.join(self.home, "dry.log"), "r", encoding="utf-8") as handle:
            self.assertNotIn(cred, handle.read())
        self._git(repo, "remote", "set-url", "origin", "https://gitlab.com/owner/demo.git")
        self.assertFalse(gh.detect(found, {}))
        with self.assertRaises(RuntimeError):
            gh.collect(found, {}, None)

    def test_first_query_parsing_and_filters(self):
        repo, found = self._setup()
        body = "Blocked by #2\n" + "x" * 2500
        issue1 = _issue(1, title="One", labels={"nodes": [{"name": "bug"}, {"name": "ready-for-human"}]},
                        body=body, blockedBy={"nodes": [{"number": 2, "state": "OPEN"}, {"number": 3, "state": "CLOSED"}]})
        issue2 = _issue(2, parent={"number": 1})
        closed_recent = _issue(4, state="CLOSED", stateReason="COMPLETED", closedAt=_ago(1))
        closed_old = _issue(5, state="CLOSED", stateReason="COMPLETED", closedAt=_ago(60))
        pr_open = _pr(10, closingIssuesReferences={"nodes": [{"number": 1}]})
        pr_body = _pr(13, body="Fixes #2")
        pr_merged = _pr(11, state="MERGED", mergedAt=_ago(1), mergeCommit={"oid": "a" * 40},
                        closingIssuesReferences={"nodes": [{"number": 2}]})
        pr_old = _pr(12, state="MERGED", mergedAt=_ago(60), mergeCommit={"oid": "b" * 40})
        self._set_gh(_payload([issue1, issue2], [pr_open, pr_body], [pr_merged, pr_old], [closed_recent, closed_old]))
        facts = gh.collect(found, {}, None)
        self.assertEqual((facts["repo"], facts["private"], facts["url"]),
                         ("owner/demo", True, "https://github.com/owner/demo"))
        self.assertNotIn("note", facts)
        issues = {row["number"]: row for row in facts["issues"]}
        self.assertEqual(set(issues), {1, 2, 4})
        self.assertEqual(issues[1]["labels"], ["bug", "ready-for-human"])
        self.assertEqual(issues[1]["blockedBy"], [2])
        self.assertEqual(len(issues[1]["excerpt"]), 2000)
        self.assertEqual(issues[2]["parent"], 1)
        self.assertEqual(issues[4]["reason"], "completed")
        self.assertEqual(issues[4]["state"], "closed")
        prs = {row["number"]: row for row in facts["prs"]}
        self.assertEqual(set(prs), {10, 11, 13})
        self.assertEqual(prs[10]["closes"], [1])
        self.assertEqual(prs[13]["closes"], [2])
        self.assertEqual((prs[11]["state"], prs[11]["mergeSha"]), ("merged", "a" * 40))
        self.assertEqual(prs[11]["closes"], [2])

        minimal = {"number": 1, "title": "No extras", "state": "OPEN", "body": "Blocked by #9"}
        self._set_gh({"data": {"repository": {"visibility": "PUBLIC", "url": "https://github.com/owner/demo",
                                              "issues": {"pageInfo": {"hasNextPage": False},
                                                         "nodes": [minimal]}}}})
        facts = gh.collect(found, {}, None)
        self.assertEqual(facts["issues"][0]["parent"], None)
        self.assertEqual(facts["issues"][0]["blockedBy"], [9])
        self.assertEqual(facts["issues"][0]["labels"], [])
        self.assertEqual(facts["private"], False)
        self.assertNotIn("note", facts)

    def test_unknown_fields_retry_and_note(self):
        repo, found = self._setup()
        first = {"errors": [{"message": "Field 'blockedBy' doesn't exist on type 'Issue'"},
                            {"message": "Unknown field parent on Issue"}]}
        second = _payload(open_issues=[_issue(1, title="After retry")])
        self._set_gh(first)
        calls, patch = self._sequence([first, second])
        with patch:
            facts = gh.collect(found, {}, None)
        self.assertEqual(len(calls), 2)
        self.assertIn("blockedBy", facts["note"])
        self.assertIn("parent", facts["note"])
        self.assertEqual(facts["issues"][0]["title"], "After retry")
        query = next(arg for arg in calls[1] if arg.startswith("query="))
        self.assertNotIn("blockedBy(", query)
        self.assertNotIn("parent {", query)
        with open(os.path.join(self.home, "dry.log"), "r", encoding="utf-8") as handle:
            log = handle.read()
        self.assertEqual(log.count("gh api graphql"), 2)

    def test_second_query_for_part_tickets(self):
        repo, found = self._setup()
        tree = self.worktree(repo, "board")
        os.makedirs(os.path.join(tree, "parts"))
        with open(os.path.join(tree, "board.json"), "w", encoding="utf-8") as handle:
            json.dump({"projectBoard": 1, "mainRef": "main"}, handle)
        with open(os.path.join(tree, "parts", "p1.json"), "w", encoding="utf-8") as handle:
            json.dump({"id": "p1", "name": "Part", "tickets": [7, "#8"], "steps": [{"name": "s", "ticket": 9}]}, handle)
        self._git(tree, "add", "board.json", "parts/p1.json")
        self._git(tree, "commit", "-q", "-m", "board")
        first = _payload(open_issues=[_issue(1)])
        second = {"data": {"repository": {
            "i7": _issue(7, state="CLOSED", stateReason="COMPLETED", closedAt=_ago(45)),
            "p8": _pr(8, state="MERGED", mergedAt=_ago(40), mergeCommit={"oid": "c" * 40}),
            "i9": None}}}
        calls, patch = self._sequence([first, second])
        with patch:
            facts = gh.collect(found, {}, None)
        self.assertEqual(len(calls), 2)
        self.assertIn(7, {row["number"] for row in facts["issues"]})
        prs = {row["number"]: row for row in facts["prs"]}
        self.assertEqual(prs[8]["state"], "merged")
        self.assertEqual(prs[8]["mergeSha"], "c" * 40)

    def test_more_open_issue_pages_capped_at_300(self):
        repo, found = self._setup()
        pages = []
        for page in range(3):
            start = page * 100 + 1
            nodes = [_issue(n, title="I%d" % n) for n in range(start, start + 100)]
            if page == 0:
                pages.append(_payload(open_issues=nodes, next_cursor="c1"))
            else:
                pages.append({"data": {"repository": {"issues": {
                    "pageInfo": {"hasNextPage": True, "endCursor": "c%d" % (page + 1)}, "nodes": nodes}}}})
        calls, patch = self._sequence(pages)
        with patch:
            facts = gh.collect(found, {}, None)
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(facts["issues"]), 300)
        self.assertEqual({row["number"] for row in facts["issues"]}, set(range(1, 301)))
