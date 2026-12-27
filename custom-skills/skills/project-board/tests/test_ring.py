"""Tests for engine.ring."""
import datetime, json, os
from unittest import mock
from tests.base import BoardTest, fake
from engine import project, ring, store as store_mod, sync, sync_sources

T1 = "2026-01-02T00:00:00+00:00"
T2 = "2026-01-03T00:00:00+00:00"


def settings():
    return {"projectBoard": 1, "name": "demo", "mainRef": "main", "readRefs": [], "denyPaths": [],
            "adapters": {}, "lanes": [{"id": "core", "name": "Core", "serial": True}],
            "limits": {"recordBehindMinutes": 60, "questionHours": 24, "silentMinutes": 20}, "push": False}

class RingTest(BoardTest):
    def setup_ring(self, found):
        os.makedirs(self.config, exist_ok=True)
        token = fake("123456:", "A" * 30)
        token_path = os.path.join(self.config, "token.json")
        chat_path = os.path.join(self.config, "chat.txt")
        with open(token_path, "w", encoding="utf-8") as handle:
            json.dump({"bot": token}, handle)
        with open(chat_path, "w", encoding="utf-8") as handle:
            handle.write("424242\n")
        project.write_json(os.path.join(self.config, "ring.json"),
                           {"tokenFile": "token.json", "tokenKey": "bot",
                            "chatIdFile": "chat.txt", "link": "https://example.test/board"})
        return token

    def log_text(self):
        try:
            with open(os.path.join(self.home, "dry.log"), "r", encoding="utf-8") as handle:
                return handle.read()
        except OSError:
            return ""

    def curls(self):
        return [line for line in self.log_text().splitlines() if line.startswith("curl ")]

    def test_first_refresh_marks_grouped_message_escaped_and_no_token_in_arguments(self):
        repo = self.repo()
        found = project.find(repo)
        token = self.setup_ring(found)
        q0 = {"id": "q0", "ask": "Old question", "asked": "2026-01-01T00:00:00+00:00"}
        ring.ring(found, [q0], None)
        self.assertEqual(self.curls(), [])
        self.assertTrue(os.path.isfile(os.path.join(found.state_dir, "rung.json")))
        waiting = [q0]
        for i in range(1, 8):
            ask = "Question %d" % i
            if i == 2:
                ask = "Run <script> & check"
            waiting.append({"id": "q%d" % i, "ask": ask, "asked": "2026-01-02T00:00:0%d+00:00" % i})
        ring.ring(found, waiting, None)
        calls = self.curls()
        self.assertEqual(len(calls), 1)
        log = self.log_text()
        self.assertNotIn(token, log)
        self.assertIn("<b>[%s] needs you</b>" % found.name, log)
        self.assertIn("&lt;script&gt; &amp; check", log)
        self.assertIn("Question 1", log)
        self.assertIn("Question 5", log)
        self.assertNotIn("Question 6", log)
        self.assertNotIn("Question 7", log)
        self.assertIn("and 2 more", log)
        self.assertIn("https://example.test/board", log)
        self.assertNotIn("Old question", log)
        ring.ring(found, waiting, None)
        self.assertEqual(len(self.curls()), 1)

    def test_failed_send_retried_at_most_five_times(self):
        repo = self.repo()
        found = project.find(repo)
        token = self.setup_ring(found)
        q1 = {"id": "q1", "ask": "Marked on first refresh", "asked": "2026-01-01T00:00:00+00:00"}
        ring.ring(found, [q1], None)
        dry = os.path.join(self.home, "dry")
        os.makedirs(dry, exist_ok=True)
        project.write_json(os.path.join(dry, "curl.json"), {"ok": False})
        waiting = [q1, {"id": "q2", "ask": "Try me", "asked": "2026-01-02T00:00:00+00:00"}]
        for _ in range(6):
            result = ring.ring(found, waiting, None)
        self.assertEqual(result, "nothing new")
        self.assertEqual(len(self.curls()), 5)
        self.assertNotIn(token, self.log_text())
        os.unlink(os.path.join(dry, "curl.json"))
        waiting.append({"id": "q3", "ask": "Fresh", "asked": "2026-01-03T00:00:00+00:00"})
        self.assertEqual(ring.ring(found, waiting, None), "rung 1")
        self.assertEqual(len(self.curls()), 6)
        self.assertIn("Fresh", self.log_text())

    def test_stopped_rings_once_per_stop(self):
        repo = self.repo()
        found = project.find(repo)
        self.setup_ring(found)
        ring.ring(found, [], None)
        self.assertEqual(self.curls(), [])
        ring.ring(found, [], True)
        self.assertEqual(len(self.curls()), 1)
        self.assertIn("Updating stopped", self.log_text())
        ring.ring(found, [], True)
        self.assertEqual(len(self.curls()), 1)
        ring.ring(found, [], False)
        ring.ring(found, [], True)
        self.assertEqual(len(self.curls()), 2)

    def test_later_question_never_rings_and_rings_when_later_is_removed(self):
        repo = self.repo()
        found = project.find(repo)
        self.setup_ring(found)
        later = {"id": "q1", "ask": "Wait for later", "asked": "2026-01-01T00:00:00+00:00", "later": True}
        ring.ring(found, [later], None)
        self.assertEqual(self.curls(), [])
        now = dict(later, later=False)
        self.assertEqual(ring.ring(found, [now], None), "rung 1")
        self.assertEqual(len(self.curls()), 1)
        self.assertIn("Wait for later", self.log_text())
        ring.ring(found, [now], None)
        self.assertEqual(len(self.curls()), 1)

    def test_ring_curl_keeps_address_chat_and_text_on_stdin_only(self):
        repo = self.repo()
        found = project.find(repo)
        token = self.setup_ring(found)
        ring.ring(found, [], None)
        ring.ring(found, [{"id": "q1", "ask": "A clean question", "asked": "2026-01-02T00:00:00+00:00"}], None)
        lines = self.log_text().splitlines()
        curl = [line for line in lines if line.startswith("curl ")]
        self.assertEqual(len(curl), 1)
        self.assertTrue(curl[0].startswith("curl 5 "))
        self.assertNotIn(token, self.log_text())
        self.assertNotIn("424242", self.log_text())
        self.assertNotIn("api.telegram.org", self.log_text())
        self.assertIn("A clean question", self.log_text())

    def test_secret_reads_dotenv_quotes_export_comments_and_never_a_whole_file(self):
        found = project.find(self.repo())
        os.makedirs(self.config, exist_ok=True)
        path = os.path.join(self.config, "token.env")
        cases = [
            ("BOT_TOKEN=plain123\n", "plain123"),
            ("export BOT_TOKEN=plain123\n", "plain123"),
            ("  export   BOT_TOKEN = plain123  \n", "plain123"),
            ('BOT_TOKEN="quoted value"\n', "quoted value"),
            ("BOT_TOKEN='single quoted'\n", "single quoted"),
            ("# BOT_TOKEN=nope\nOTHER_KEY=x\nexport BOT_TOKEN = 'real one'\n", "real one"),
            ("BOT_TOKEN=   \n", None),
        ]
        for text, want in cases:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            self.assertEqual(ring._secret(path, "BOT_TOKEN"), want, text)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("OTHER=one\nMORE=two\n")
        self.assertIsNone(ring._secret(path, "BOT_TOKEN"))  # a whole dotenv is never the secret
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("just-a-bare-token\n")
        self.assertEqual(ring._secret(path, "BOT_TOKEN"), "just-a-bare-token")  # no = anywhere: the bare text

    def test_a_keyless_whole_file_is_trouble_and_rings_nothing(self):
        found = project.find(self.repo())
        os.makedirs(self.config, exist_ok=True)
        token_path = os.path.join(self.config, "token.env")
        chat_path = os.path.join(self.config, "chat.txt")
        with open(token_path, "w", encoding="utf-8") as handle:
            handle.write("OTHER=one\n")
        with open(chat_path, "w", encoding="utf-8") as handle:
            handle.write("424242\n")
        project.write_json(os.path.join(self.config, "ring.json"),
                           {"tokenFile": "token.env", "tokenKey": "BOT_TOKEN", "chatIdFile": "chat.txt"})
        ring.ring(found, [], None)  # the first refresh only marks
        self.assertEqual(ring.ring(found, [{"id": "q1", "ask": "Hi", "asked": T1}], None), "no ring settings")
        self.assertEqual(self.curls(), [])
        self.assertEqual(ring.trouble(found),
                         "Messages to the phone cannot be sent: %s gives no key" % token_path)

    def test_a_missing_token_file_is_trouble_while_ring_json_exists(self):
        found = project.find(self.repo())
        os.makedirs(self.config, exist_ok=True)
        token_path = os.path.join(self.config, "token.env")
        with open(os.path.join(self.config, "chat.txt"), "w", encoding="utf-8") as handle:
            handle.write("424242\n")
        project.write_json(os.path.join(self.config, "ring.json"),
                           {"tokenFile": "token.env", "tokenKey": "BOT_TOKEN", "chatIdFile": "chat.txt"})
        self.assertEqual(ring.trouble(found),
                         "Messages to the phone cannot be sent: %s gives no key" % token_path)
        with open(os.path.join(self.config, "ring.json"), "w", encoding="utf-8") as handle:
            handle.write("{}")
        self.assertIsNone(ring.trouble(found))  # no usable ring.json: no trouble

    def test_the_curl_stdin_config_holds_the_right_address(self):
        found = project.find(self.repo())
        token = self.setup_ring(found)
        seen = {}

        def fake_run(program, args, input=None, timeout=20, check=True):
            seen.update({"program": program, "args": args, "input": input})
            return '{"ok": true}'

        with mock.patch.object(project, "run", fake_run):
            ring.ring(found, [], None)  # the first refresh only marks
            self.assertEqual(ring.ring(found, [{"id": "q1", "ask": "Hello", "asked": T1}], None), "rung 1")
        self.assertEqual(seen["program"], "curl")
        self.assertEqual(seen["args"], ["-sS", "--max-time", "20", "--config", "-"])
        self.assertIn('url = "https://api.telegram.org/bot%s/sendMessage"' % token, seen["input"])
        self.assertIn('data-urlencode = "chat_id=424242"', seen["input"])
        self.assertIn('data-urlencode = "parse_mode=HTML"', seen["input"])
        self.assertIn("Hello", seen["input"])
        self.assertNotIn(token, self.log_text())
        self.assertNotIn("424242", self.log_text())

    def test_failing_says_why_then_retries_hourly_then_success_clears_it(self):
        found = project.find(self.repo())
        self.setup_ring(found)
        dry = os.path.join(self.home, "dry")
        os.makedirs(dry, exist_ok=True)
        project.write_json(os.path.join(dry, "curl.json"),
                           {"stdout": '{"ok": false, "description": "Not Found"}'})
        waiting = [{"id": "q1", "ask": "One", "asked": T1}, {"id": "q2", "ask": "Two", "asked": T2}]
        ring.ring(found, [], None)  # the first refresh only marks
        self.assertEqual(ring.ring(found, waiting, None), "send failed")
        path = os.path.join(found.state_dir, "rung.json")
        rung = project.read_json(path)
        self.assertEqual(rung["failing"]["why"], "Not Found")
        self.assertTrue(rung["failing"]["since"])
        self.assertEqual(rung["questions"]["q1"]["tries"], 1)
        self.assertEqual(rung["questions"]["q1"]["done"], False)
        sentence = ring.trouble(found)
        self.assertTrue(sentence.startswith("Messages to the phone fail since "))
        self.assertIn(": Not Found", sentence)
        self.assertNotIn(fake("123456:", "A" * 30), sentence)

        def set_tries(last_try):
            state = project.read_json(path)
            for qid in ("q1", "q2"):
                state["questions"][qid].update({"tries": 5, "lastTry": last_try})
            project.write_json(path, state)

        set_tries(project.now())
        before = len(self.curls())
        self.assertEqual(ring.ring(found, waiting, None), "nothing new")  # tried seconds ago: at most hourly
        self.assertEqual(len(self.curls()), before)
        future = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2)).isoformat()
        set_tries(future)
        self.assertEqual(ring.ring(found, waiting, None), "send failed")  # a time in the future counts as due
        self.assertEqual(len(self.curls()), before + 1)
        hours_ago = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=2)).isoformat()
        set_tries(hours_ago)
        self.assertEqual(ring.ring(found, waiting, None), "send failed")  # an old try is due again
        self.assertEqual(len(self.curls()), before + 2)
        project.write_json(os.path.join(dry, "curl.json"), {"stdout": '{"ok": true}'})
        set_tries(hours_ago)
        self.assertEqual(ring.ring(found, waiting, None), "rung 1")  # one message for all still waiting
        self.assertEqual(len(self.curls()), before + 3)
        state = project.read_json(path)
        self.assertNotIn("failing", state)
        for qid in ("q1", "q2"):
            self.assertTrue(state["questions"][qid]["done"])
        self.assertIsNone(ring.trouble(found))

    def test_old_done_entries_with_five_tries_ring_once_more(self):
        found = project.find(self.repo())
        self.setup_ring(found)
        path = os.path.join(found.state_dir, "rung.json")
        ring.ring(found, [], None)  # the first refresh makes rung.json
        project.write_json(path, {"questions": {"q1": {"asked": T1, "done": True, "tries": 5}}, "stopped": None})
        waiting = [{"id": "q1", "ask": "Never sent", "asked": T1}]
        self.assertEqual(ring.ring(found, waiting, None), "rung 1")  # never sent: it rings again
        self.assertEqual(len(self.curls()), 1)
        state = project.read_json(path)
        self.assertTrue(state["questions"]["q1"]["done"])
        self.assertEqual(ring.ring(found, waiting, None), "nothing new")  # answered questions do not ring
        self.assertEqual(len(self.curls()), 1)

    def test_the_trouble_sentence_shows_on_the_page_and_in_check(self):
        repo = self.repo()
        found = project.find(repo)
        token = self.setup_ring(found)
        project.register(found, "tester")
        store_mod.Store(found).create(settings())
        dry = os.path.join(self.home, "dry")
        os.makedirs(dry, exist_ok=True)
        project.write_json(os.path.join(dry, "curl.json"),
                           {"stdout": '{"ok": false, "description": "chat not found"}'})
        ring.ring(found, [], None)  # the first refresh only marks
        ring.ring(found, [{"id": "q1", "ask": "Hello there", "asked": T1}], None)  # failing lands in rung.json
        with mock.patch.object(sync_sources, "adapters", return_value=[]):
            sync.sync(found, "tester")  # the next refresh shows the sentence as a risk
        with open(os.path.join(found.site_dir, "data", "risks.js"), encoding="utf-8") as handle:
            risks_text = handle.read()
        self.assertIn("Messages to the phone fail since", risks_text)
        self.assertNotIn(token, risks_text)
        code, out = self.board("check", cwd=repo)
        self.assertEqual(code, 0, out)
        self.assertIn("Messages to the phone fail since", out)
        self.assertNotIn(token, out)
        self.assertNotIn("424242", out)
