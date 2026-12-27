"""combine.build: states, steps, bugs, conflicts, waiting, guesses, decided, now and odd input."""

from datetime import datetime, timedelta, timezone

from engine import combine
from tests import base

NOW_AT = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)
NOW = NOW_AT.isoformat()
KEYS = ("meta", "waiting", "guesses", "carrying", "decided", "lanes", "parts", "architecture", "now", "changes", "smaller",
        "risks", "lists", "tests", "notes", "docs")


def ago(hours):
    """ISO text some hours before now; a negative number of hours is after now."""
    return (NOW_AT - timedelta(hours=hours)).isoformat()


def part(pid, **extra):
    """The record entry of one part."""
    return {"parts/%s.json" % pid: dict({
        "id": pid, "name": pid.capitalize(), "lane": "core", "order": 1, "after": [], "goal": "the goal of " + pid,
        "state": "planned", "steps": [], "tickets": [], "branches": [], "plan": None, "bug": None, "at": ago(100)}, **extra)}


def decision(qid, **extra):
    """The record entry of one question."""
    return {"decisions/%s.json" % qid: dict({
        "id": qid, "kind": "decision", "ask": "question " + qid, "explain": "x" * 50, "terms": {}, "options": [], "steps": [],
        "pick": "", "because": "", "adviceFrom": None, "undo": None, "blocks": [], "about": [], "asked": ago(1),
        "by": "terminal", "state": "waiting", "answer": None, "home": None, "doneAt": None, "why": None, "missing": []}, **extra)}


def issue(number, **extra):
    """One issue as the github adapter gives it."""
    return dict({"number": number, "title": "issue %d" % number, "state": "open", "reason": None, "labels": [], "createdAt": ago(48),
                 "updatedAt": ago(1), "closedAt": None, "parent": None, "blockedBy": [], "excerpt": "",
                 "url": "https://github.com/example/demo/issues/%d" % number}, **extra)


def pull(number, **extra):
    """One pull request as the github adapter gives it."""
    return dict({"number": number, "title": "pr %d" % number, "state": "open", "draft": False, "branch": "feat/%d" % number, "closes": [],
                 "createdAt": ago(30), "updatedAt": ago(2), "mergedAt": None, "mergeSha": None,
                 "url": "https://github.com/example/demo/pull/%d" % number}, **extra)


def branch(name, **extra):
    """One branch as the git adapter gives it."""
    return dict({"name": name, "sha": "sha-" + name, "at": ago(3), "ahead": 0, "behind": 0, "remote": True, "unpushed": 0}, **extra)


def tree(name, **extra):
    """One worktree as the git adapter gives it."""
    return dict({"path": "/home/someone/work/" + name, "branch": name, "sha": "sha-" + name, "movedAt": ago(1), "dirty": False}, **extra)


def git(**extra):
    """Git facts with nothing in them yet."""
    return dict({"branches": [], "worktrees": [], "tags": [], "commits24h": 0, "merges24h": 0}, **extra)


def facts(**extra):
    """The facts of a project: every adapter answered, with nothing in it yet."""
    return dict({"git": git(), "agents": {"agents": []}, "testlogs": {"runs": []}, "docs": {"docs": [], "hidden": []},
                 "github": {"repo": "example/demo", "private": False, "url": "https://github.com/example/demo", "issues": [], "prs": []}}, **extra)


def healthy(*names):
    """Sources that were read without trouble just now."""
    return {name: {"at": NOW, "ok": True, "note": None} for name in (names or ("git", "github", "agents", "docs", "testlogs"))}


def page_of(record, fx=None, sources=None, before=None):
    """The page of a project."""
    return combine.build(record, fx or facts(), sources or healthy(), before, NOW)[0]


def row_of(record, fx=None, pid="a"):
    """The row of one part."""
    return next(p for p in page_of(record, fx)["parts"] if p["id"] == pid)


class States(base.BoardTest):
    def test_nothing_found_keeps_the_written_state(self):
        row = row_of(part("a", state="researched"))
        self.assertEqual((row["state"], row["stateNote"], row["evidence"]), ("researched", None, "the record says researched"))

    def test_draft_pull_request_is_building_and_an_open_one_is_in_review(self):
        self.assertEqual(row_of(part("a", tickets=[5]), facts(github={"url": None, "issues": [], "prs": [pull(5, draft=True)]}))["state"], "building")
        self.assertEqual(row_of(part("a", tickets=[5]), facts(github={"url": None, "issues": [], "prs": [pull(5)]}))["state"], "in review")

    def test_branch_ahead_is_building_and_a_branch_behind_is_not(self):
        self.assertEqual(row_of(part("a", tickets=[7]), facts(git=git(branches=[branch("feat/7", ahead=3)])))["state"], "building")
        self.assertEqual(row_of(part("a", tickets=[7]), facts(git=git(branches=[branch("feat/7", behind=4)])))["state"], "planned")

    def test_dirty_worktree_is_building_only_while_it_moved_recently(self):
        self.assertEqual(row_of(part("a", tickets=[7]), facts(git=git(worktrees=[tree("feat/7", dirty=True, movedAt=ago(24 * 10))])))["state"], "building")
        self.assertEqual(row_of(part("a", tickets=[7]), facts(git=git(worktrees=[tree("feat/7", dirty=True, movedAt=ago(24 * 20))])))["state"], "planned")

    def test_test_run_on_the_head_commit_is_tested_and_on_another_commit_is_not(self):
        fx = facts(git=git(branches=[branch("feat/7", ahead=2)]), testlogs={"runs": [{"name": "unit", "at": ago(1), "ok": True, "commit": "sha-feat/7", "path": "/tmp/log"}]})
        row = row_of(part("a", tickets=[7]), fx)
        self.assertEqual((row["state"], row["tests"]), ("tested", "passed"))
        fx["testlogs"]["runs"][0]["commit"] = "another-sha"
        row = row_of(part("a", tickets=[7]), fx)
        self.assertEqual((row["state"], row["tests"]), ("building", None))

    def test_tickets_closed_as_completed_finish_a_part_and_not_planned_ones_do_not(self):
        gh = {"url": None, "prs": [], "issues": [issue(7, state="closed", reason="completed", closedAt=ago(5))]}
        self.assertEqual(row_of(part("a", tickets=[7]), facts(github=gh))["state"], "completed")
        gh["issues"] = [issue(7, state="closed", reason="not_planned", closedAt=ago(5))]
        self.assertEqual(row_of(part("a", tickets=[7]), facts(github=gh))["state"], "planned")

    def test_an_open_pull_request_keeps_a_finished_part_from_being_completed(self):
        gh = {"url": None, "issues": [issue(7, state="closed", reason="completed", closedAt=ago(5))], "prs": [pull(9, branch="feat/other", closes=[7])]}
        self.assertEqual(row_of(part("a", tickets=[7]), facts(github=gh))["state"], "in review")

    def test_every_step_done_finishes_a_part_and_one_open_step_does_not(self):
        self.assertEqual(row_of(part("a", steps=[{"name": "one", "done": ago(9)}, {"name": "two", "done": ago(8)}]))["state"], "completed")
        self.assertEqual(row_of(part("a", steps=[{"name": "one", "done": ago(9)}, {"name": "two"}]))["state"], "planned")

    def test_a_tag_after_the_merge_makes_it_released_and_an_older_tag_does_not(self):
        gh = {"url": None, "issues": [], "prs": [pull(5, state="merged", mergedAt=ago(20))]}
        record = part("a", tickets=[5], steps=[{"name": "one", "done": ago(30)}])
        row = row_of(record, facts(github=gh, git=git(tags=[{"name": "0.3.0", "at": ago(2), "sha": "t"}])))
        self.assertEqual((row["state"], row["stateNote"]), ("released", "in version 0.3.0"))
        row = row_of(record, facts(github=gh, git=git(tags=[{"name": "0.2.0", "at": ago(40), "sha": "t"}])))
        self.assertEqual((row["state"], row["stateNote"]), ("completed", None))

    def test_merged_pull_request_with_work_left_is_merged_partly(self):
        gh = {"url": None, "issues": [], "prs": [pull(5, state="merged", mergedAt=ago(4))]}
        row = row_of(part("a", tickets=[5], steps=[{"name": "one"}]), facts(github=gh))
        self.assertEqual((row["state"], row["stateNote"]), ("merged", "partly merged"))
        row = row_of(part("a", tickets=[5], steps=[{"name": "one", "done": ago(4)}]), facts(github=gh))
        self.assertEqual((row["state"], row["stateNote"]), ("completed", None))

    def test_merged_pull_request_with_work_going_on_is_building(self):
        gh = {"url": None, "issues": [], "prs": [pull(5, state="merged", mergedAt=ago(4))]}
        fx = facts(github=gh, git=git(branches=[branch("feat/5", ahead=2)]))
        self.assertEqual(row_of(part("a", tickets=[5], steps=[{"name": "one"}]), fx)["state"], "building")

    def test_steps_are_done_now_and_next(self):
        row = row_of(part("a", steps=[{"name": "one", "done": ago(2)}, {"name": "two"}, {"name": "three", "ticket": 7}]))
        self.assertEqual([s["state"] for s in row["steps"]], ["done", "now", "next"])


class Disagreements(base.BoardTest):
    def test_record_says_planned_and_the_script_finds_building(self):
        fx = facts(git=git(branches=[branch("feat/7", ahead=1)]))
        self.assertEqual(row_of(part("a", tickets=[7]), fx)["conflict"], "the record says planned, the script finds building")
        self.assertIsNone(row_of(part("a", tickets=[7], state="approved"), fx)["conflict"])

    def test_merged_but_its_ticket_is_open(self):
        gh = {"url": None, "issues": [issue(5)], "prs": [pull(6, state="merged", mergedAt=ago(3), closes=[5])]}
        row = row_of(part("a", tickets=[5], steps=[{"name": "one"}], state="approved"), facts(github=gh))
        self.assertEqual(row["conflict"], "merged, but ticket #5 is still open")

    def test_plan_that_is_not_the_confirmed_one(self):
        docs = {"docs": [{"id": "d", "title": "Plan", "purpose": "plan", "line": "", "path": "docs/plan.md", "ref": "main",
                          "blob": "bbbbbbbb", "updated": ago(1), "risky": False}], "hidden": []}
        self.assertEqual(row_of(part("a", plan="main:docs/plan.md@aaaaaaaa"), facts(docs=docs))["conflict"],
                         "the plan plan.md is not the one that was confirmed")
        docs["docs"][0]["blob"] = "aaaaaaaa"
        self.assertIsNone(row_of(part("a", plan="main:docs/plan.md@aaaaaaaa"), facts(docs=docs))["conflict"])

    def test_bug_in_the_record_and_bug_from_an_open_issue(self):
        row = row_of(part("a", tickets=[7], bug={"what": "crashes", "since": ago(3), "ticket": 7}))
        self.assertEqual((row["bug"]["what"], row["bug"]["since"], row["bug"]["label"], row["bug"]["url"]),
                         ("crashes", ago(3), "#7", "https://github.com/example/demo/issues/7"))
        gh = {"url": None, "prs": [], "issues": [issue(8, labels=["bug"], parent=7), issue(9, labels=["bug"], excerpt="fixes #7")]}
        self.assertEqual(row_of(part("a", tickets=[7]), facts(github=gh))["bug"]["what"], "issue 8")
        gh["issues"] = [issue(8, labels=["bug"], parent=99)]
        self.assertIsNone(row_of(part("a", tickets=[7]), facts(github=gh))["bug"])


class Waiting(base.BoardTest):
    def test_blockers_first_more_of_them_first_then_the_oldest(self):
        record = {}
        for item in (decision("q-old", asked=ago(50), blocks=["a"]), decision("q-two", asked=ago(2), blocks=["a", "b"]),
                     decision("q-none", asked=ago(100)), decision("q-one", asked=ago(3), blocks=["b"])):
            record.update(item)
        self.assertEqual([w["id"] for w in page_of(record)["waiting"]], ["q-two", "q-old", "q-one", "q-none"])

    def test_blocks_and_about_become_words_and_links(self):
        record = {**part("a", name="Alpha"), **decision("q", blocks=["a", "#12", "main:docs/plan.md@aaaaaaaa"],
                                                        about=["#12", "main:docs/plan.md@aaaaaaaa", "notes"], home="#12")}
        item = page_of(record)["waiting"][0]
        self.assertEqual(item["blocks"], ["Alpha", "#12", "plan.md"])
        self.assertEqual(item["about"][0], {"label": "#12", "url": "https://github.com/example/demo/issues/12"})
        self.assertEqual(item["about"][1], {"label": "plan.md", "url": "https://github.com/example/demo/blob/main/docs/plan.md"})
        self.assertEqual(item["about"][2], {"label": "notes", "url": None})
        self.assertEqual(item["source"]["url"], "https://github.com/example/demo/issues/12")

    def test_full_old_and_maybe_answered(self):
        record = decision("q", asked=ago(30), missing=["explain"], about=["#12"])
        gh = {"url": None, "prs": [], "issues": [issue(12, state="closed", reason="completed", closedAt=ago(1))]}
        item = page_of(record, facts(github=gh))["waiting"][0]
        self.assertEqual((item["full"], item["missing"], item["old"], item["maybeAnswered"]),
                         (False, ["explain"], True, "Ticket #12 is closed."))
        self.assertFalse(page_of(record, facts(**{"_checks": {"q": ago(1)}}))["waiting"][0]["old"])


class Decided(base.BoardTest):
    def test_record_words_win_and_every_entry_comes_once_newest_first(self):
        record = {**decision("q1", state="answered", ask="record ask", home="#12",
                             answer={"option": "a", "words": "yes", "at": ago(5), "by": "terminal"}),
                  **decision("q2", state="done", answer={"option": None, "words": "done it", "at": ago(2), "by": "terminal"})}
        adapter = {"decided": [{"id": "q1", "ask": "adapter ask", "words": "adapter words", "at": ago(4), "label": "notes", "url": None},
                               {"id": "x1", "ask": "other", "words": None, "at": ago(3), "label": "docs/a.md", "url": None},
                               {"id": "x2", "ask": "third", "words": None, "at": ago(1), "label": "docs/a.md", "url": None}]}
        rows = page_of(record, facts(decisions=adapter))["decided"]
        self.assertEqual([d["id"] for d in rows], ["x2", "q2", "x1", "q1"])
        self.assertEqual((rows[-1]["ask"], rows[-1]["words"]), ("record ask", "yes"))

    def test_closed_tickets_under_a_map_issue_are_decisions(self):
        gh = {"url": "https://github.com/example/demo", "prs": [], "issues": [
            issue(1, labels=["wayfinder:map"]),
            issue(2, state="closed", reason="completed", closedAt=ago(3), parent=1, title="Use blue signs"),
            issue(3, state="closed", reason="not_planned", closedAt=ago(3), parent=1),
            issue(4, state="closed", reason="completed", closedAt=ago(2), title="Unrelated")]}
        rows = page_of({}, facts(github=gh))["decided"]
        self.assertEqual([(d["id"], d["ask"], d["words"]) for d in rows], [("ticket-2", "Use blue signs", None)])
        self.assertEqual(rows[0]["home"]["url"], "https://github.com/example/demo/issues/2")


class Guesses(base.BoardTest):
    def test_tickets_that_may_wait_for_the_owner(self):
        gh = {"url": "https://github.com/example/demo", "prs": [], "issues": [
            issue(1, labels=["ready-for-human"]), issue(2, labels=["wayfinder:grilling"]), issue(3, title="OWNER must look"),
            issue(4, labels=["ready-for-human"], blockedBy=[9]), issue(5, labels=["ready-for-human"], state="closed", reason="completed"),
            issue(6, labels=["bug"])]}
        self.assertEqual([g["label"] for g in page_of({}, facts(github=gh))["guesses"]], ["#1", "#2", "#3"])

    def test_dismissed_guesses_and_tickets_a_question_names_are_left_out(self):
        gh = {"url": "https://github.com/example/demo", "prs": [], "issues": [issue(1, labels=["ready-for-human"]), issue(2, labels=["ready-for-human"])]}
        record = {**{"guesses/one.json": {"key": "#1", "why": "no", "at": ago(5), "by": "terminal"},
                     "guesses/two.json": {"key": "note-two", "why": "no", "at": ago(5), "by": "terminal"}},
                  **decision("q", about=["#2"])}
        adapter = {"guesses": [{"key": "note-one", "title": "A note", "why": "w", "label": "notes", "url": None},
                               {"key": "note-two", "title": "Dismissed", "why": "w", "label": None, "url": None}]}
        self.assertEqual([g["title"] for g in page_of(record, facts(github=gh, guesses=adapter))["guesses"]], ["A note"])


class Now(base.BoardTest):
    def test_one_row_per_part_at_work_and_one_for_work_of_no_part(self):
        record = {**part("a", tickets=[7], steps=[{"name": "one", "done": ago(5)}, {"name": "two"}]),
                  **part("b", tickets=[8], order=2, goal="x" * 120)}
        fx = facts(agents={"agents": [{"tool": "claude", "cwd": "/home/someone/work/feat/7", "branch": "feat/7", "status": "working", "movedAt": ago(0.2)},
                                      {"tool": "codex", "cwd": "/w", "branch": "feat/8", "status": "waiting", "movedAt": ago(0.1)}]},
                   git=git(worktrees=[tree("other", movedAt=ago(0.05))]))
        rows = {r["part"]: r for r in page_of(record, fx)["now"]}
        self.assertEqual((rows["a"]["what"], rows["a"]["state"], rows["a"]["who"]), ("two", "working", "claude"))
        self.assertEqual((rows["b"]["state"], len(rows["b"]["what"])), ("waiting for a test run", 90))
        self.assertEqual((rows[None]["what"], rows[None]["branch"]), ("Work on other", "other"))

    def test_silent_and_paused(self):
        agent = {"tool": "claude", "cwd": "/w", "branch": "feat/7", "status": "working", "movedAt": ago(2)}
        self.assertEqual(page_of(part("a", tickets=[7]), facts(agents={"agents": [agent]}))["now"][0]["state"], "silent")
        agent.update(status="idle", movedAt=ago(0.1))
        fx = facts(agents={"agents": [agent]}, git=git(worktrees=[tree("feat/7", movedAt=ago(0.1))]))
        self.assertEqual(page_of(part("a", tickets=[7]), fx)["now"][0]["state"], "paused")

    def test_a_finished_part_at_rest_gives_no_row_but_one_with_an_agent_at_work_keeps_it(self):
        gh = {"url": None, "issues": [issue(7, state="closed", reason="completed", closedAt=ago(5))], "prs": []}
        agent = {"tool": "claude", "cwd": "/w", "branch": "feat/7", "status": "working", "movedAt": ago(2)}
        self.assertEqual(page_of(part("a", tickets=[7]), facts(github=gh, agents={"agents": [agent]}))["now"], [])
        agent.update(movedAt=ago(0.1))
        rows = page_of(part("a", tickets=[7]), facts(github=gh, agents={"agents": [agent]}))["now"]
        self.assertEqual([(r["part"], r["state"]) for r in rows], [("a", "working")])


class Links(base.BoardTest):
    def test_github_links_use_the_branch_without_the_remote_and_quote_the_path(self):
        docs = {"docs": [{"id": "doc", "title": "Doc", "purpose": "guide", "line": None, "path": "docs/with space.md",
                          "ref": "origin/dev", "blob": "b1", "updated": None, "risky": False}], "hidden": []}
        decided = {"decided": [{"id": "q1", "ask": "ask", "words": None, "at": ago(1), "label": "spec",
                                "path": "docs/spec.md", "ref": "origin/dev"}]}
        record = {**part("a", plan="origin/dev:docs/plan one.md@aaaaaaaa"),
                  **part("b", order=2, plan="docs/build-specs:docs/plan two.md@bbbbbbbb"),
                  **decision("q2", home="origin/dev:docs/home.md@aaaaaaaa")}
        page = page_of(record, facts(docs=docs, decisions=decided))
        rows = {r["id"]: r for r in page["parts"]}
        self.assertEqual(rows["a"]["links"][0]["url"], "https://github.com/example/demo/blob/dev/docs/plan%20one.md")
        self.assertEqual(rows["b"]["links"][0]["url"],
                         "https://github.com/example/demo/blob/docs/build-specs/docs/plan%20two.md")
        self.assertEqual([d["url"] for d in page["docs"] if d["id"] == "doc"],
                         ["https://github.com/example/demo/blob/dev/docs/with%20space.md"])
        self.assertEqual([d["home"]["url"] for d in page["decided"] if d["id"] == "q1"],
                         ["https://github.com/example/demo/blob/dev/docs/spec.md"])
        self.assertEqual(page["waiting"][0]["source"]["url"], "https://github.com/example/demo/blob/dev/docs/home.md")


class OddInput(base.BoardTest):
    def test_empty_input_gives_every_key_and_empty_lists(self):
        page = combine.build({}, {}, {}, None, NOW)[0]
        self.assertEqual(sorted(page), sorted(KEYS))
        self.assertEqual([page[k] for k in KEYS if k not in ("meta", "smaller")], [[]] * 14)
        self.assertTrue(all(not s["ok"] and s["at"] is None for s in page["meta"]["sources"]))
        self.assertEqual(combine.build(None, None, None, None, NOW)[0]["parts"], [])

    def test_cycle_in_after_and_an_id_that_does_not_exist(self):
        rows = {r["id"]: r for r in page_of({**part("a", after=["b", "ghost"]), **part("b", after=["a"], order=2)})["parts"]}
        self.assertEqual((rows["a"]["after"], rows["b"]["after"]), (["b"], ["a"]))

    def test_a_ticket_that_is_a_pull_request_number(self):
        gh = {"url": None, "issues": [], "prs": [pull(5, state="merged", mergedAt=ago(2))]}
        self.assertEqual(page_of(part("a", tickets=[5], steps=[{"name": "one"}]), facts(github=gh))["parts"][0]["state"], "merged")

    def test_parts_come_lane_after_lane_in_order(self):
        board = {"board.json": {"projectBoard": 1, "name": "Demo", "lanes": [{"id": "core", "name": "Core", "serial": True},
                                                                          {"id": "side", "name": "Side", "serial": False}]}}
        page = page_of({**board, **part("b", order=2), **part("a", order=1), **part("c", lane="side", order=1)})
        self.assertEqual([p["id"] for p in page["parts"]], ["a", "b", "c"])
        self.assertEqual(([l["id"] for l in page["lanes"]], page["meta"]["project"]), (["core", "side"], "Demo"))

    def test_no_path_of_the_machine_reaches_the_page(self):
        fx = facts(git=git(branches=[branch("feat/7")], worktrees=[tree("feat/7", dirty=True)], commits24h=3),
                   agents={"agents": [{"tool": "claude", "cwd": "/home/someone/work/feat/7", "branch": "feat/7", "status": "working", "movedAt": ago(0.1)}]},
                   testlogs={"runs": [{"name": "unit", "at": ago(1), "ok": False, "commit": "sha-feat/7", "path": "/home/someone/logs/unit.log"}]})
        page = page_of(part("a", tickets=[7]), fx)
        self.assertNotIn("/home/someone", repr(page))
        import os
        from engine import project, render
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        render.write(found, page, {}, fx)
        data_root = os.path.join(found.site_dir, "data")
        for root, _dirs, names in os.walk(data_root):
            for name in names:
                path = os.path.join(root, name)
                with open(path, "r", encoding="utf-8", errors="ignore") as handle:
                    self.assertNotIn("/home/someone", handle.read(), path)