"""Tests for engine.ring."""
import json, os
from tests.base import BoardTest, fake
from engine import project, ring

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
