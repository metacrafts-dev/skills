"""Tests for engine.items."""
import unittest

from tests.base import BoardTest, fake

from engine import items

NOW = "2026-01-02T10:00:00+00:00"


def full_decision(**extra):
    raw = {
        "kind": "decision", "id": "choose-store",
        "ask": "Which store should hold the record?",
        "explain": "The record must live on a branch so every worktree sees the same board and history.",
        "options": [
            {"id": "a", "do": "Use a git branch", "gain": "history and sync", "cost": "more git calls"},
            {"id": "b", "do": "Use a file", "gain": "simple to read", "cost": "no history"},
        ],
        "pick": "a", "because": "every worktree needs the same record and audit trail", "undo": "easy",
    }
    raw.update(extra)
    return raw


class ItemsTest(BoardTest):
    def test_valid_decision_has_no_missing(self):
        item, missing = items.ask(full_decision(), {}, NOW, "tester")
        self.assertEqual(item["id"], "choose-store")
        self.assertEqual(item["kind"], "decision")
        self.assertEqual(item["state"], "waiting")
        self.assertEqual(item["asked"], NOW)
        self.assertEqual(item["by"], "tester")
        self.assertEqual(missing, [])
        self.assertEqual(item["missing"], [])
        self.assertEqual(item["options"][0]["id"], "a")

    def test_ask_generates_id_and_keeps_explanations(self):
        raw = full_decision(id=None, ask="Pick a lane?", terms={"Lane": "one line of work"})
        item, missing = items.ask(raw, {}, NOW, "tester")
        self.assertEqual(item["id"], "pick-a-lane")
        self.assertEqual(item["terms"]["Lane"], "one line of work")
        self.assertEqual(missing, [])

    def test_invalid_json_object_bad_id_and_secret_are_refused(self):
        with self.assertRaises(ValueError):
            items.ask([], {}, NOW, "tester")
        with self.assertRaises(ValueError):
            items.ask(full_decision(id="Bad Id!"), {}, NOW, "tester")
        token = fake("ghp_", "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5")
        with self.assertRaises(ValueError) as caught:
            items.ask(full_decision(explain="A long enough explanation with a token " + token), {}, NOW, "tester")
        self.assertIn("secret", str(caught.exception).lower())

    def test_missing_fields_for_decision(self):
        raw = full_decision(explain="short", options=[{"id": "a", "do": "one", "gain": "", "cost": "c"}],
                            pick="", because="", undo=None)
        item, missing = items.ask(raw, {}, NOW, "tester")
        self.assertIn("explain", missing)
        self.assertIn("options", missing)
        self.assertIn("option a gain", missing)
        self.assertNotIn("option a cost", missing)
        self.assertIn("pick", missing)
        self.assertIn("because", missing)
        self.assertIn("undo", missing)

    def test_missing_codes_and_short_forms_and_known_words(self):
        raw = full_decision(
            ask="Which FOO path keeps Q1.2 and #12 clear, with API and ID?",
            explain="A long enough explanation about FOO and Q1.2 and #12 and BAR that clears forty characters.",
            terms={"BAR": "a known local word"},
        )
        item, missing = items.ask(raw, {"FOO": "a known global word"}, NOW, "tester")
        self.assertIn("Q1.2", missing)
        self.assertIn("#12", missing)
        self.assertNotIn("FOO", missing)
        self.assertNotIn("BAR", missing)
        self.assertNotIn("API", missing)
        self.assertNotIn("ID", missing)
        codes = [word for word in missing if word in ("Q1.2", "#12")]
        self.assertEqual(len(codes), 2)
        raw2 = full_decision(ask="Which FOO path?", explain="A long enough explanation about BAR that clears forty characters easily.")
        _, missing2 = items.ask(raw2, [{"word": "FOO"}], NOW, "tester")
        self.assertNotIn("FOO", missing2)
        self.assertIn("BAR", missing2)

    def test_missing_for_action_steps(self):
        raw = full_decision(id="do-it", kind="action", options=None, pick=None, because=None,
                            steps=[], ask="Please rotate the token in the dashboard")
        raw.pop("options"); raw.pop("pick"); raw.pop("because")
        item, missing = items.ask(raw, {}, NOW, "tester")
        self.assertIn("steps", missing)
        self.assertEqual(item["kind"], "action")
        raw["steps"] = ["Open the dashboard", "Rotate the token"]
        item, missing = items.ask(raw, {}, NOW, "tester")
        self.assertNotIn("steps", missing)
        self.assertEqual(item["steps"][1], "Rotate the token")

    def test_answer_good_and_refused(self):
        item, _ = items.ask(full_decision(), {}, NOW, "tester")
        answered = items.answer(item, "b", "Use a file, keep it simple.", "ticket #4", NOW, "owner")
        self.assertEqual(answered["state"], "answered")
        self.assertEqual(answered["answer"]["option"], "b")
        self.assertEqual(answered["answer"]["words"], "Use a file, keep it simple.")
        self.assertEqual(answered["home"], "ticket #4")
        free = items.answer(item, "-", "Do something else.", None, NOW, "owner")
        self.assertIsNone(free["answer"]["option"])
        self.assertIsNone(free["home"])
        with self.assertRaises(ValueError):
            items.answer(item, "z", "No such option.", None, NOW, "owner")
        with self.assertRaises(ValueError):
            items.answer(item, "a", "   ", None, NOW, "owner")
        with self.assertRaises(ValueError):
            items.answer(answered, "a", "Again.", None, NOW, "owner")
        with self.assertRaises(ValueError):
            items.answer(item, "-", "Use " + fake("sk-", "abcdefgh12345678"), None, NOW, "owner")

    def test_part_normalizes_defaults_and_refuses(self):
        raw = {"id": "record-store", "name": "Record store", "lane": "core", "order": "2",
               "after": ["bank"], "goal": "A record on a branch", "state": "planned",
               "steps": ["Read the record", {"name": "Write the record", "ticket": "#12"}],
               "tickets": ["#12"], "branches": ["board"], "plan": "board:plan.md",
               "note": "keep it small"}
        item = items.part(raw, NOW, "tester")
        self.assertEqual(item["id"], "record-store")
        self.assertEqual(item["order"], 2)
        self.assertEqual(item["steps"][0], {"name": "Read the record"})
        self.assertEqual(item["steps"][1], {"name": "Write the record", "ticket": "#12"})
        self.assertEqual(item["state"], "planned")
        self.assertEqual(item["at"], NOW)
        self.assertIsNone(item["bug"])
        with self.assertRaises(ValueError):
            items.part({"name": "x", "state": "shipped"}, NOW, "tester")
        with self.assertRaises(ValueError):
            items.part({"id": "bad id", "name": "x"}, NOW, "tester")
        with self.assertRaises(ValueError):
            items.part({"name": "x", "goal": fake("github_pat_", "0123456789abcdef")}, NOW, "tester")

    def test_set_field_updates_and_rechecks_missing(self):
        item, missing = items.ask(full_decision(explain="short",
                                                ask="Is FOO ready?", terms={}), {}, NOW, "tester")
        self.assertIn("explain", missing)
        self.assertIn("FOO", missing)
        item = items.set_field(item, "explain",
                               "This explanation is now long enough to clear the forty character limit.", {})
        item = items.set_field(item, "terms.FOO", "a short form used by the team", {})
        self.assertEqual(item["explain"][:6], "This e")
        self.assertEqual(item["terms"]["FOO"], "a short form used by the team")
        self.assertEqual(item["missing"], [])
        with self.assertRaises(ValueError):
            items.set_field(item, "id", "other")
        with self.assertRaises(ValueError):
            items.set_field(item, "undo", "maybe")
        with self.assertRaises(ValueError):
            items.set_field(item, "terms.BAD", fake("AKIA", "ABCDEFGHIJKLMNOP"))

    def test_set_field_on_part_and_board_like_dict(self):
        part = items.part({"id": "part-one", "name": "Part", "steps": ["one"], "state": "idea"}, NOW, "tester")
        part = items.set_field(part, "state", "approved")
        self.assertEqual(part["state"], "approved")
        part = items.set_field(part, "order", "4")
        self.assertEqual(part["order"], 4)
        part = items.set_field(part, "after", ["other"])
        self.assertEqual(part["after"], ["other"])
        with self.assertRaises(ValueError):
            items.set_field(part, "state", "building")

    def test_note_note_and_task(self):
        note = items.note({"text": "Owner prefers short updates"}, NOW, "tester")
        self.assertEqual(note["kind"], "note")
        self.assertEqual(note["id"], "owner-prefers-short-updates")
        self.assertIsNone(note["done"])
        task = items.note({"kind": "task", "text": "Ask for the token"}, NOW, "tester")
        self.assertEqual(task["kind"], "task")
        with self.assertRaises(ValueError):
            items.note({"text": "  "}, NOW, "tester")
        with self.assertRaises(ValueError):
            items.note({"kind": "other", "text": "x"}, NOW, "tester")

    def test_done_question_flow(self):
        item, _ = items.ask(full_decision(), {}, NOW, "tester")
        with self.assertRaises(ValueError):
            items.done(item, None, NOW, "tester")
        answered = items.answer(item, "a", "Go with a branch.", None, NOW, "owner")
        done = items.done(answered, None, "2026-01-03T10:00:00+00:00", "tester")
        self.assertEqual(done["state"], "done")
        self.assertEqual(done["doneAt"], "2026-01-03T10:00:00+00:00")
        with self.assertRaises(ValueError):
            items.done(done, None, NOW, "tester")

    def test_done_part_step_by_number_and_prefix(self):
        part = items.part({"id": "part-one", "name": "Part", "steps": ["Write tests", "Write docs", "Ship it"]}, NOW, "tester")
        one = items.done(part, "1", "2026-01-03T10:00:00+00:00", "tester")
        self.assertEqual(one["steps"][0]["done"], "2026-01-03T10:00:00+00:00")
        with self.assertRaises(ValueError) as caught:
            items.done(part, "Write", NOW, "tester")
        self.assertIn("Ambiguous", str(caught.exception))
        two = items.done(one, "Write docs", "2026-01-03T11:00:00+00:00", "tester")
        self.assertEqual(two["steps"][1]["done"], "2026-01-03T11:00:00+00:00")
        with self.assertRaises(ValueError):
            items.done(two, "2", NOW, "tester")
        with self.assertRaises(ValueError):
            items.done(two, "9", NOW, "tester")
        with self.assertRaises(ValueError):
            items.done(two, "missing", NOW, "tester")
        with self.assertRaises(ValueError):
            items.done(items.part({"id": "empty", "name": "Empty"}, NOW, "tester"), "1", NOW, "tester")


    def test_an_id_with_a_newline_is_refused(self):
        for bad in ("ok\n", "ok\nnot-an-id", "Ok", "a"):
            with self.subTest(id=bad):
                with self.assertRaises(ValueError):
                    items.ask(full_decision(id=bad), {}, NOW, "tester")
                with self.assertRaises(ValueError):
                    items.part({"id": bad, "name": "x"}, NOW, "tester")
                with self.assertRaises(ValueError):
                    items.note({"id": bad, "text": "x"}, NOW, "tester")

    def test_ask_keeps_a_given_time_that_is_not_in_the_future(self):
        item, _ = items.ask(full_decision(asked="2026-01-01T08:00:00+00:00"), {}, NOW, "tester")
        self.assertEqual(item["asked"], "2026-01-01T08:00:00+00:00")
        item, _ = items.ask(full_decision(asked=None), {}, NOW, "tester")
        self.assertIsNone(item["asked"])
        for bad in ("2026-01-03T08:00:00+00:00", "not a time", "", 5):
            with self.subTest(asked=bad):
                item, _ = items.ask(full_decision(asked=bad), {}, NOW, "tester")
                self.assertEqual(item["asked"], NOW)

    def test_question_later_is_validated(self):
        item, _ = items.ask(full_decision(later=True), {}, NOW, "tester")
        self.assertIs(item["later"], True)
        self.assertNotIn("later", items.ask(full_decision(), {}, NOW, "tester")[0])
        with self.assertRaises(ValueError):
            items.ask(full_decision(later="yes"), {}, NOW, "tester")
        item = items.set_field(item, "later", False)
        self.assertIs(item["later"], False)
        with self.assertRaises(ValueError):
            items.set_field(item, "later", "true")

    def test_part_live_is_validated(self):
        self.assertEqual(items.part({"id": "p1", "name": "P", "live": "on"}, NOW, "tester")["live"], "on")
        self.assertEqual(items.part({"id": "p1", "name": "P", "live": "off"}, NOW, "tester")["live"], "off")
        self.assertIsNone(items.part({"id": "p1", "name": "P", "live": None}, NOW, "tester")["live"])
        self.assertNotIn("live", items.part({"id": "p1", "name": "P"}, NOW, "tester"))
        with self.assertRaises(ValueError):
            items.part({"id": "p1", "name": "P", "live": "maybe"}, NOW, "tester")
        part = items.set_field(items.part({"id": "p1", "name": "P"}, NOW, "tester"), "live", "off")
        self.assertEqual(part["live"], "off")
        with self.assertRaises(ValueError):
            items.set_field(part, "live", "yes")

    def test_part_for_an_existing_id_keeps_what_the_form_leaves_out(self):
        old = items.part({"id": "p1", "name": "Part", "steps": ["one"], "note": "keep", "live": "on",
                          "bug": {"what": "boom", "since": NOW}}, NOW, "tester")
        new = items.part({"id": "p1", "name": "Part renamed"}, "2026-01-03T10:00:00+00:00", "tester2", old=old)
        self.assertEqual(new["name"], "Part renamed")
        self.assertEqual(new["note"], "keep")
        self.assertEqual(new["live"], "on")
        self.assertEqual(new["bug"]["what"], "boom")
        self.assertEqual(new["steps"], [{"name": "one"}])
        self.assertEqual(new["at"], "2026-01-03T10:00:00+00:00")
        cleared = items.part({"id": "p1", "name": "Part", "note": None, "bug": None, "live": None}, NOW, "tester", old=old)
        self.assertEqual(cleared["note"], "")
        self.assertIsNone(cleared["bug"])
        self.assertIsNone(cleared["live"])
        self.assertEqual(cleared["steps"], [{"name": "one"}])


if __name__ == "__main__":
    unittest.main()
