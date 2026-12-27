"""Fixes round 3: secret lines, clean, no_login, page-data guide."""
import os
from tests.base import BoardTest, fake
from engine import safe


class SafeMoreTest(BoardTest):
    ORDINARY = [
        "commit 8d88ed83a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6",
        "short id 0084c8a and 799343e",
        "sha256:9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        "path /home/user/projects/demo/src/app.py",
        "path docs/architecture/design.md",
        "token=<placeholder>",
        "password: ********",
        "value=$" + "{DATABASE_PASSWORD}",
        "API_KEY",
        "GITHUB_TOKEN",
        "password is short",
        "token: short",
        "the quick brown fox jumps over the lazy dog",
        "version 1.2.3 and 2026-12-27",
        "sk-learn is a library",
        "task-runner",
        "AKIA is not a key",
        "a function named generate_token()",
        "https://example.com/docs/start",
        "user@example.com",
        "Authorization is checked by the server",
        "| Key | Meaning |\n|---|---|\n| retry | Try again later |",
        "| Password | Hint |\n|---|---|\n| ******** | dots |",
        "password = \"\"",
        "test sha256:9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08 ok",
        "'postgres://cms:'+encodeURIComponent(p)+'@127.0.0.1:5432/x'",
        "| dist-tag | version | published |\n|---|---|---|\n| latest | 3.0.0-canary.ab12cd | 2026-12-27 |",
        "| Earlier claim | Correction | Source |\n|---|---|---|\n| old claim | fixed claim | some-file2.md:12-48 |",
        "| Link | Commit | Ticket | Note |\n|---|---|---|---|\n| https://example.com/a/b | 8d88ed83a1b2 | #1234 | Ab3xY9kLmN2pQ7rS |",
        "| Thing | Password |\n|---|---|\n| release | 3.0.0-canary.ab12cd |",
    ]
    DANGEROUS = [
        fake("-----BEGIN ", "RSA PRIVATE KEY", "-----\nMIIE"),
        fake("ghp_", "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"),
        fake("github_pat_", "11ABCDEFG0123456789_abcdefghijklmnop"),
        fake("sk-", "proj-abcDEF1234567890abcdef"),
        fake("AKIA", "ABCDEFGHIJKLMNOP"),
        fake("xoxb-", "123456789012-abcdefghijklmnop"),
        fake("123456789", ":", "AAbbCCddEEffGGhhIIjjKKllMMnnOOppQQrrS"),
        fake("eyJhbGciOiJIUzI1NiJ9.", "eyJzdWIiOiIxMjM0NTY3ODkwIn0.", "abcdefghijklmnop"),
        fake("password=", "Ab3xY9kLmN2pQ7rS"),
        '\"password\": \"' + fake("Ab3", "xY9kLmN2pQ7rS") + '\"',
        "'token' : '" + fake("Z9q", "W8eR7tY6uI5oP4aS") + "'",
        '"api_key": "' + fake("Q1w", "E2rT3yU4iI5oP6a") + '"',
        "https://" + "user" + ":" + fake("pa55", "w0rdXy9") + "@example.com/repo.git",
        "http://" + "alice" + ":" + fake("s3cr", "3tPass") + "@proxy.local:8080/",
        "Authorization: Bearer " + fake("eyJ", "hbGciOiJIUzI1NiJ9.abc.def"),
        "Authorization: Basic " + fake("dXNl", "cjpwYXNzd29yZA=="),
        "| User | Password |\n|---|---|\n| bob | " + fake("Ab3x", "Y9kLmN2pQ7rS") + " |",
        "| id | token |\n|---|---|\n| 1 | " + fake("Zx9Q", "w8Er7Ty6Ui5O") + " |",
        "| name | secret |\n|---|---|\n| a | " + fake("Mn2P", "q7Rs9Tk4Wx5Z") + " |",
        "| step | api key |\n|---|---|\n| x | " + fake("Vb3N", "m6Qw8Er9Ty0U") + " |",
        "| row | user password |\n|---|---|\n| 1 | " + fake("Hj4K", "l5Pq6Rs7Tu8V") + " |",
        "| Ref | Note |\n|---|---|\n| x | " + fake("ghp_", "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5") + " |",
        "credential secret: " + fake("Ab3", "xY9kLmN2pQ7rS"),
        "token=" + fake("Bb4", "yZ0mN3qR8sT5uV6w"),
        "SSL_CERT password = " + fake("Cc5", "zA1nO4rS9tU6vW7x"),
        "| service | passwd |\n|---|---|\n| api | " + fake("Kd6M", "n8Pq0Rs2Tu4V") + " |",
    ]

    def test_30_ordinary_and_26_dangerous_lines(self):
        self.assertEqual(len(self.ORDINARY), 30)
        self.assertEqual(len(self.DANGEROUS), 26)
        self.assertGreaterEqual(safe.RULES, 3)
        for line in self.ORDINARY:
            with self.subTest(ordinary=line[:30]):
                self.assertIsNone(safe.looks_secret(line), line)
        for line in self.DANGEROUS:
            with self.subTest(dangerous=line[:30]):
                self.assertTrue(safe.looks_secret(line), line)

    def test_clean_any_nested_structure(self):
        token = fake("ghp_", "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5")
        data = {"a": ["ok", token], "b": {"c": "fine", token: 1}, "n": 3, "none": None}
        cleaned, hits = safe.clean(data)
        self.assertEqual(cleaned["a"], ["ok", "[hidden: looks like a secret]"])
        self.assertEqual(cleaned["b"]["c"], "fine")
        self.assertEqual(cleaned["b"]["[hidden: looks like a secret]"], 1)
        self.assertTrue(hits)
        self.assertEqual(cleaned["n"], 3)
        self.assertIsNone(cleaned["none"])
        self.assertNotIn(token, repr(cleaned))

    def test_no_login_strips_user_and_password(self):
        self.assertEqual(safe.no_login("https://user:pass@example.com/a/b?x=1"), "https://example.com/a/b?x=1")
        self.assertEqual(safe.no_login("http://alice@host:8080/"), "http://host:8080/")
        self.assertEqual(safe.no_login("https://example.com/a"), "https://example.com/a")
        self.assertEqual(safe.no_login("https://user:pass@host"), "https://host")
        self.assertIsNone(safe.no_login(None))


class PageDataDocTest(BoardTest):
    def test_page_data_documents_later_live_and_denied_docs(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "guides", "page-data.md"), encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("later", text)
        self.assertIn("live", text)
        self.assertIn("deniedDocs", text)
