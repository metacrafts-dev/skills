"""combine_changes: changes of every kind, the both-times-healthy rule, the first run, ids, smaller, risks, record behind."""

from engine import combine, combine_changes as C
from tests import base
from tests.test_combine import NOW, ago, branch, decision, facts, git, healthy, issue, page_of, part, pull, tree


def was(state="planned", steps=(), bug=None, bug_from=None, sources=("git", "github", "testlogs"), questions=None):
    """The snapshot the last run left behind: one part, and the questions that were open then."""
    return {"parts": {"a": {"state": state, "at": None, "steps": list(steps), "bug": bug, "bugFrom": bug_from}},
            "questions": questions or {}, "tags": [], "sources": {name: True for name in sources}}


def lines(record, fx=None, before=None, sources=None):
    """The changes of a project since the snapshot `before`."""
    return combine.build(record, fx or facts(), sources or healthy(), before, NOW)[1]


class Kinds(base.BoardTest):
    def test_started_when_work_begins_and_not_when_it_was_going_on(self):
        record, fx = part("a", tickets=[7]), facts(git=git(branches=[branch("feat/7", ahead=2)]))
        self.assertEqual([(c["kind"], c["part"], c["text"]) for c in lines(record, fx, was())], [("started", "a", "Started: A.")])
        self.assertEqual(lines(record, fx, was("building")), [])

    def test_completed_and_released(self):
        done = part("a", steps=[{"name": "one", "done": ago(5)}])
        self.assertEqual([(c["kind"], c["text"]) for c in lines(done, None, was("building", steps=["one"]))],
                         [("completed", "Completed: A.")])
        gh = {"url": None, "issues": [], "prs": [pull(5, state="merged", mergedAt=ago(20))]}
        fx = facts(github=gh, git=git(tags=[{"name": "0.3.0", "at": ago(2), "sha": "t"}]))
        record = part("a", tickets=[5], steps=[{"name": "one", "done": ago(30)}])
        self.assertEqual([(c["kind"], c["text"]) for c in lines(record, fx, was("merged", steps=["one"]))],
                         [("released", "In version 0.3.0.")])

    def test_step_finished_needs_no_source(self):
        record = part("a", steps=[{"name": "one", "done": ago(2)}, {"name": "two"}])
        self.assertEqual([(c["kind"], c["part"], c["text"], c["at"]) for c in lines(record, None, was(sources=()))],
                         [("step", "a", "Step finished: one.", ago(2))])
        self.assertEqual(lines(record, None, was(steps=["one"], sources=())), [])

    def test_bug_found_and_fixed(self):
        noted = part("a", bug={"what": "crashes", "since": ago(3)})
        self.assertEqual([(c["kind"], c["text"], c["label"]) for c in lines(noted, None, was(sources=()))],
                         [("bug", "Bug found: crashes", None)])
        gh = {"url": "https://github.com/example/demo", "prs": [], "issues": [issue(8, labels=["bug"], parent=7)]}
        self.assertEqual([c["text"] for c in lines(part("a", tickets=[7]), facts(github=gh), was())], ["Bug found: issue 8"])
        self.assertEqual(lines(part("a", tickets=[7]), facts(github=gh), was(sources=("git",))), [])
        fixed = lines(part("a"), None, was("building", bug="crashes", bug_from="record"))
        self.assertEqual([(c["kind"], c["text"]) for c in fixed], [("fixed", "Fixed: crashes")])
        self.assertEqual(lines(part("a"), None, was("building", bug="crashes", bug_from="issue", sources=("git",))), [])

    def test_you_decided(self):
        record = decision("q", state="answered", answer={"option": "a", "words": "yes", "at": ago(1), "by": "terminal"})
        before = was(questions={"q": {"state": "waiting", "at": None}})
        self.assertEqual([(c["kind"], c["part"], c["text"], c["at"]) for c in lines(record, None, before)],
                         [("decided", None, "You decided: question q", ago(1))])
        self.assertEqual(lines(record, None, was(questions={"q": {"state": "answered", "at": ago(1)}})), [])


class BothTimes(base.BoardTest):
    def test_a_state_change_needs_its_sources_both_times(self):
        record, fx = part("a", tickets=[7]), facts(git=git(branches=[branch("feat/7", ahead=2)]))
        self.assertEqual(lines(record, fx, was(sources=("git", "agents"))), [])
        self.assertEqual(lines(record, fx, was(), {"git": {"at": NOW, "ok": False, "note": "no git"}}), [])
        self.assertEqual([c["kind"] for c in lines(record, fx, was())], ["started"])

    def test_tested_needs_the_test_logs_both_times(self):
        fx = facts(git=git(branches=[branch("feat/7", ahead=2)]),
                   testlogs={"runs": [{"name": "unit", "at": ago(1), "ok": True, "commit": "sha-feat/7", "path": "/tmp/log"}]})
        record = part("a", tickets=[7])
        self.assertEqual(lines(record, fx, was(sources=("git", "github"))), [])
        self.assertEqual([c["kind"] for c in lines(record, fx, was())], ["started"])


class FirstRun(base.BoardTest):
    def test_the_first_run_fills_the_last_week(self):
        gh = {"url": None, "issues": [issue(7, state="closed", reason="completed", closedAt=ago(12))],
              "prs": [pull(5, state="merged", mergedAt=ago(30))]}
        record = {**part("a", tickets=[7]),
                  **part("b", order=2, steps=[{"name": "old", "done": ago(24 * 10)}, {"name": "new", "done": ago(24 * 2)}, {"name": "open"}]),
                  **part("c", order=3, tickets=[5], steps=[{"name": "one", "done": ago(30)}])}
        fx = facts(github=gh, git=git(tags=[{"name": "0.4.0", "at": ago(24), "sha": "t"}]))
        self.assertEqual([(c["kind"], c["part"], c["text"]) for c in lines(record, fx, None)],
                         [("completed", "a", "Completed: A."), ("released", "c", "In version 0.4.0."),
                          ("step", "c", "Step finished: one."), ("step", "b", "Step finished: new.")])

    def test_the_first_run_leaves_out_what_is_older_than_a_week(self):
        self.assertEqual(lines(part("a", steps=[{"name": "one", "done": ago(24 * 9)}]), None, None), [])
        self.assertEqual(combine.build({}, {}, {}, None, NOW)[1], [])


class Ids(base.BoardTest):
    def test_the_same_change_always_has_the_same_id(self):
        record, fx = part("a", tickets=[7]), facts(git=git(branches=[branch("feat/7", ahead=2)]))
        first, again = lines(record, fx, was()), lines(record, fx, was())
        self.assertEqual([c["id"] for c in first], [c["id"] for c in again])
        self.assertEqual(first[0]["id"], C.change_id("started", "a", "a", first[0]["at"]))
        self.assertNotEqual(C.change_id("started", "a", "a", ago(3)), C.change_id("started", "a", "a", ago(3.5)))
        self.assertNotEqual(C.change_id("started", "b", "a", ago(3)), C.change_id("started", "a", "a", ago(3)))

    def test_the_snapshot_is_small(self):
        _, _, snapshot = combine.build(part("a", steps=[{"name": "one", "done": ago(2)}]), facts(), healthy(), None, NOW)
        self.assertEqual(sorted(snapshot), ["parts", "questions", "sources", "tags"])
        self.assertEqual(sorted(snapshot["parts"]["a"]), ["at", "bug", "bugFrom", "state", "steps"])
        self.assertEqual(snapshot["parts"]["a"]["steps"], ["one"])
        self.assertTrue(snapshot["sources"]["git"] and not snapshot["sources"]["lists"])


class Smaller(base.BoardTest):
    def test_commits_of_the_last_day(self):
        self.assertEqual(page_of({}, facts(git=git(commits24h=5, merges24h=2)))["smaller"],
                         {"count": 5, "since": ago(24), "text": "commits in the last 24 hours, 2 of them merges"})
        self.assertEqual(page_of({}, facts(git=git(commits24h=5)))["smaller"]["text"], "commits in the last 24 hours")
        self.assertEqual(page_of({}, facts())["smaller"], {"count": 0, "since": None, "text": None})


class Risks(base.BoardTest):
    def test_risks_of_the_facts(self):
        fx = facts(git=git(branches=[branch("feat/7", ahead=1), branch("feat/9", unpushed=2, at=ago(10))]),
                   docs={"docs": [], "hidden": [{"path": "secrets/keys.md", "why": "denied path"},
                                                {"path": "docs/link.md", "why": "symlink"}]},
                   testlogs={"runs": [{"name": "unit", "at": ago(1), "ok": False, "commit": "sha-feat/7", "path": "/tmp/log"}]})
        risks = page_of(part("a", tickets=[7], at=ago(0.1)), fx)["risks"]
        self.assertEqual([(r["what"], r["why"]) for r in risks], [
            ("Two sources disagree about A", "the record says planned, the script finds building"),
            ("The newest test run failed", "unit"),
            ("Branch feat/9 has commits that are on no remote", "its last commit is 10 hours old"),
            ("A document is hidden", "symlink")])
        self.assertNotIn("secrets/keys.md", repr(risks))

    def test_risks_of_the_record_and_the_sources(self):
        record = {**part("a", tickets=[7], after=["ghost"]), **part("b", order=2, tickets=[7]), **decision("q", about=["#12"])}
        gh = {"url": None, "prs": [], "issues": [issue(12, state="closed", reason="completed", closedAt=ago(1))]}
        sources = {"github": {"at": NOW, "ok": False, "note": "no token"}, "git": {"at": NOW, "ok": True, "note": None}}
        self.assertEqual([(r["what"], r["why"]) for r in page_of(record, facts(github=gh), sources)["risks"]], [
            ("A question may be answered already", "question q: Ticket #12 is closed."),
            ("Could not read GitHub", "no token"),
            ("A part needs a part that is not in the record", "A names ghost"),
            ("Ticket #7 is named by two parts", "A and B")])

    def test_an_adapter_that_is_switched_on_but_gives_nothing_is_a_risk(self):
        board = {"board.json": {"projectBoard": 1, "name": "Demo", "adapters": {"lists": {"on": True}, "reports": {"on": False}}}}
        page = page_of(board, facts())
        self.assertEqual([(r["what"], r["why"]) for r in page["risks"]], [("Could not read checklists", "no facts")])
        notes = {s["name"]: s["note"] for s in page["meta"]["sources"]}
        self.assertEqual((notes["lists"], notes["reports"], notes["git"]), ("no facts", "switched off in the record", None))


class RecordBehind(base.BoardTest):
    def test_a_branch_that_moved_long_after_the_record(self):
        page = page_of(part("a", tickets=[7]), facts(git=git(branches=[branch("feat/7", at=ago(3))])))
        self.assertEqual(page["meta"]["recordBehind"], {"since": ago(3), "what": "Branch feat/7 moved after the last record entry."})
        self.assertEqual([r["what"] for r in page["risks"]], ["The record is behind"])

    def test_the_check_stamp_ends_it_and_a_worktree_counts_too(self):
        record = part("a", tickets=[7])
        moved = facts(git=git(worktrees=[tree("feat/7", movedAt=ago(0.5))]))
        self.assertEqual(page_of(record, moved)["meta"]["recordBehind"],
                         {"since": ago(0.5), "what": "Worktree of branch feat/7 moved after the last record entry."})
        stamped = facts(git=moved["git"], **{"_checks": {"*": ago(0.1)}})
        self.assertIsNone(page_of(record, stamped)["meta"]["recordBehind"])
        ahead = facts(git=moved["git"], **{"_checks": {"*": ago(-24)}})  # stamped while the clock was ahead
        self.assertIsNotNone(page_of(record, ahead)["meta"]["recordBehind"])