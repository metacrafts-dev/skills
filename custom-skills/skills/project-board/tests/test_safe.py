"""Tests for engine.safe."""
from tests.base import BoardTest, fake

from engine import safe


class SafeTest(BoardTest):
    def test_every_secret_pattern(self):
        tokens = [
            fake("-----BEGIN ", "RSA PRIVATE KEY", "-----\nMIIE"),
            fake("-----BEGIN ", "OPENSSH PRIVATE KEY", "-----"),
            fake("ghp_", "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"),
            fake("github_pat_", "11ABCDEFG0123456789_abcdefghijklmnop"),
            fake("sk-", "proj-abcDEF1234567890abcdef"),
            fake("AKIA", "ABCDEFGHIJKLMNOP"),
            fake("xoxb-", "123456789012-abcdefghijklmnop"),
            fake("xoxp-", "123456789012-abcdefghijklmnop"),
            fake("xoxa-", "123456789012-abcdefghijklmnop"),
            fake("123456789", ":", "AAbbCCddEEffGGhhIIjjKKllMMnnOOppQQrrS"),
            fake("eyJhbGciOiJIUzI1NiJ9.", "eyJzdWIiOiIxMjM0NTY3ODkwIn0.", "abcdefghijklmnop"),
            fake("password=", "Ab3xY9kLmN2pQ7rS"),
            fake("TOKEN: ", "Ab3xY9kLmN2pQ7rS"),
            fake("secret = ", "Ab3xY9kLmN2pQ7rS"),
            fake("API_KEY=", "Ab3xY9kLmN2pQ7rS"),
        ]
        for token in tokens:
            with self.subTest(token=token[:12]):
                name = safe.looks_secret(token)
                self.assertIsInstance(name, str)
                self.assertTrue(name)

    def test_ordinary_text_has_no_secret(self):
        texts = [
            "hello world",
            "the quick brown fox jumps over the lazy dog",
            "password is short",
            "token: short",
            "sk-learn is a library",
            "task-runner",
            "AKIA is not a key",
            "a function named generate_token()",
            "version 1.2.3 and 2026-12-27",
            fake("password=", "a" * 24),
            fake("secret: ", "1234567890123456"),
        ]
        for text in texts:
            with self.subTest(text=text[:20]):
                self.assertIsNone(safe.looks_secret(text))

    def test_denied_paths(self):
        refused = [
            ".env",
            "a/.env.local",
            "/home/u/.env",
            ".env.example",
            "secrets.txt",
            "db/credentials.json",
            "notes/password.md",
            "/home/u/.ssh/id_rsa",
            "cert/server.pem",
            "config/foo.key",
            "cert/client.p12",
        ]
        for path in refused:
            with self.subTest(path=path):
                self.assertTrue(safe.denied(path, []))

        self.assertTrue(safe.denied("build/output.log", ["*.log"]))
        self.assertTrue(safe.denied("notes/private.md", ["notes/*.md"]))
        self.assertFalse(safe.denied("src/app.py", ["*.log"]))
        self.assertFalse(safe.denied("src/app.py", []))
        self.assertFalse(safe.denied("environment.md", []))
        self.assertFalse(safe.denied("keyboard.py", []))
        self.assertFalse(safe.denied("foo.env", []))

    def test_ident_slug(self):
        self.assertEqual(safe.ident("Hello, World!"), "hello-world")
        slug = safe.ident("A" * 80)
        self.assertLessEqual(len(slug), 48)
        self.assertRegex(slug, r"^[a-z0-9][a-z0-9-]*$")
