"""Final fixes: linear text checks, too long record texts, slow settings patterns, pinned mermaid."""
import datetime
import hashlib
import os
import re
import time
from unittest import mock

from tests.base import BoardTest, fake
from tests.test_fixes3 import SafeMoreTest
from engine import fetchlib, mdtext, project, render, render_docs, safe
from engine.adapters import decisions, docs, guesses, lists, reports, runbook, testlogs


def _stamp(minutes_ago=10):
    moment = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes_ago)
    return moment.isoformat(timespec="seconds")


def _hostile(size=400 * 1024):
    return [
        "|-|\n" * (size // 4),
        "a.a.a." * (size // 6),
        "https://aaaa" * (size // 12),
        "eyJ" * (size // 3),
        "key=" * (size // 4),
        "((((" * (size // 4),
        " " * size,
        ("<!--![<a<http://** " * (size // 18))[:size],
    ]


class _Base(BoardTest):
    def put(self, repo, path, content):
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as handle:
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


class SafeLinearTest(_Base):
    def check_fast(self, inputs):
        for name, text in inputs:
            with self.subTest(kind=name):
                started = time.monotonic()
                name_found = safe.looks_secret(text)
                self.assertLess(time.monotonic() - started, 1.0, "looks_secret slow: " + name)
                self.assertIsNone(name_found)
                started = time.monotonic()
                cleaned, hits = safe.clean({"text": text})
                self.assertLess(time.monotonic() - started, 1.0, "clean slow: " + name)
                self.assertIn(hits, ([], ["too long"]))
                if len(text) > 64 * 1024:
                    self.assertIn("too long", hits)
                    self.assertLessEqual(len(cleaned["text"]), 64 * 1024)
                else:
                    self.assertEqual(cleaned["text"], text)

    def test_safe_1mb_repeated_inputs_stay_linear(self):
        size = 1024 * 1024
        inputs = [
            ("table", "|-|\n" * (size // 4)),
            ("dots", "a.a.a." * (size // 6)),
            ("url", "https://aaaa" * (size // 12)),
            ("jwt", "eyJ" * (size // 3)),
            ("key", "key=" * (size // 4)),
            ("nested", "((((" * (size // 4)),
            ("spaces", " " * size),
        ]
        self.check_fast(inputs)

    def test_safe_1mb_single_line_and_line_tables_still_pass(self):
        size = 1024 * 1024
        one_line = ("|-|a.a.a.https://aaaaeyJkey=((((" * (size // 32 + 1))[:size]
        self.check_fast([("one-line", one_line)])
        for line in SafeMoreTest.ORDINARY:
            with self.subTest(ordinary=line[:30]):
                self.assertIsNone(safe.looks_secret(line), line)
        for line in SafeMoreTest.DANGEROUS:
            with self.subTest(dangerous=line[:30]):
                self.assertTrue(safe.looks_secret(line), line)


class SafeRecordTextTest(_Base):
    def test_record_text_over_64kb_is_cut_and_marked_too_long(self):
        long = ("word " * 20000) + "last"
        self.assertGreater(len(long), 64 * 1024)
        cleaned, hits = safe.clean({"text": long})
        self.assertIn("too long", hits)
        self.assertLessEqual(len(cleaned["text"]), 64 * 1024)
        self.assertTrue(long.startswith(cleaned["text"]))
        token = fake("ghp_", "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5")
        hidden, more = safe.clean({"text": ("a " * 40000) + token})
        self.assertEqual(hidden["text"], safe.HIDDEN)
        self.assertTrue(any(name != "too long" for name in more))

    def test_documents_over_400kb_are_not_read_at_all(self):
        repo = self.repo()
        huge = ("# Huge\n\n" + "word " * 100000)
        self.assertGreater(len(huge), 400 * 1024)
        self.add(repo, {"docs/huge.md": huge, "docs/small.md": "# Small\n\nA useful sentence that explains the small guide.\n"})
        found = self.proj(repo)
        requested = []
        real = mdtext.read_blobs

        def spy(project_obj, shas, timeout=40):
            requested.extend(shas)
            return real(project_obj, shas, timeout=timeout)

        with mock.patch.object(mdtext, "read_blobs", side_effect=spy):
            facts = docs.collect(found, {"readRefs": ["main"]}, None)
        self.assertEqual(sorted(row["path"] for row in facts["docs"] if row["path"].startswith("docs/")), ["docs/small.md"])
        self.assertIn({"path": "docs/huge.md", "why": "too large"}, facts["hidden"])
        huge_blob = self._git(repo, "rev-parse", "HEAD:docs/huge.md").strip()
        self.assertNotIn(huge_blob, requested)


class MdtextLinearTest(_Base):
    def test_mdtext_400kb_hostile_under_one_second(self):
        for index, text in enumerate(_hostile()):
            with self.subTest(case=index):
                calls = {
                    "strip_marks": lambda t=text: mdtext.strip_marks(t),
                    "first": lambda t=text: mdtext.first_useful_sentence(t),
                    "tables": lambda t=text: mdtext.tables(t),
                    "checkboxes": lambda t=text: mdtext.checkboxes(t),
                    "title": lambda t=text: mdtext.title(t, fallback="x"),
                    "split": lambda t=text: mdtext.split_sentences(t),
                }
                for name, fn in calls.items():
                    started = time.monotonic()
                    fn()
                    self.assertLess(time.monotonic() - started, 1.0, "%s slow on case %d" % (name, index))


class StripMarksBoundedTest(_Base):
    def test_single_mark_repeats_60000_characters_under_one_second(self):
        for piece in ("_a ", "*a "):
            text = piece * (60000 // len(piece))
            with self.subTest(piece=piece):
                calls = {
                    "strip_marks": lambda t=text: mdtext.strip_marks(t),
                    "title": lambda t=text: mdtext.title(t, fallback="x"),
                    "first": lambda t=text: mdtext.first_useful_sentence(t),
                }
                for name, fn in calls.items():
                    started = time.monotonic()
                    fn()
                    self.assertLess(time.monotonic() - started, 1.0, "%s slow on %r" % (name, piece))

    def test_text_of_2500_plain_characters_keeps_its_last_words(self):
        text = ("plain " * 500)[:2486] + "the last words"
        self.assertGreater(len(text), 2000)
        self.assertTrue(mdtext.strip_marks(text).endswith("the last words"))

    def test_single_marks_are_still_stripped(self):
        self.assertEqual(mdtext.strip_marks("an _old_ and *new* word"), "an old and new word")


class MermaidPatternTest(_Base):
    def test_mermaid_pattern_on_long_fence_runs_is_quick_and_still_finds_the_fences(self):
        for name, fence in (("backticks", "`" * 380000), ("tildes", "~" * 380000)):
            with self.subTest(fence=name):
                started = time.monotonic()
                self.assertIsNone(render_docs.MERMAID.search(fence))
                self.assertLess(time.monotonic() - started, 1.0, "MERMAID slow on " + name)
        for text in ("```mermaid", "````` mermaid", "~~~Mermaid"):
            self.assertIsNotNone(render_docs.MERMAID.search(text), text)


class AdapterLinearTest(_Base):
    def test_docs_first_sentence_and_risky_400kb_under_one_second(self):
        for index, text in enumerate(_hostile()):
            with self.subTest(case=index):
                started = time.monotonic()
                mdtext.first_useful_sentence(text)
                self.assertLess(time.monotonic() - started, 1.0, "first sentence slow on case %d" % index)
                started = time.monotonic()
                docs.risky(text)
                self.assertLess(time.monotonic() - started, 1.0, "risky slow on case %d" % index)

    def test_other_adapter_patterns_400kb_under_one_second(self):
        for index, text in enumerate(_hostile()):
            with self.subTest(case=index):
                entry = {"path": "docs/decisions.md", "ref": "main", "blob": "b", "updated": None}
                calls = [
                    ("decisions-adr", lambda t=text: decisions._adr_row(entry, t, set(), None)),
                    ("decisions-table", lambda t=text: decisions._table_rows(entry, t, set(), None)),
                    ("decisions-date", lambda t=text: decisions._date_of(t, {})),
                    ("runbook-sentence", lambda t=text: runbook._sentence(t, "Run.")),
                    ("runbook-make", lambda t=text: runbook._make_targets(t)),
                    ("runbook-just", lambda t=text: runbook._just_targets(t)),
                    ("runbook-gate", lambda t=text: runbook._gate_block(t)),
                    ("runbook-compose", lambda t=text: runbook._compose_services(t)),
                    ("reports-status", lambda t=text: reports._status_and_open(t)),
                    ("lists-table", lambda t=text: lists._table(t, {})),
                    ("lists-checklist", lambda t=text: lists._checklist(t)),
                    ("lists-json", lambda t=text: lists._json(t, {})),
                ]
                for name, fn in calls:
                    started = time.monotonic()
                    fn()
                    self.assertLess(time.monotonic() - started, 1.0, "%s slow on case %d" % (name, index))


class SettingsPatternTimeTest(_Base):
    def test_guesses_pattern_stops_after_two_seconds_per_file(self):
        repo = self.repo()
        recent = _stamp()
        lines = "".join("TODO: Question %d? @ %s\n" % (number, recent) for number in range(200))
        self.add(repo, {"notes/q.txt": lines})
        found = self.proj(repo)
        spec = [{"file": os.path.join(repo, "notes/q.txt"), "pattern": r"TODO:\s*(.+?)\s+@\s", "title": "Questions"}]
        calls = {"n": 0}

        def slow_clock():
            calls["n"] += 1
            return calls["n"] * 0.2 if calls["n"] <= 20 else 4.0

        with mock.patch.object(guesses.time, "monotonic", side_effect=slow_clock):
            with self.assertRaises(RuntimeError) as caught:
                guesses.collect(found, {"readRefs": ["main"], "guesses": spec}, None)
        self.assertEqual(str(caught.exception), "the pattern is too slow")

    def test_testlogs_pattern_stops_after_two_seconds_per_file(self):
        repo = self.repo()
        lines = "".join("line %d ok\n" % number for number in range(200))
        self.add(repo, {"logs/a.log": lines})
        found = self.proj(repo)
        cfg = {"glob": "logs/a.log", "pass": "ok", "fail": "bad"}
        calls = {"n": 0}

        def slow_clock():
            calls["n"] += 1
            return calls["n"] * 0.2 if calls["n"] <= 20 else 4.0

        with mock.patch.object(testlogs.time, "monotonic", side_effect=slow_clock):
            with self.assertRaises(RuntimeError) as caught:
                testlogs.collect(found, cfg, None)
        self.assertEqual(str(caught.exception), "the pattern is too slow")


class FetchlibPinnedTest(_Base):
    def test_pinned_hash_bad_data_deleted_never_used_and_risk_shown(self):
        self.assertEqual(fetchlib.SHA256, "bf855332d909c8a5ec994c173e012110dea009ff1fc5d562cd736a76d4971bc5")
        repo = self.repo()
        found = self.proj(repo)
        state_file = os.path.join(found.state_dir, "mermaid.min.js")
        site_file = os.path.join(found.site_dir, "lib", "mermaid.min.js")
        legacy = os.path.join(found.state_dir, "mermaid.sha256")
        os.makedirs(found.state_dir, exist_ok=True)
        os.makedirs(os.path.dirname(site_file), exist_ok=True)
        bad = b"other diagram program bytes"
        with open(state_file, "wb") as handle:
            handle.write(bad)
        with open(site_file, "wb") as handle:
            handle.write(bad)
        with open(legacy, "wb") as handle:
            handle.write((hashlib.sha256(bad).hexdigest() + "\n").encode("ascii"))
        with mock.patch.object(fetchlib, "_download", return_value=b"still wrong") as download:
            self.assertFalse(fetchlib.mermaid(found))
            self.assertEqual(download.call_count, 1)
        self.assertFalse(os.path.exists(state_file))
        self.assertFalse(os.path.exists(site_file))
        self.assertFalse(os.path.exists(legacy))
        self.add(repo, {"docs/diagram.md": "# Diagram\n\n" + chr(96) * 3 + "mermaid\ngraph TD\n  A --> B\n" + chr(96) * 3 + "\n"})
        rows = [{"id": "diagram", "title": "Diagram", "purpose": "guide", "line": None,
                 "path": "docs/diagram.md", "ref": "main",
                 "blob": self._git(repo, "rev-parse", "HEAD:docs/diagram.md").strip(),
                 "updated": None, "risky": False}]
        facts = {"docs": {"docs": rows, "hidden": []}}
        page = {"meta": {"project": "Demo", "slug": None, "snapshot": False, "generated": "2026-01-01T00:00:00+00:00",
                         "recordAt": None, "recordBehind": None, "sources": [], "days": []},
                "waiting": [], "guesses": [], "carrying": [], "decided": [], "lanes": [], "parts": [], "now": [],
                "changes": [], "smaller": {"count": 0, "since": None, "text": None}, "risks": [], "lists": [],
                "tests": [], "notes": [], "docs": rows}
        with mock.patch.object(fetchlib, "_download", return_value=b"still wrong"):
            result = render.write(found, page, {}, facts)
        whats = [row.get("what") for row in result["risks"]]
        self.assertIn("The diagram program could not be checked", whats)

    def _response(self, chunks):
        class Answer:
            def __init__(self):
                self.chunks = list(chunks)
                self.reads = 0

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size=-1):
                self.reads += 1
                if not self.chunks:
                    return b""
                item = self.chunks.pop(0)
                if isinstance(item, Exception):
                    raise item
                return item

        return Answer()

    def test_download_stops_at_five_megabytes_and_fifteen_seconds(self):
        answer = self._response([b"x" * (1024 * 1024)] * 8)
        with mock.patch.object(fetchlib.urlrequest, "urlopen", return_value=answer):
            with self.assertRaises(Exception):
                fetchlib._download()
        self.assertLessEqual(answer.reads, 8)
        answer = self._response([b"x" * 10] * 50)
        times = iter([0.0, 0.0, 20.0])
        with mock.patch.object(fetchlib.urlrequest, "urlopen", return_value=answer), \
                mock.patch.object(fetchlib.time, "monotonic", side_effect=lambda: next(times, 20.0)):
            with self.assertRaises(Exception):
                fetchlib._download()

    def test_download_runs_at_most_once_a_day_after_failure(self):
        repo = self.repo()
        found = self.proj(repo)
        with mock.patch.object(fetchlib, "_download", side_effect=RuntimeError("offline")) as download:
            self.assertFalse(fetchlib.mermaid(found))
            self.assertFalse(fetchlib.mermaid(found))
            self.assertEqual(download.call_count, 1)
        with mock.patch.object(fetchlib, "_download", side_effect=RuntimeError("offline")) as download, \
                mock.patch.object(fetchlib.time, "time", return_value=time.time() + 86401):
            self.assertFalse(fetchlib.mermaid(found))
            self.assertEqual(download.call_count, 1)
