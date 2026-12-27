"""The architecture page: counting steps, layers of components, settings and what the pages write."""
import io, json, os, sys
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests import base
from tests.joined_base import read_assign
from engine import boardjson, cli_ops, combine, items

NOW_AT = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)
NOW = NOW_AT.isoformat()


def ago(hours):
    """ISO text some hours before now; a negative number of hours is after now."""
    return (NOW_AT - timedelta(hours=hours)).isoformat()


def part(pid, **extra):
    """The record entry of one part."""
    return {"parts/%s.json" % pid: dict({
        "id": pid, "name": pid.capitalize(), "lane": "core", "order": 1, "after": [], "goal": "the goal of " + pid,
        "state": "planned", "steps": [], "tickets": [], "branches": [], "plan": None, "bug": None, "at": ago(100)}, **extra)}


def issue(number, **extra):
    """One issue as the github adapter gives it."""
    return dict({"number": number, "title": "issue %d" % number, "state": "open", "reason": None, "labels": [], "createdAt": ago(48),
                 "updatedAt": ago(1), "closedAt": None, "parent": None, "blockedBy": [], "excerpt": "",
                 "url": "https://github.com/example/demo/issues/%d" % number}, **extra)


def facts(**extra):
    """The facts of a project: every adapter answered, with nothing in it yet."""
    return dict({"git": {"branches": [], "worktrees": [], "tags": []}, "agents": {"agents": []}, "testlogs": {"runs": []},
                 "docs": {"docs": [], "hidden": []},
                 "github": {"repo": "example/demo", "private": False, "url": "https://github.com/example/demo",
                            "issues": [], "prs": []}}, **extra)


def healthy(*names):
    """Sources that were read without trouble just now."""
    return {name: {"at": NOW, "ok": True, "note": None} for name in (names or ("git", "github", "agents", "docs", "testlogs"))}


def settings(architecture):
    """A record board.json that carries the architecture, [] for none, other input for broken."""
    board = {"projectBoard": 1, "name": "Demo"}
    if architecture is not None:
        board["architecture"] = architecture
    return {"board.json": board}


def layer(lid="surface", name="What people use", comps=None):
    return {"id": lid, "name": name, "components": comps if comps is not None else []}


def comp(cid, name=None, **extra):
    return dict({"id": cid, "name": name or cid, "what": "what %s does" % cid, "parts": [], "inUse": False, "docs": []}, **extra)


def page_of(record, fx=None):
    return combine.build(record, fx or facts(), healthy(), None, NOW)[0]


def arch_of(record, fx=None):
    return page_of(record, fx)["architecture"]


def comp_of(record, fx=None):
    return arch_of(record, fx)[0]["components"][0]


class Counting(base.BoardTest):
    def test_percent_rounds_down(self):
        steps = [{"name": "one", "done": ago(2)}, {"name": "two", "done": ago(1)}, {"name": "three"}]
        record = {**settings([layer(comps=[comp("counter", parts=["a"])])]), **part("a", steps=steps)}
        row = comp_of(record)
        self.assertEqual((row["done"], row["total"], row["percent"]), (2, 3, 66))
        many = [{"name": "s%03d" % i, "done": ago(1)} for i in range(199)] + [{"name": "s199"}]
        row = comp_of({**settings([layer(comps=[comp("counter", parts=["a"])])]), **part("a", steps=many)})
        self.assertEqual((row["done"], row["total"], row["percent"]), (199, 200, 99))

    def test_plan_steps_do_not_count(self):
        steps = [{"name": "one", "done": ago(2)}, {"name": "sketch", "plan": True}, {"name": "dig", "plan": False}]
        record = {**settings([layer(comps=[comp("counter", parts=["a"])])]), **part("a", steps=steps)}
        self.assertEqual([s["counted"] for s in page_of(record)["parts"][0]["steps"]], [True, None, False])
        self.assertEqual((comp_of(record)["done"], comp_of(record)["total"], comp_of(record)["percent"]), (1, 2, 50))

    def test_a_done_step_counts_only_when_its_ticket_is_closed_as_completed(self):
        gh = {"repo": "example/demo", "url": "https://github.com/example/demo", "private": False, "prs": [],
              "issues": [issue(645, title="Still broken")]}
        record = {**settings([layer(comps=[comp("counter", name="Counting", parts=["a"])])]),
                  **part("a", steps=[{"name": "one", "done": ago(2), "ticket": "#645"}])}
        NOT_DONE = "A finished step has a ticket that is not completed"
        for state, reason in (("open", None), ("closed", "not_planned"), ("closed", "duplicate")):
            gh["issues"][0].update(state=state, reason=reason, closedAt=None if state == "open" else ago(1))
            page = page_of(record, facts(github=gh))
            self.assertEqual(page["parts"][0]["steps"][0]["counted"], False, (state, reason))
            risks = [r for r in page["risks"] if r["what"] == NOT_DONE]
            self.assertEqual(len(risks), 1, (state, reason))
            self.assertEqual((risks[0]["why"], risks[0]["label"], risks[0]["url"]),
                             ("A: one", "#645 Still broken", "https://github.com/example/demo/issues/645"))
        for reason in ("completed", "reopened", None):
            gh["issues"][0].update(state="closed", reason=reason, closedAt=ago(1))
            page = page_of(record, facts(github=gh))
            self.assertEqual(page["parts"][0]["steps"][0]["counted"], True, reason)
            self.assertEqual([r for r in page["risks"] if r["what"] == NOT_DONE], [])
        gh["issues"] = []
        self.assertEqual(page_of(record, facts(github=gh))["parts"][0]["steps"][0]["counted"], True)

    def test_a_part_twice_in_one_component_counts_once(self):
        record = {**settings([layer(comps=[comp("counter", parts=["a", "a"])])]), **part("a", steps=[{"name": "one", "done": ago(2)}])}
        row = comp_of(record)
        self.assertEqual((row["parts"], row["done"], row["total"]), (["a"], 1, 1))

    def test_an_unknown_part_gives_one_risk_and_is_left_out(self):
        record = {**settings([layer(comps=[comp("counter", name="Counting", parts=["a", "ghost"])])]), **part("a")}
        page = page_of(record)
        self.assertEqual(page["architecture"][0]["components"][0]["parts"], ["a"])
        risks = [r for r in page["risks"] if r["what"] == "The architecture names a part that is not in the record"]
        self.assertEqual(len(risks), 1)
        self.assertEqual(risks[0]["why"], "Counting: ghost")

    def test_only_plan_steps_give_no_percent(self):
        record = {**settings([layer(comps=[comp("counter", parts=["a"])])]),
                  **part("a", steps=[{"name": "one", "plan": True}, {"name": "two", "plan": True}])}
        row = comp_of(record)
        self.assertEqual((row["done"], row["total"], row["percent"]), (0, 0, None))

    def test_no_or_broken_architecture_gives_no_error(self):
        self.assertEqual(arch_of(part("a")), [])
        self.assertEqual(arch_of({**settings([]), **part("a")}), [])
        self.assertEqual(arch_of({**settings(None), **part("a")}), [])
        self.assertEqual(arch_of({**settings(["oops", 7]), **part("a")}), [])
        rows = arch_of({**settings([layer(comps=["oops", comp("counter", parts=["a"])])]), **part("a")})
        self.assertEqual(rows[0]["components"][0]["parts"], ["a"])


class Settings(base.BoardTest):
    def test_a_full_architecture_is_kept_and_empty_clears_it(self):
        arch = [layer(comps=[comp("counter", name="Counter", what="counts", parts=["a"], inUse=True, docs=["main:docs/a.md"])])]
        board = boardjson.apply({}, "architecture", arch)
        self.assertEqual(board["architecture"], arch)
        self.assertEqual(boardjson.apply(board, "architecture", [])["architecture"], [])

    def test_refusals_name_the_layer_or_the_component(self):
        for bad in ("no list", [layer(), layer()], 7):
            with self.assertRaises(ValueError):
                boardjson.apply({}, "architecture", bad)
        with self.assertRaises(ValueError) as found:
            boardjson.apply({}, "architecture", [layer(comps=[comp("counter"), comp("counter")])])
        self.assertIn("the component counter is listed twice", str(found.exception))
        with self.assertRaises(ValueError) as found:
            boardjson.apply({}, "architecture", [layer(comps=[comp("Bad Id")])])
        self.assertIn("a component id matches", str(found.exception))
        with self.assertRaises(ValueError) as found:
            boardjson.apply({}, "architecture", [layer(comps=[comp("counter", parts="a")])])
        self.assertIn("the parts of component counter must be a list", str(found.exception))
        with self.assertRaises(ValueError) as found:
            boardjson.apply({}, "architecture", [layer(lid="Bad Id")])
        self.assertIn("a layer id matches", str(found.exception))
        with self.assertRaises(ValueError):
            boardjson.apply({}, "architecture", [layer(comps=[dict(comp("counter"), name="")])])

    def test_the_field_is_a_setting_of_board_json(self):
        self.assertIn("architecture", boardjson.FIELDS)
        with self.assertRaises(ValueError):
            boardjson.apply({}, "nonexistent", 1)


class SavedAgain(base.BoardTest):
    def read(self, path):
        if not hasattr(self, "_record"):
            self._record = part("part", steps=[{"name": "one", "done": ago(1), "ticket": 5},
                                               {"name": "two", "plan": True, "ticket": 6},
                                               {"name": "three", "ticket": 7}])["parts/part.json"]
        return self._record

    class Store:
        def all(self, prefix):
            return {}

    def save_part(self, steps):
        raw = {"id": "part", "name": "P", "steps": steps}
        changes, _lines = cli_ops.compute(None, self.Store(), "part", {"raw": raw}, "tester", self.read)
        return changes["parts/part.json"]

    def marks(self, steps):
        return [(bool(s.get("done")), s.get("ticket"), s.get("plan")) for s in steps]

    def test_plan_and_done_survive_saving_the_part_again(self):
        new = self.save_part(["one", "two", "three"])
        # two and three keep no ticket: a step keeps the ticket only with the done it keeps by name
        self.assertEqual(self.marks(new["steps"]), [(True, 5, None), (False, None, True), (False, None, None)])

    def test_a_step_that_keeps_its_done_by_name_also_keeps_the_old_ticket(self):
        # three keeps no ticket: it has no done to keep, the ticket goes with the done
        self.assertEqual(self.marks(self.save_part(["three"])["steps"]), [(False, None, None)])
        new = self.save_part([{"name": "one", "ticket": 9}])
        self.assertEqual(self.marks(new["steps"]), [(True, 9, None)])
        new = self.save_part(["  one  "])  # the names match stripped, so the marks survive
        self.assertEqual(self.marks(new["steps"]), [(True, 5, None)])

    def test_a_step_that_names_plan_false_loses_it(self):
        new = self.save_part([{"name": "one"}, {"name": "two", "plan": False}])
        self.assertIsNone(new["steps"][1].get("plan"))
        new = self.save_part([{"name": " three ", "plan": False}])
        self.assertEqual(self.marks(new["steps"]), [(False, None, None)])

    def test_two_steps_with_the_same_name_are_refused(self):
        with self.assertRaises(ValueError) as found:
            items.part({"id": "part", "name": "P", "steps": [{"name": "one"}, {"name": " One "}]}, NOW, "tester")
        self.assertEqual(str(found.exception), "Two steps are called One. Give each step its own name.")
        with self.assertRaises(ValueError) as found:
            items.part({"id": "part", "name": "P", "steps": ["four", "Four "]}, NOW, "tester")
        self.assertEqual(str(found.exception), "Two steps are called Four. Give each step its own name.")
        with self.assertRaises(ValueError) as found:
            items.set_field(self.read("parts/part.json"), "steps", ["one", "ONE"])
        self.assertEqual(str(found.exception), "Two steps are called ONE. Give each step its own name.")

    def test_setting_steps_keeps_the_marks_of_text_entries_only(self):
        record = self.read("parts/part.json")
        new = items.set_field(record, "steps", ["one", "two"])
        self.assertEqual(self.marks(new["steps"]), [(True, 5, None), (False, 6, True)])
        for steps in ([{"name": "one"}], [{"name": "one", "ticket": 8}]):
            new = items.set_field(record, "steps", steps)
            self.assertEqual(self.marks(new["steps"]), [(False, steps[0].get("ticket"), None)], steps)

    def test_a_done_step_with_an_open_ticket_still_does_not_count_after_saving_again(self):
        gh = {"repo": "example/demo", "url": "https://github.com/example/demo", "private": False, "prs": [],
              "issues": [issue(645, title="Still broken")]}
        self._record = part("part", steps=[{"name": "one", "done": ago(2), "ticket": "#645"}])["parts/part.json"]
        saved = self.save_part(["one"])  # a plain text keeps the done and the ticket by name
        self.assertEqual(self.marks(saved["steps"]), [(True, "#645", None)])
        page = page_of(part("a", steps=saved["steps"]), facts(github=gh))
        self.assertEqual(page["parts"][0]["steps"][0]["counted"], False)
        self.assertEqual([r["what"] for r in page["risks"] if r["what"].startswith("A finished step has a ticket")],
                         ["A finished step has a ticket that is not completed"])

    def test_a_step_that_is_not_true_or_false_is_refused(self):
        with self.assertRaises(ValueError) as found:
            items.part({"id": "part", "name": "P", "steps": [{"name": "one", "plan": "yes"}]}, NOW, "tester")
        self.assertEqual(str(found.exception), "plan of a step must be true or false.")
        with self.assertRaises(ValueError):
            items.part({"id": "part", "name": "P", "steps": [{"name": "one", "plan": 1}]}, NOW, "tester")


class FullFlow(base.BoardTest):
    def test_setup_set_and_sync_write_the_architecture_files(self):
        from engine import cli, project as P, setup, sync
        repo = self.repo()
        setup.run(repo)
        found = P.find(repo)

        def save(args, stdin=None):
            old_cwd, old_in, old_out = os.getcwd(), sys.stdin, sys.stdout
            os.chdir(repo)
            sys.stdin, sys.stdout = io.StringIO(stdin or ""), io.StringIO()
            try:
                with mock.patch.object(sync, "wake", lambda _found: None):
                    code = cli.main([str(arg) for arg in args])
                return code, sys.stdout.getvalue().strip()
            finally:
                os.chdir(old_cwd)
                sys.stdin, sys.stdout = old_in, old_out

        code, out = save(["part", "-"], stdin=json.dumps({
            "id": "engine", "name": "Engine", "lane": "core", "goal": "The engine of it", "state": "planned",
            "steps": [{"name": "Frame", "done": ago(1)}, {"name": "Pistons"}]}))
        self.assertEqual(code, 0, out)
        arch = [layer("runs-on", "What it runs on", [comp("engine-core", name="Engine core", parts=["engine"], inUse=True,
                                                      docs=["main:docs/guide.md"])])]
        code, out = save(["set", "board", "architecture:=" + json.dumps(arch)])
        self.assertEqual(code, 0, out)
        result = sync.sync(found, "tester")
        self.assertFalse(result.get("skipped"), result)
        site = found.site_dir
        self.assertTrue(os.path.isfile(os.path.join(site, "architecture.html")))
        with open(os.path.join(site, "architecture.html"), encoding="utf-8") as handle:
            self.assertIn('data-page="architecture"', handle.read())
        rows = read_assign(os.path.join(site, "data", "architecture.js"), "architecture")
        row = rows[0]["components"][0]
        self.assertEqual((row["id"], row["parts"], row["inUse"], row["done"], row["total"], row["percent"]),
                         ("engine-core", ["engine"], True, 1, 2, 50))
        self.assertEqual(row["docs"], [{"label": "guide.md", "url": None}])
        day = read_assign(os.path.join(site, "days", __import__("datetime").date.today().isoformat(),
                                       "data", "architecture.js"), "architecture")
        self.assertEqual(day, rows)


if __name__ == "__main__":
    import unittest
    unittest.main()
