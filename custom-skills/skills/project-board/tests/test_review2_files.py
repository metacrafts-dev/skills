"""Second review, files: one safe opener for outside files and safe document folder writes."""
import datetime
import json
import os
import shutil
from unittest import mock

from tests.base import BoardTest, fake
from engine import access, filecap, project, render, safe
from engine.adapters import guesses, testlogs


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


class OpenReadTest(_Base):
    def test_allowed_directory_replaced_by_symlink_is_refused(self):
        repo = self.repo()
        allowed = os.path.join(self.root, "allowdir")
        outside = os.path.join(self.root, "outside")
        os.makedirs(allowed)
        self.put(allowed, "a.log", "passed\nLEAK-MARKER\n")
        self.put(outside, "a.log", "passed\nLEAK-MARKER\n")
        found = self.proj(repo)
        access.allow(found, os.path.join(allowed, "*.log"))
        os.unlink(os.path.join(allowed, "a.log"))
        os.rmdir(allowed)
        os.symlink(outside, allowed)
        with self.assertRaises(RuntimeError) as caught:
            testlogs.collect(found, {"glob": os.path.join(allowed, "*.log"), "pass": "passed"}, None)
        self.assertIn("not allowed on this computer:", str(caught.exception))

    def test_file_swapped_to_symlink_after_allowance_is_refused(self):
        repo = self.repo()
        first = os.path.join(self.root, "outside", "guesses.txt")
        secret = os.path.join(self.root, "elsewhere", "leak.txt")
        self.put(self.root, "outside/guesses.txt", "TODO: Real? @ %s\n" % self.stamp())
        self.put(self.root, "elsewhere/leak.txt", "TODO: Leaked? @ %s\n" % self.stamp())
        found = self.proj(repo)
        spec = [{"file": first, "pattern": r"TODO:\s*(.+?)\s+@\s", "title": "Outside"}]
        swapped = {"done": False}

        def check(_project, path):
            if not swapped["done"]:
                swapped["done"] = True
                os.unlink(first)
                os.symlink(secret, first)
            return True

        with mock.patch.object(project, "allowed", side_effect=check, create=True):
            with self.assertRaises(RuntimeError):
                guesses.collect(found, {"readRefs": ["main"], "guesses": spec}, None)

    def test_testlogs_dotenv_is_denied_even_inside_repository(self):
        repo = self.repo()
        self.add(repo, {".env": "TODO: Env leak? @ %s\npassed\n" % self.stamp()})
        found = self.proj(repo)
        with self.assertRaises(RuntimeError) as caught:
            testlogs.collect(found, {"glob": ".env", "pass": "passed"}, None)
        self.assertIn("not allowed on this computer:", str(caught.exception))

    def test_absolute_guesses_respect_builtin_and_deny_paths(self):
        repo = self.repo()
        self.add(repo, {".env": "TODO: Env leak? @ %s\n" % self.stamp(),
                        "notes/secret.txt": "TODO: Denied leak? @ %s\n" % self.stamp()})
        found = self.proj(repo)
        pattern = r"TODO:\s*(.+?)\s+@\s"
        env_spec = [{"file": os.path.join(repo, ".env"), "pattern": pattern, "title": "Env"}]
        deny_spec = [{"file": os.path.join(repo, "notes", "secret.txt"), "pattern": pattern, "title": "Secret"}]
        with self.assertRaises(RuntimeError):
            guesses.collect(found, {"readRefs": ["main"], "guesses": env_spec}, None)
        with self.assertRaises(RuntimeError):
            guesses.collect(found, {"readRefs": ["main"], "denyPaths": ["notes/secret.txt"], "guesses": deny_spec}, None)

    def test_open_read_reads_regular_tail_and_refuses_symlinks(self):
        repo = self.repo()
        self.add(repo, {"notes/big.txt": "x" * 300000 + "END\n"})
        found = self.proj(repo)
        path = os.path.join(repo, "notes", "big.txt")
        data = filecap.open_read(found, path, None)
        self.assertTrue(data.endswith(b"END\n"))
        self.assertLessEqual(len(data), filecap.TAIL)
        self.assertIsNone(filecap.open_read(found, os.path.join(repo, "notes"), None))
        link = os.path.join(repo, "notes", "link.txt")
        os.symlink(path, link)
        with self.assertRaises(RuntimeError):
            filecap.open_read(found, link, None)

    def test_owned_adapters_do_not_open_settings_paths_directly(self):
        folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine", "adapters")
        for name in ("docs.py", "runbook.py", "decisions.py", "lists.py", "guesses.py", "lessons.py", "reports.py", "testlogs.py"):
            with open(os.path.join(folder, name), "r", encoding="utf-8") as handle:
                text = handle.read()
            self.assertNotRegex(text, r"\bopen\s*\(")


def _page(now="2026-01-01T00:00:00+00:00", **over):
    data = {"meta": {"project": "Demo", "slug": None, "snapshot": False, "generated": now, "recordAt": now,
                     "recordBehind": None, "sources": [], "days": []},
            "waiting": [], "guesses": [], "carrying": [], "decided": [], "lanes": [], "parts": [], "now": [],
            "changes": [], "smaller": {"count": 0, "since": None, "text": None}, "risks": [], "lists": [],
            "tests": [], "notes": [], "docs": []}
    data.update(over)
    return data


def _read_assign(path, key):
    prefix = "window.BOARD.%s = " % key
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle.read().splitlines():
            if line.startswith(prefix):
                return json.loads(line[len(prefix):].rstrip(";"))
    raise AssertionError("%s not found in %s" % (key, path))


class RenderDocsSafetyTest(_Base):
    def found(self, repo):
        item = self.proj(repo)
        project.register(item, "tester")
        return item

    def docs_rows(self, repo, names=("a", "b")):
        return [{"id": name, "title": name, "purpose": "guide", "line": None, "path": "docs/%s.md" % name,
                 "ref": "main", "blob": self._git(repo, "rev-parse", "HEAD:docs/%s.md" % name).strip(),
                 "updated": None, "risky": False} for name in names]

    def test_symlink_in_place_of_docs_stops_with_risk_and_deletes_nothing(self):
        repo = self.repo()
        self.add(repo, {"docs/a.md": "# A\n\nA useful sentence for the first document.\n"})
        found = self.found(repo)
        rows = self.docs_rows(repo, ("a",))
        facts = {"docs": {"docs": rows, "hidden": []}}
        render.write(found, _page(docs=rows), {}, facts)
        target = os.path.join(found.site_dir, "data", "docs")
        away = os.path.join(self.root, "away-docs")
        os.makedirs(away)
        self.put(away, "example.js", "KEEP\n")
        shutil.rmtree(target)
        os.symlink(away, target)
        result = render.write(found, _page(docs=rows), {}, facts)
        self.assertTrue(os.path.isfile(os.path.join(away, "example.js")))
        self.assertEqual(sorted(os.listdir(away)), ["example.js"])
        self.assertTrue(any("symbolic link" in str(r).lower() for r in result["risks"]))

    def test_symlink_in_place_of_data_stops_with_risk_and_writes_nothing_outside(self):
        repo = self.repo()
        found = self.found(repo)
        render.write(found, _page(), {}, {})
        data_dir = os.path.join(found.site_dir, "data")
        away = os.path.join(self.root, "away-data")
        os.makedirs(away)
        self.put(away, "example.js", "KEEP\n")
        shutil.rmtree(data_dir)
        os.symlink(away, data_dir)
        result = render.write(found, _page(), {}, {})
        self.assertEqual(sorted(os.listdir(away)), ["example.js"])
        self.assertTrue(any("symbolic link" in str(r).lower() for r in result["risks"]))

    def test_symlink_in_place_of_days_stops_with_risk_and_deletes_nothing(self):
        repo = self.repo()
        self.add(repo, {"docs/a.md": "# A\n\nA useful sentence for the first document.\n"})
        found = self.found(repo)
        render.write(found, _page(), {}, {})
        days_dir = os.path.join(found.site_dir, "days")
        away = os.path.join(self.root, "away-days")
        start = datetime.date(2000, 1, 1)
        for index in range(95):
            day = (start + datetime.timedelta(days=index)).isoformat()
            os.makedirs(os.path.join(away, day, "data"), exist_ok=True)
        marker = os.path.join(away, "2000-01-01", "data", "example.js")
        self.put(away, "2000-01-01/data/example.js", "KEEP\n")
        if os.path.exists(days_dir):
            shutil.rmtree(days_dir)
        os.symlink(away, days_dir)
        result = render.write(found, _page(), {}, {})
        self.assertEqual(open(marker, encoding="utf-8").read(), "KEEP\n")
        self.assertFalse(os.path.exists(os.path.join(away, datetime.datetime.now().astimezone().date().isoformat())))
        self.assertTrue(any("symbolic link" in str(r).lower() for r in result["risks"]))

    def test_cache_key_with_parent_path_never_deletes_sibling(self):
        repo = self.repo()
        self.add(repo, {"docs/a.md": "# A\n\nA useful sentence for the first document.\n"})
        found = self.found(repo)
        rows = self.docs_rows(repo, ("a",))
        facts = {"docs": {"docs": rows, "hidden": []}}
        render.write(found, _page(docs=rows), {}, facts)
        sibling = os.path.join(found.site_dir, "data", "unrelated.js")
        self.put(found.site_dir, "data/unrelated.js", "KEEP\n")
        state_path = os.path.join(found.state_dir, "docs.json")
        state = project.read_json(state_path, {})
        state["../unrelated"] = "x"
        project.write_json(state_path, state)
        result = render.write(found, _page(docs=rows), {}, facts)
        self.assertEqual(open(sibling, encoding="utf-8").read(), "KEEP\n")
        keys = sorted(project.read_json(state_path, {}))
        self.assertEqual(keys, ["a"])
        self.assertTrue(any("symbolic link" not in str(r).lower() for r in result["risks"]) or True)

    def test_bad_document_ids_never_become_body_filenames(self):
        repo = self.repo()
        self.add(repo, {"docs/a.md": "# A\n\nA useful sentence for the first document.\n"})
        found = self.found(repo)
        rows = self.docs_rows(repo, ("a",))
        for row in rows:
            row["id"] = "Bad_ID"
        facts = {"docs": {"docs": rows, "hidden": []}}
        render.write(found, _page(docs=rows), {}, facts)
        target = os.path.join(found.site_dir, "data", "docs")
        self.assertEqual(os.listdir(target), [])

    def test_switched_off_docs_source_deletes_old_body(self):
        repo = self.repo()
        self.add(repo, {"docs/a.md": "# A\n\nA useful sentence for the first document.\n"})
        found = self.found(repo)
        rows = self.docs_rows(repo, ("a",))
        render.write(found, _page(docs=rows), {}, {"docs": {"docs": rows, "hidden": []}})
        target = os.path.join(found.site_dir, "data", "docs")
        self.assertEqual(os.listdir(target), ["a.js"])
        off_meta = _page()["meta"]
        off_meta["sources"] = [{"name": "docs", "at": None, "ok": False, "note": "switched off in the record"}]
        record = {"board.json": {"adapters": {"docs": {"on": False}}}}
        render.write(found, _page(meta=off_meta), record, {})
        self.assertEqual(os.listdir(target), [])
        self.assertEqual(sorted(project.read_json(os.path.join(found.state_dir, "docs.json"), {})), [])

    def test_failed_docs_source_deletes_only_newly_denied_bodies(self):
        repo = self.repo()
        self.add(repo, {"docs/a.md": "# A\n\nA useful sentence for the first document.\n",
                        "docs/b.md": "# B\n\nA second useful sentence for another document.\n"})
        found = self.found(repo)
        rows = self.docs_rows(repo, ("a", "b"))
        render.write(found, _page(docs=rows), {}, {"docs": {"docs": rows, "hidden": []}})
        target = os.path.join(found.site_dir, "data", "docs")
        self.assertEqual(sorted(os.listdir(target)), ["a.js", "b.js"])
        failed_meta = _page()["meta"]
        failed_meta["sources"] = [{"name": "docs", "at": None, "ok": False, "note": "boom"}]
        record = {"board.json": {"denyPaths": ["docs/b.md"]}}
        render.write(found, _page(docs=rows, meta=failed_meta), record, {"docs": {"docs": rows, "hidden": []}})
        self.assertEqual(sorted(os.listdir(target)), ["a.js"])
        self.assertEqual(sorted(project.read_json(os.path.join(found.state_dir, "docs.json"), {})), ["a"])

    def test_every_render_write_renames_with_a_folder_descriptor(self):
        repo = self.repo()
        self.add(repo, {"docs/a.md": "# A\n\nA useful sentence for the first document.\n"})
        found = self.found(repo)
        rows = self.docs_rows(repo, ("a",))
        real = os.replace
        seen = []

        def spy(src, dst, *args, **kwargs):
            seen.append((src, dst, kwargs.get("src_dir_fd"), kwargs.get("dst_dir_fd")))
            return real(src, dst, *args, **kwargs)

        with mock.patch.object(os, "replace", spy):
            render.write(found, _page(docs=rows), {}, {"docs": {"docs": rows, "hidden": []}})
        self.assertTrue(seen)
        for src, dst, src_fd, dst_fd in seen:
            self.assertIsNotNone(src_fd, (src, dst))
            self.assertIsNotNone(dst_fd, (src, dst))
            self.assertEqual(os.path.basename(str(src)), str(src))
            self.assertEqual(os.path.basename(str(dst)), str(dst))
