"""Tests for the second review, record and answers: store, merge, items, cli, cli_ops, cli_queue, cli_check, inbox."""
import io
import json
import os
import sys
import unittest
from unittest import mock

from tests.test_store import StoreCase, note, settings
from tests.test_store_merge import ExchangeCase, part, question

from engine import cli, cli_ops, inbox, items, project, store, store_merge

ANSWER_AT = "2026-01-02T10:00:00+00:00"


class RecordCase(StoreCase):
    """One repository with a record, and the command line running inside the test process."""

    def setUp(self):
        super().setUp()
        self.repo_path = self.repo()
        self.project = self.register(self.repo_path)
        self.store = store.Store(self.project)
        self.store.create(settings())

    def run_cli(self, *args, input=None):
        old_cwd, old_in, old_out = os.getcwd(), sys.stdin, sys.stdout
        os.chdir(self.repo_path)
        sys.stdin = io.StringIO(input or "")
        buf = io.StringIO()
        sys.stdout = buf
        try:
            with mock.patch.object(cli, "_wake", lambda project: None):
                code = cli.main(list(args))
        finally:
            os.chdir(old_cwd)
            sys.stdin, sys.stdout = old_in, old_out
        return code, buf.getvalue().strip()

    def entry(self, op, args, by="tester"):
        name = inbox.put(self.project.id, self.repo_path, op, args, by)
        return next(item for item in inbox.take(self.project.id) if item["id"] == name)

    def answer(self, words, at=ANSWER_AT):
        def write(read):
            return ({"decisions/q1.json": items.answer(read("decisions/q1.json"), "a", words, None, at, "owner")}, None)
        self.store.change(write, "answer q1")


class RequestsTest(RecordCase):
    def test_a_request_is_filed_once_and_only_requests_json_decides(self):
        first = self.entry("note", {"text": "from the inbox", "now": "2026-01-01T00:00:00+00:00"})
        cli.apply(self.project, first)
        requests = self.store.read("requests.json")
        self.assertIn(first["id"], requests)
        self.assertEqual(requests[first["id"]]["item"], "from-the-inbox")
        self.assertEqual(requests[first["id"]]["at"], "2026-01-01T00:00:00+00:00")
        head = self.store.head()
        self.assertEqual(cli.apply(self.project, first), ["Already filed: %s." % first["id"]])
        self.assertEqual(self.store.head(), head)
        second = self.entry("note", {"text": "second note", "now": "2026-01-01T00:00:00+00:00"})
        self.store.change(lambda read: ({"notes/x.json": note("x")}, None), "unrelated", "Request: %s\n" % second["id"])
        self.assertFalse(self.store.filed(second["id"]))  # a commit message is no proof
        cli.apply(self.project, second)
        self.assertIsNotNone(self.store.read("notes/second-note.json"))

    def test_two_requests_with_the_same_text_in_the_same_second_are_two_requests(self):
        args = {"text": "same words", "now": "2026-01-01T00:00:00+00:00"}
        one = self.entry("note", dict(args, kind="note"))
        two = self.entry("note", dict(args, kind="task"))
        self.assertNotEqual(one["id"], two["id"])
        cli.apply(self.project, one)
        cli.apply(self.project, two)
        rows = [value for value in self.store.all("notes/").values() if value.get("text") == "same words"]
        self.assertEqual(sorted(row["kind"] for row in rows), ["note", "task"])
        self.assertEqual(len(self.store.read("requests.json")), 2)

    def test_a_promised_id_that_is_taken_is_rejected(self):
        entry = self.entry("note", {"text": "Owner wants tests", "id": "owner-wants-tests", "now": "2026-01-01T00:00:00+00:00",
                                    "expected": {"notes/owner-wants-tests.json": {"id": "absent"}}})
        self.store.change(lambda read: ({"notes/owner-wants-tests.json": note("owner-wants-tests", at="2026-01-02T00:00:00+00:00")}, None), "taken")
        with self.assertRaises(ValueError) as caught:
            cli.apply(self.project, entry)
        self.assertIn("the id is taken", str(caught.exception))
        self.assertEqual(self.store.read("notes/owner-wants-tests.json")["at"], "2026-01-02T00:00:00+00:00")
        self.assertIsNone(self.store.read("notes/owner-wants-tests-2.json"))
        self.assertNotIn(entry["id"], self.store.read("requests.json") or {})

    def test_requests_json_keeps_the_newest_500(self):
        old = {"r%03d" % number: {"at": "2020-01-01T%02d:%02d:%02d+00:00" % (number // 3600, number // 60 % 60, number % 60), "item": "n%d" % number}
               for number in range(500)}
        self.store.change(lambda read: ({"requests.json": old}, None), "seed requests")
        entry = self.entry("note", {"text": "the newest", "now": "2026-01-01T00:00:00+00:00"})
        cli.apply(self.project, entry)
        requests = self.store.read("requests.json")
        self.assertEqual(len(requests), 500)
        self.assertIn(entry["id"], requests)
        self.assertNotIn("r000", requests)

    def test_a_queued_edit_computes_its_change_and_expected_from_one_commit(self):
        real = cli_ops.expected

        def spy(read, op, args, changes):
            store.Store(self.project).change(lambda r: ({"board.json": dict(r("board.json"), mainRef="other")}, None), "moved")
            return real(read, op, args, changes)

        with mock.patch.object(store.Store, "writable", return_value=False), mock.patch.object(cli_ops, "expected", spy):
            code, out = self.run_cli("set", "board", "mainRef=dev")
        self.assertEqual(code, 0, out)
        entry = inbox.take(self.project.id)[0]
        self.assertEqual(entry["args"]["expected"], {"board.json": {"mainRef": "main"}})
        self.assertEqual(self.store.read("board.json")["mainRef"], "other")


class AnswersTest(RecordCase):
    def setUp(self):
        super().setUp()
        self.store.change(lambda read: ({"decisions/q1.json": question("q1")}, None), "ask q1")

    def test_an_answer_keeps_the_revision_and_the_text_it_was_given_for(self):
        item = self.store.read("decisions/q1.json")
        new = items.answer(item, "a", "yes", None, ANSWER_AT, "owner")
        self.assertEqual(new["answer"]["rev"], items.revision(item))
        self.assertEqual(new["answer"]["ask"], "Approve A?")

    def test_an_answered_question_cannot_be_rewritten(self):
        self.answer("yes")
        for args in (["set", "q1", "ask=Approve B instead?"], ["set", "q1", 'options:=[{"id":"a","do":"A","gain":"g","cost":"c"}]'],
                     ["set", "q1", "explain=Another explanation that is long enough for the record."]):
            code, out = self.run_cli(*args)
            self.assertEqual(code, 1, out)
            self.assertIn('answered already; ask again with "again": "<why>"', out)
        code, out = self.run_cli("ask", "-", input=json.dumps(question("q1", ask="Approve B instead?")))
        self.assertEqual(code, 1, out)
        self.assertIn("answered already", out)
        item = self.store.read("decisions/q1.json")
        self.assertEqual(item["ask"], "Approve A?")
        self.assertEqual(item["answer"]["words"], "yes")

    def test_ask_again_keeps_the_old_version_whole(self):
        self.answer("yes")
        code, out = self.run_cli("ask", "-", input=json.dumps(question("q1", ask="Approve B instead?", again="the plan changed")))
        self.assertEqual(code, 0, out)
        new = self.store.read("decisions/q1.json")
        old = self.store.read("decisions/q1-old.json")
        self.assertEqual(new["ask"], "Approve B instead?")
        self.assertEqual(new["state"], "waiting")
        self.assertIsNone(new["answer"])
        self.assertEqual(old["id"], "q1-old")
        self.assertEqual(old["ask"], "Approve A?")
        self.assertEqual(old["state"], "answered")
        self.assertEqual(old["answer"]["words"], "yes")


class AnswersMergeTest(ExchangeCase):
    def versions(self, s):
        return {path[len("decisions/"):-5]: value for path, value in s.all("decisions/").items()}

    def test_two_answers_for_different_revisions_are_never_mixed(self):
        self.seed(("decisions/q1.json", question("q1")))
        a, b = self.two_clones()
        sa, sb = self.open_store(a), self.open_store(b)

        def rewrite(read):
            item = dict(read("decisions/q1.json"))
            item["ask"] = "Approve B instead?"
            item["asked"] = "2026-01-03T10:00:00+00:00"
            return ({"decisions/q1.json": item}, None)

        def answer(words, at):
            def write(read):
                return ({"decisions/q1.json": items.answer(read("decisions/q1.json"), "a", words, None, at, "owner")}, None)
            return write

        sa.change(rewrite, "ask B")
        sa.change(answer("no to B", "2026-01-03T11:00:00+00:00"), "answer B")
        sb.change(answer("yes to A", "2026-01-02T11:00:00+00:00"), "answer A")
        self.assertEqual(sb.exchange(), "pushed")
        self.assertEqual(sa.exchange(), "pushed")
        self.settle(sa, sb)
        for s in (sa, sb):
            found = self.versions(s)
            self.assertEqual(sorted(found), ["q1", "q1-old"])
            self.assertEqual(sorted(item["ask"] for item in found.values()), ["Approve A?", "Approve B instead?"])
            for item in found.values():
                self.assertEqual(item["answer"]["ask"], item["ask"])
                self.assertEqual(item["answer"]["rev"], items.revision(item))

    def test_two_answers_for_one_revision_are_both_kept(self):
        self.seed(("decisions/q1.json", question("q1")))
        a, b = self.two_clones()
        sa, sb = self.open_store(a), self.open_store(b)

        def answer(words, at):
            def write(read):
                return ({"decisions/q1.json": items.answer(read("decisions/q1.json"), "a", words, None, at, "owner")}, None)
            return write

        sa.change(answer("yes", "2026-01-02T12:00:00+00:00"), "yes")
        sb.change(answer("no", "2026-01-02T11:00:00+00:00"), "no")
        self.assertEqual(sa.exchange(), "pushed")
        self.assertEqual(sb.exchange(), "pushed")
        self.settle(sa, sb)
        for s in (sa, sb):
            item = s.read("decisions/q1.json")
            self.assertEqual(item["conflict"], "two different answers")
            self.assertEqual(item["answer"]["words"], "yes")
            self.assertEqual([row["words"] for row in item["otherAnswers"]], ["no"])
            self.assertEqual(item["answer"]["rev"], items.revision(item))
            self.assertEqual(sorted(self.versions(s)), ["q1"])

    def test_a_new_version_id_stays_within_48_characters(self):
        ident = "q" + "x" * 47
        self.seed(("decisions/%s.json" % ident, question(ident)))
        a, b = self.two_clones()
        sa, sb = self.open_store(a), self.open_store(b)

        def rewrite(read):
            item = dict(read("decisions/%s.json" % ident))
            item["ask"] = "Approve B instead?"
            return ({"decisions/%s.json" % ident: item}, None)

        def answer(read):
            return ({"decisions/%s.json" % ident: items.answer(read("decisions/%s.json" % ident), "a", "yes", None, ANSWER_AT, "owner")}, None)

        sa.change(rewrite, "ask B")
        sb.change(answer, "answer A")
        self.assertEqual(sa.exchange(), "pushed")
        self.assertEqual(sb.exchange(), "pushed")
        self.settle(sa, sb)
        for s in (sa, sb):
            found = self.versions(s)
            self.assertEqual(len(found), 2)
            for name, item in found.items():
                self.assertLessEqual(len(name), 48)
                self.assertTrue(items.ID_RE.fullmatch(name))
                self.assertEqual(item["id"], name)
            self.assertEqual(sorted(item["ask"] for item in found.values()), ["Approve A?", "Approve B instead?"])


class PushTest(ExchangeCase):
    def test_the_pushed_commit_is_the_one_that_was_checked(self):
        s = self.open_store(self.origin)
        s.create(settings())
        s.change(lambda read: ({"notes/n1.json": note("n1")}, None), "note n1")
        seen, real = [], store_merge.push

        def spy(store_, url, sha, ref):
            seen.append((sha, store_._rev_parse("refs/heads/board"), store_.read("board.json")))
            return real(store_, url, sha, ref)

        with mock.patch.object(store_merge, "push", spy):
            self.assertEqual(s.exchange(), "pushed")
        self.assertEqual(seen[0][0], seen[0][1])
        self.assertEqual(seen[0][2]["projectBoard"], 1)

    def test_a_commit_without_the_marker_is_never_pushed(self):
        s = self.open_store(self.origin)
        s.create(settings())
        s.change(lambda read: ({"notes/n1.json": note("n1")}, None), "note n1")
        pushed = []
        with mock.patch.object(store_merge, "tip_settings", lambda store_, ref: (store_._rev_parse(ref), None)), \
                mock.patch.object(store_merge, "push", lambda *args: pushed.append(args)):
            self.assertEqual(s.exchange(), "failed: the record branch holds something else")
        self.assertEqual(pushed, [])
        self.assertEqual(self._git(self.remote, "for-each-ref", "--format=%(refname)", "refs/heads/board"), "")

    def test_exchange_goes_round_again_when_the_local_tip_moved_away(self):
        s = self.open_store(self.origin)
        s.create(settings())
        s.change(lambda read: ({"notes/n1.json": note("n1")}, None), "note n1")
        tree = self._git(self.origin, "rev-parse", "HEAD^{tree}").strip()
        foreign = self._git(self.origin, "commit-tree", tree, "-m", "not a record").strip()
        real, calls = store_merge.push, []

        def spy(store_, url, sha, ref):
            calls.append(sha)
            text = real(store_, url, sha, ref)
            self._git(self.origin, "update-ref", "refs/heads/board", foreign)  # the branch moves away meanwhile
            return text

        with mock.patch.object(store_merge, "push", spy):
            result = s.exchange()
        self.assertEqual(len(calls), 1)
        self.assertNotEqual(result, "pushed")
        self.assertEqual(self._git(self.remote, "rev-parse", "refs/heads/board").strip(), calls[0])

    def test_update_ref_never_dereferences_and_names_the_old_value(self):
        s = self.open_store(self.origin)
        s.create(settings())
        before = s.head()
        calls, real = [], store.Store._git

        def spy(store_, args, **kwargs):
            if args and args[0] == "update-ref":
                calls.append(list(args))
            return real(store_, args, **kwargs)

        with mock.patch.object(store.Store, "_git", spy):
            s.change(lambda read: ({"notes/n1.json": note("n1")}, None), "note n1")
        self.assertTrue(calls)
        self.assertTrue(all("--no-deref" in call for call in calls))
        self.assertTrue(any(call[-1] == before for call in calls))


class SettingsMergeTest(ExchangeCase):
    def test_two_keys_of_one_adapter_setting_both_stay(self):
        self.seed()
        a, b = self.two_clones()
        sa, sb = self.open_store(a), self.open_store(b)

        def adapter(key, value):
            def write(read):
                data = dict(read("board.json"))
                adapters = dict(data.get("adapters") or {})
                one = dict(adapters.get("testlogs") or {})
                one[key] = value
                adapters["testlogs"] = one
                data["adapters"] = adapters
                return ({"board.json": data}, None)
            return write

        sa.change(adapter("glob", "logs/*.txt"), "glob")
        sb.change(adapter("pass", "^ok"), "pass")
        self.assertEqual(sa.exchange(), "pushed")
        self.assertEqual(sb.exchange(), "pushed")
        self.settle(sa, sb)
        for s in (sa, sb):
            one = s.read("board.json")["adapters"]["testlogs"]
            self.assertEqual(one["glob"], "logs/*.txt")
            self.assertEqual(one["pass"], "^ok")
            self.assertEqual(s.read("merge-notes.json") or {"conflicts": []}, {"conflicts": []})

    def test_a_conflict_on_one_key_is_written_to_merge_notes_and_shown_by_check(self):
        self.seed(("parts/p1.json", part("p1")))
        a, b = self.two_clones()
        sa, sb = self.open_store(a), self.open_store(b)
        self.set_field(sa, "parts/p1.json", "note", "from a", "2026-01-01T10:00:00+00:00")
        self.set_field(sb, "parts/p1.json", "note", "from b", "2026-01-02T10:00:00+00:00")
        self.assertEqual(sa.exchange(), "pushed")
        self.assertEqual(sb.exchange(), "pushed")
        notes = sb.read("merge-notes.json")
        row = next(item for item in notes["conflicts"] if item["key"] == "note")  # both sides changed the time too
        self.assertEqual((row["path"], row["key"], row["kept"], row["dropped"]), ("parts/p1.json", "note", "from b", "from a"))
        self.assertTrue(row["at"])
        code, out = self.board("check", cwd=b)
        self.assertEqual(code, 0, out)
        self.assertIn("parts/p1.json", out)
        self.assertIn("from a", out)
        old = dict(notes, conflicts=[dict(row, at="2020-01-01T00:00:00+00:00")])
        sb.change(lambda read: ({"merge-notes.json": old}, None), "old note")
        code, out = self.board("check", cwd=b)
        self.assertNotIn("from a", out)


class CheckTest(RecordCase):
    def sync(self, **fields):
        now = project.now()
        data = {"at": now, "ok": True, "lastTimer": now, "exchange": {"at": now, "result": "pushed", "okAt": now},
                "pending": 0, "quarantined": []}
        data.update(fields)
        project.write_json(os.path.join(self.project.state_dir, "sync.json"), data)

    def test_check_starts_with_the_state_of_sending_and_of_the_saves(self):
        now = project.now()
        self.sync(exchange={"at": now, "result": "failed: the remote cannot be reached", "okAt": "2026-01-01T00:00:00+00:00"},
                  pending=2, quarantined=[{"id": "e1.json", "op": "ask", "why": "changed meanwhile: ask", "at": now}])
        code, out = self.run_cli("check")
        lines = out.splitlines()
        self.assertEqual(lines[0], "Last sending to the remote failed: the remote cannot be reached. Since 2026-01-01T00:00:00+00:00.")
        self.assertIn("2 saves wait to be filed.", lines)
        self.assertIn("1 saves could not be filed: changed meanwhile: ask. See: board show inbox", lines)
        self.assertNotIn("Nothing is due.", out)

    def test_nothing_is_due_only_when_nothing_holds(self):
        self.sync()
        code, out = self.run_cli("check")
        self.assertEqual((code, out), (0, "Nothing is due."))

    def test_a_timer_that_stopped_is_reported_from_its_last_tick(self):
        self.sync(lastTimer="2020-01-01T00:00:00+00:00")
        code, out = self.run_cli("check")
        self.assertIn("The timer is stopped.", out)  # from lastTimer in sync.json, not from the system
        self.assertNotIn("Nothing is due.", out)


class InboxShowTest(RecordCase):
    def test_show_inbox_lists_waiting_and_quarantined_and_retry_puts_one_back(self):
        waiting = inbox.put(self.project.id, self.repo_path, "note", {"text": "waiting note"}, "tester")
        gone = inbox.put(self.project.id, self.repo_path, "ask", {"raw": {"id": "q1", "ask": "Approve A?"}}, "tester")
        entry = next(item for item in inbox.take(self.project.id) if item["id"] == gone)
        inbox.reject(entry, "changed meanwhile: ask")
        code, out = self.run_cli("show", "inbox")
        self.assertEqual(code, 0, out)
        self.assertIn(waiting, out)
        self.assertIn("waiting note", out)
        self.assertIn(gone, out)
        self.assertIn("ask", out)
        self.assertIn("changed meanwhile: ask", out)
        code, out = self.run_cli("retry", gone)
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(item["id"] for item in inbox.take(self.project.id)), sorted([waiting, gone]))
        code, out = self.run_cli("retry", "no-such-entry")
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()