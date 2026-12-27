"""Tests for setup engine copies, handover, allowances and read-only refresh."""
import json, os, shutil, subprocess
from unittest import mock
from tests.base import BOARD, BoardTest, SKILL_ROOT
from tests.test_sync import settings
from engine import project, setup, setup_extra, store as store_mod, sync, timer, VERSION


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class Fixes2SetupTest(BoardTest):
    def test_engine_copy_prunes_old_copies_and_link_points_to_installed_copy(self):
        repo = self.repo()
        found = project.find(repo)
        source = os.path.join(self.root, "skill")
        write(os.path.join(source, "engine", "__init__.py"), 'VERSION = "%s"\n' % VERSION)
        write(os.path.join(source, "engine", "cli.py"), "def main(): return 0\n")
        write(os.path.join(source, "forms", "note.md"), "note\n")
        write(os.path.join(source, "page", "index.html"), "page\n")
        write(os.path.join(source, "board"), "#!/usr/bin/env python3\n")
        os.chmod(os.path.join(source, "board"), 0o755)
        parent = os.path.join(self.home, "engine")
        for old in ("0.0.1", "0.0.2", "0.0.3"):
            write(os.path.join(parent, old, "board"), "old\n")
        dest = setup_extra.engine_copy(source)
        name = os.path.basename(dest)
        self.assertTrue(name.startswith(VERSION + "-"), name)
        self.assertEqual(len(name), len(VERSION) + 9)
        self.assertEqual(os.path.realpath(dest), os.path.realpath(os.path.join(parent, name)))
        self.assertTrue(os.path.isfile(os.path.join(dest, "files.json")))
        self.assertTrue(os.path.isfile(os.path.join(dest, "board")))
        self.assertTrue(os.path.isfile(os.path.join(dest, "engine", "cli.py")))
        self.assertTrue(os.path.isfile(os.path.join(dest, "page", "index.html")))
        remaining = sorted(os.listdir(parent))
        self.assertEqual(len(remaining), 2)
        self.assertIn(name, remaining)
        self.assertIn("0.0.3", remaining)
        with mock.patch.object(sync, "sync", return_value={"ok": True}):
            lines = setup.run(repo)
        link = os.path.join(self.bin, "board")
        self.assertTrue(os.path.islink(link))
        target = os.path.realpath(link)
        self.assertEqual(os.path.basename(os.path.dirname(target)).split("-")[0], VERSION)
        self.assertTrue(os.path.isfile(target))
        service = open(os.path.join(self.units, timer.SERVICE), encoding="utf-8").read()
        self.assertIn("ExecStart=%s sync --all" % link, service)
        self.assertIn("made the board link", "\n".join(lines))

    def test_skill_board_hands_over_to_newer_installed_engine(self):
        repo = self.repo()
        newer = os.path.join(self.home, "engine", "9.9.9")
        write(os.path.join(newer, "engine", "__init__.py"), 'VERSION = "9.9.9"\n')
        marker = os.path.join(self.root, "newer-ran")
        write(os.path.join(newer, "board"),
              "#!/usr/bin/env python3\nimport sys\nopen(%r, 'w').write(' '.join(sys.argv[1:]))\n" % marker)
        os.chmod(os.path.join(newer, "board"), 0o755)
        setup_extra._write_manifest(newer)
        project.write_json(os.path.join(self.home, "engine.json"),
                           {"version": "9.9.9", "path": newer, "timer": None})
        result = subprocess.run([BOARD, "help"], cwd=repo, capture_output=True, text=True,
                                timeout=20, env=os.environ.copy())
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(marker, "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "help")

    def test_setup_lists_settings_that_need_an_allowance_as_needs_you(self):
        repo = self.repo()
        found = project.find(repo)
        project.register(found, "tester")
        outside = os.path.join(self.root, "outside")
        os.makedirs(outside)
        data = os.path.join(outside, "notes.md")
        write(data, "Some notes\n")
        cfg = settings()
        cfg["adapters"] = {"guesses": {"on": True, "guesses": [{"file": data, "pattern": "TODO"}]}}
        store_mod.Store(found).create(cfg)
        with mock.patch.object(sync, "sync", return_value={"ok": True}):
            lines = setup.run(repo)
        joined = "\n".join(lines)
        self.assertIn("needs you: allow access to %s" % data, joined)
        project.allow(found, os.path.join(outside, "*"))
        with mock.patch.object(sync, "sync", return_value={"ok": True}):
            second = setup.run(repo)
        self.assertNotIn("needs you: allow access to %s" % data, "\n".join(second))

    def test_allowance_lines_suggest_a_pattern_that_allows_and_quote_glob_characters(self):
        repo = self.repo()
        found = project.find(repo)
        outside = os.path.join(self.root, "outside")
        os.makedirs(outside)
        data = os.path.join(outside, "log.md")
        write(data, "log\n")
        folder = os.path.join(outside, "more")
        os.makedirs(folder)
        write(os.path.join(folder, "inner.md"), "inner\n")
        cfg = settings()
        cfg["adapters"] = {"guesses": {"on": True, "guesses": [
            {"file": data, "pattern": "TODO"},
            {"file": folder, "pattern": "TODO"},
            {"file": os.path.join(folder, "*.md"), "pattern": "TODO"}]}}
        lines = setup_extra.allowance_lines(found, cfg)
        joined = "\n".join(lines)
        self.assertIn("needs you: allow access to %s with: board allow %s" % (data, data), joined)
        self.assertIn("needs you: allow access to %s with: board allow '%s'" % (folder, os.path.join(folder, "*")), joined)
        pattern = os.path.join(folder, "*.md")
        self.assertIn("needs you: allow access to %s with: board allow '%s'" % (pattern, pattern), joined)
        project.allow(found, data)
        self.assertTrue(project.allowed(found, data))
