"""Fixes round 3: paths outside the repository, central git reading, lists labels, dot folders."""
import datetime
import json
import os
from unittest import mock

from tests.base import BoardTest
from engine import project
from engine.adapters import docs, guesses, lessons, lists, runbook, testlogs


class _Base(BoardTest):
    def put(self, repo, path, content):
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        mode = "wb" if isinstance(content, bytes) else "w"
        kwargs = {} if isinstance(content, bytes) else {"encoding": "utf-8"}
        with open(full, mode, **kwargs) as handle:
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

    def stamp(self, minutes_ago=10):
        moment = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes_ago)
        return moment.isoformat(timespec="seconds")


class OutsideFilesTest(_Base):
    def test_guesses_outside_needs_allowed_and_reports_the_pattern(self):
        repo = self.repo()
        outside = os.path.join(self.root, "outside", "guesses.txt")
        self.put(self.root, "outside/guesses.txt", "TODO: Should we go? @ %s\n" % self.stamp())
        spec = [{"file": outside, "pattern": r"TODO:\s*(.+?)\s+@\s", "title": "Outside"}]
        found = self.proj(repo)
        with self.assertRaises(RuntimeError) as caught:
            guesses.collect(found, {"readRefs": ["main"], "guesses": spec}, None)
        message = "not allowed on this computer: %s. Run: board allow '%s'" % (outside, outside)
        self.assertEqual(str(caught.exception), message)
        with mock.patch.object(project, "allowed", side_effect=lambda p, path: path == os.path.realpath(outside), create=True):
            rows = guesses.collect(found, {"readRefs": ["main"], "guesses": spec}, None)["guesses"]
        self.assertEqual([r["title"] for r in rows], ["Should we go?"])

    def test_guesses_symlink_inside_escaping_is_not_allowed(self):
        repo = self.repo()
        outside = os.path.join(self.root, "outside", "real.txt")
        self.put(self.root, "outside/real.txt", "TODO: Escaped? @ %s\n" % self.stamp())
        os.makedirs(os.path.join(repo, "notes"), exist_ok=True)
        link = os.path.join(repo, "notes", "link.txt")
        os.symlink(outside, link)
        spec = [{"file": link, "pattern": r"TODO:\s*(.+?)\s+@\s", "title": "Link"}]
        with self.assertRaises(RuntimeError) as caught:
            guesses.collect(self.proj(repo), {"readRefs": ["main"], "guesses": spec}, None)
        self.assertIn("not allowed on this computer:", str(caught.exception))

    def test_guesses_last_256kb_cut_and_pattern_refusals(self):
        repo = self.repo()
        recent = self.stamp()
        big = "TODO: Old question? @ %s\n" % recent + "x" * 300000 + "\nTODO: New question? @ %s\n" % recent
        self.put(repo, "notes/big.txt", big)
        long_pattern = "A" * 301
        self.put(repo, "notes/long.txt", "A" * 301 + " @ %s\n" % recent)
        self.put(repo, "notes/nest.txt", "TODO: aaa @ %s\n" % recent)
        self.put(repo, "notes/cut.txt", "x" * 2500 + " TODO: Cut away? @ %s\n" % recent)
        self.commit(repo)
        specs = [
            {"file": "notes/big.txt", "pattern": r"TODO:\s*(.+?)\s+@\s", "title": "Big"},
            {"file": "notes/long.txt", "pattern": long_pattern, "title": "Long"},
            {"file": "notes/nest.txt", "pattern": r"TODO:\s*(a+)+\s+@", "title": "Nest"},
            {"file": "notes/cut.txt", "pattern": r"TODO:\s*(.+?)\s+@\s", "title": "Cut"},
        ]
        rows = guesses.collect(self.proj(repo), {"readRefs": ["main"], "guesses": specs}, None)["guesses"]
        self.assertEqual([r["title"] for r in rows], ["New question?"])

    def test_testlogs_outside_and_symlink_need_allowed_and_last_256kb(self):
        repo = self.repo()
        outside_glob = os.path.join(self.root, "outside", "*.log")
        self.put(self.root, "outside/a.log", "passed\n")
        with self.assertRaises(RuntimeError) as caught:
            testlogs.collect(self.proj(repo), {"glob": outside_glob, "pass": "passed"}, None)
        self.assertEqual(str(caught.exception),
                         "not allowed on this computer: %s. Run: board allow '%s'" % (outside_glob, outside_glob))
        with mock.patch.object(project, "allowed", return_value=True, create=True):
            runs = testlogs.collect(self.proj(repo), {"glob": outside_glob, "pass": "passed"}, None)["runs"]
        self.assertEqual(len(runs), 1)
        os.makedirs(os.path.join(repo, "logs"), exist_ok=True)
        os.symlink(os.path.join(self.root, "outside", "a.log"), os.path.join(repo, "logs", "link.log"))
        with self.assertRaises(RuntimeError):
            testlogs.collect(self.proj(repo), {"glob": "logs/*.log", "pass": "passed"}, None)
        os.unlink(os.path.join(repo, "logs", "link.log"))
        body = "passed\n" + "x" * 200000 + "\nfailed\n" + "y" * 150000
        log = os.path.join(repo, "logs", "big.log")
        with open(log, "w", encoding="utf-8") as handle:
            handle.write(body)
        runs = testlogs.collect(self.proj(repo), {"glob": "logs/*.log", "pass": "passed", "fail": "failed"}, None)["runs"]
        self.assertEqual(len(runs), 1)
        self.assertIs(runs[0]["ok"], False)

    def test_testlogs_patterns_refused_and_lines_cut(self):
        repo = self.repo()
        self.put(repo, "logs/a.log", "passed\n" + "z" * 2500 + " token\n")
        cfg = {"glob": "logs/a.log", "pass": "(" + "a" * 300 + ")", "commit": "token"}
        runs = testlogs.collect(self.proj(repo), cfg, None)["runs"]
        self.assertEqual(len(runs), 1)
        self.assertIsNone(runs[0]["ok"])
        self.assertIsNone(runs[0]["commit"])
        self.put(repo, "logs/b.log", "passed\naaa token\n")
        cfg = {"glob": "logs/b.log", "pass": "passed", "commit": "(a+)+ token"}
        runs = testlogs.collect(self.proj(repo), cfg, None)["runs"]
        self.assertIsNone(runs[0]["commit"])


class CentralGitTest(_Base):
    def test_runbook_ignores_denied_paths_and_symlinks(self):
        repo = self.repo()
        self.add(repo, {
            "AGENTS.md": "# Notes\n\n## Gates\n\n" + "`" * 3 + "sh\necho FORBIDDEN-GATE\n" + "`" * 3 + "\n",
            "scripts/.env": "#!/bin/sh\n# FORBIDDEN-ENV-COMMENT\necho hi\n",
            "scripts/deploy.sh": "#!/bin/sh\n# FORBIDDEN-SCRIPT\necho hi\n",
            "scripts/keep.sh": "#!/bin/sh\n# Allowed script\necho hi\n",
        })
        os.symlink("keep.sh", os.path.join(repo, "scripts", "link.sh"))
        self.commit(repo)
        settings = {"readRefs": ["main"], "denyPaths": ["AGENTS.md", "scripts/deploy.sh"]}
        text = runbook.collect(self.proj(repo), settings, None)["markdown"]
        self.assertNotIn("FORBIDDEN-GATE", text)
        self.assertNotIn("FORBIDDEN-ENV-COMMENT", text)
        self.assertNotIn("FORBIDDEN-SCRIPT", text)
        self.assertIn("Allowed script", text)
        self.assertNotIn("link.sh", text)

    def test_lists_label_comes_only_from_allowed_keys(self):
        repo = self.repo()
        self.add(repo, {
            "data/pw.json": json.dumps([{"password": "Abcdef123456789", "status": "paper"}]),
            "data/named.json": json.dumps([{"name": "Allowed name", "status": "paper"}]),
            "docs/board.md": "| Box | Password |\n|---|---|\n| [ ] | Abcdef123456789 |\n",
            ".env": "- [ ] forbidden secret item\n",
        })
        settings = {"readRefs": ["main"], "lists": [
            {"name": "Pw", "path": "data/pw.json", "kind": "json", "key": "status", "value": "paper"},
            {"name": "Named", "path": "data/named.json", "kind": "json", "key": "status", "value": "paper"},
            {"name": "Table", "path": "docs/board.md", "kind": "table"},
            {"name": "Env", "path": ".env", "kind": "checklist"},
        ]}
        rows = {r["name"]: r for r in lists.collect(self.proj(repo), settings, None)["lists"]}
        self.assertEqual(sorted(rows), ["Named", "Pw", "Table"])
        self.assertEqual(rows["Named"]["next"], "Allowed name")
        self.assertIsNone(rows["Pw"]["next"])
        self.assertIsNone(rows["Table"]["next"])

    def test_guesses_relative_denied_or_symlink_are_not_read(self):
        repo = self.repo()
        recent = self.stamp()
        self.add(repo, {
            ".env": "TODO: Env question? @ %s\n" % recent,
            "notes/secret.txt": "TODO: Denied question? @ %s\n" % recent,
            "notes/real.txt": "TODO: Real question? @ %s\n" % recent,
        })
        os.symlink("real.txt", os.path.join(repo, "notes", "link.txt"))
        self.commit(repo)
        specs = [{"file": name, "pattern": r"TODO:\s*(.+?)\s+@\s", "title": name}
                 for name in (".env", "notes/secret.txt", "notes/link.txt")]
        rows = guesses.collect(self.proj(repo), {"readRefs": ["main"], "denyPaths": ["notes/secret.txt"], "guesses": specs}, None)["guesses"]
        self.assertEqual(rows, [])


class DocsAndPatternsTest(_Base):
    def test_docs_ignore_dot_folders_and_lessons_stay_30(self):
        repo = self.repo()
        files = {"docs/real.md": "# Real\n\nA real document with a useful sentence here.\n",
                 ".claude/notes.md": "# Claude\n\nA note in a dot folder that is not a document.\n",
                 ".github/guide.md": "# GitHub\n\nA guide in GitHub that is not a document.\n",
                 ".agents/rules.md": "# Agents\n\nRules in a dot folder that are not documents.\n",
                 "node_modules/pkg/readme.md": "# Package\n\nReadme inside node modules.\n"}
        for number in range(200):
            files[".trail/learnings/note-%03d.md" % number] = "---\ntitle: Note %d\ndate: 2026-01-%02d\n---\n# Note\n" % (
                number, number % 28 + 1)
        self.add(repo, files)
        found = self.proj(repo)
        result = docs.collect(found, {"readRefs": ["main"]}, None)
        paths = [d["path"] for d in result["docs"]]
        self.assertIn("docs/real.md", paths)
        self.assertFalse(any(p.startswith((".trail/", ".claude/", ".agents/", ".github/", "node_modules/")) for p in paths))
        lessons_rows = lessons.collect(found, {"readRefs": ["main"]}, None)["lessons"]
        self.assertEqual(len(lessons_rows), 30)
        self.assertTrue(all(row["path"].startswith(".trail/learnings/") for row in lessons_rows))
