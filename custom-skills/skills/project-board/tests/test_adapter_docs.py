"""Tests for engine.adapters.docs."""
import os, time
from tests.base import BoardTest
from engine import project
from engine.adapters import docs

class _Base(BoardTest):
    def put(self, repo, path, content):
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        if isinstance(content, bytes):
            with open(full, "wb") as handle: handle.write(content)
        else:
            with open(full, "w", encoding="utf-8") as handle: handle.write(content)

    def commit(self, repo, message="add"):
        self._git(repo, "add", "-A")
        self._git(repo, "commit", "-q", "-m", message)

    def add(self, repo, files, message="add"):
        for path, content in files.items(): self.put(repo, path, content)
        self.commit(repo, message)

    def run_docs(self, repo, settings=None):
        return docs.collect(project.find(repo), settings or {"readRefs": ["main"]}, None)

    def by_path(self, result):
        return {item["path"]: item for item in result["docs"]}

class DocsReadTest(_Base):
    def test_reads_git_not_working_folder_and_ref_order(self):
        repo = self.repo()
        self.add(repo, {"docs/a.md": "# Main A\n\nThe main version has a useful sentence for the reader.\n"})
        self._git(repo, "checkout", "-q", "-b", "other")
        self.add(repo, {"docs/a.md": "# Other A\n\nThe other version has a useful sentence for the reader.\n",
                        "docs/b.md": "# Other B\n\nThis file only exists on the other branch for now.\n"})
        self._git(repo, "checkout", "-q", "main")
        self.put(repo, "docs/a.md", "# Dirty\n\nWorking folder text that is long enough to matter.\n")
        self.put(repo, "docs/untracked.md", "# Untracked\n\nUntracked text that is long enough to matter.\n")

        result = self.run_docs(repo, {"readRefs": ["absent-ref", "other", "main"]})
        items = self.by_path(result)
        self.assertIn("docs/a.md", items)
        self.assertIn("docs/b.md", items)
        self.assertNotIn("docs/untracked.md", items)
        self.assertEqual(items["docs/a.md"]["title"], "Other A")
        self.assertEqual(items["docs/a.md"]["ref"], "other")

        limited = self.run_docs(repo, {"readRefs": [{"ref": "main", "paths": ["docs/a.md"]}, "other"]})
        items = self.by_path(limited)
        self.assertEqual(items["docs/a.md"]["title"], "Main A")
        self.assertEqual(items["docs/a.md"]["ref"], "main")
        self.assertEqual(items["docs/b.md"]["ref"], "other")

        missing = self.run_docs(repo, {"readRefs": ["no-such-ref"]})
        self.assertEqual(missing, {"docs": [], "hidden": [], "deniedCount": 0})
        self.assertFalse(docs.detect(project.find(repo), {"readRefs": ["no-such-ref"]}))

    def test_origin_ref_maps_to_project_board_heads(self):
        repo = self.repo()
        self._git(repo, "checkout", "-q", "-b", "feature")
        self.add(repo, {"docs/c.md": "# Feature C\n\nThe feature branch has a useful sentence for the reader.\n"})
        self._git(repo, "checkout", "-q", "main")
        sha = self._git(repo, "rev-parse", "feature").strip()
        self._git(repo, "update-ref", "refs/project-board/heads/feature", sha)
        result = self.run_docs(repo, {"readRefs": ["origin/feature"]})
        items = self.by_path(result)
        self.assertEqual(items["docs/c.md"]["title"], "Feature C")
        self.assertEqual(items["docs/c.md"]["ref"], "origin/feature")

    def test_filters_hidden_skips_denied_symlink_huge_and_binary(self):
        repo = self.repo()
        self.add(repo, {
            "docs/good.md": "# Good\n\nA useful sentence that says something real about this project.\n",
            "CHANGELOG.md": "# Changelog\n\nSomething changed in this release for every user.\n",
            "node_modules/pkg/readme.md": "# Ignored\n\nThis file lives in node_modules and is skipped.\n",
            "vendor/v.md": "# Vendor\n\nThis file lives in vendor and is skipped by the docs.\n",
            "dist/d.md": "# Dist\n\nThis file lives in dist and is skipped by the docs.\n",
            ".trail/cache/c.md": "# Cache\n\nThis file lives in the trail cache and is skipped.\n",
            "notes/readme.txt": "not markdown at all but long enough to be a sentence\n",
            "docs/secret.md": "# Secret\n\nThis file should be hidden because its path is denied.\n",
            "docs/denied-by-setting.md": "# Denied\n\nThis file is denied by a settings pattern.\n",
            "docs/bad.md": b"\xff\xfe\x00 not utf-8 at all\n",
            "docs/huge.md": b"# Huge\n\n" + b"a" * (400 * 1024 + 100),
        })
        self.put(repo, "docs/link.md", "placeholder")
        os.remove(os.path.join(repo, "docs/link.md"))
        os.symlink("good.md", os.path.join(repo, "docs/link.md"))
        self.commit(repo)
        result = self.run_docs(repo, {"readRefs": ["main"], "denyPaths": ["docs/denied-*"]})
        paths = [item["path"] for item in result["docs"]]
        self.assertIn("docs/good.md", paths)
        self.assertIn("CHANGELOG.md", paths)
        for skipped in ("node_modules/pkg/readme.md", "vendor/v.md", "dist/d.md", ".trail/cache/c.md", "notes/readme.txt"):
            self.assertNotIn(skipped, paths)
        hidden = {item["path"]: item["why"] for item in result["hidden"]}
        self.assertEqual(hidden.get("docs/secret.md"), "denied path")
        self.assertNotIn("docs/denied-by-setting.md", hidden)
        self.assertEqual(result.get("deniedCount"), 1)
        self.assertEqual(hidden.get("docs/bad.md"), "not UTF-8")
        self.assertEqual(hidden.get("docs/huge.md"), "too large")
        self.assertEqual(hidden.get("docs/link.md"), "symlink")
        self.assertTrue(docs.detect(project.find(repo), {"readRefs": ["main"]}))

    def test_limit_600_and_unique_ids(self):
        repo = self.repo()
        files = {}
        for number in range(600):
            files["docs/doc-%04d.md" % number] = "# Doc %d\n\nA useful sentence for document number %d here.\n" % (number, number)
        files["docs/collide one.md"] = "# One\n\nA useful sentence for the first colliding document path.\n"
        files["docs/collide-one.md"] = "# Two\n\nA useful sentence for the second colliding document path.\n"
        self.add(repo, files)
        result = self.run_docs(repo)
        self.assertEqual(len(result["docs"]), 600)
        self.assertTrue(any(item["why"] == "over the limit" for item in result["hidden"]))
        ids = [item["id"] for item in result["docs"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_unique_ids_for_same_slug(self):
        repo = self.repo()
        self.add(repo, {
            "docs/same name.md": "# Same One\n\nA useful sentence for the first same slug document.\n",
            "docs/same-name.md": "# Same Two\n\nA useful sentence for the second same slug document.\n",
        })
        result = self.run_docs(repo)
        ids = [item["id"] for item in result["docs"] if item["path"].startswith("docs/same")]
        self.assertEqual(len(ids), 2)
        self.assertEqual(len(set(ids)), 2)
        self.assertTrue(all(item_id.startswith("docs-same-name") for item_id in ids))

class DocsRulesTest(_Base):
    def test_purpose_by_path_title_and_settings(self):
        repo = self.repo()
        self.add(repo, {
            "docs/ops/deploy.md": "# Deploy steps\n\nHow to deploy the site with a long enough sentence.\n",
            "runbooks/restore.md": "# Restore\n\nHow to restore the data with a long enough sentence.\n",
            "docs/backup.md": "# Backup notes\n\nCopy the records every night with this long sentence.\n",
            "docs/adr/0001-one.md": "# ADR one\n\nA decision record with a long enough sentence here.\n",
            "docs/decisions/0002-two.md": "# ADR two\n\nAnother decision record with a long enough sentence.\n",
            "adr/0003-three.md": "# ADR three\n\nA third decision record with a long enough sentence.\n",
            "docs/plans/next.md": "# Next plan\n\nWhat the team does next with a long enough sentence.\n",
            "docs/specs/api.md": "# API spec\n\nThe API specification with a long enough sentence here.\n",
            "ROADMAP.md": "# Roadmap\n\nThe roadmap for the coming months with a long sentence.\n",
            "docs/design/modules/core.md": "# Core module\n\nThe core module plan with a long enough sentence.\n",
            "docs/design/page.md": "# Page design\n\nHow the page is designed with a long enough sentence.\n",
            "docs/architecture/store.md": "# Store architecture\n\nHow the store is built with a long enough sentence.\n",
            "docs/research/cache.md": "# Cache research\n\nWhat we learned about caching with a long sentence.\n",
            "docs/prior-art/p.md": "# Prior art\n\nOther projects solving this with a long enough sentence.\n",
            "reports/r.md": "# Report\n\nA report about the work with a long enough sentence here.\n",
            "docs/guide.md": "# Writing guide\n\nShort plain words for the notices with a long sentence.\n",
            "docs/custom.md": "# Custom file\n\nA custom purpose override with a long enough sentence.\n",
        })
        settings = {"readRefs": ["main"], "purposes": {"docs/custom*": "gallery"}}
        result = self.run_docs(repo, settings)
        purposes = {item["path"]: item["purpose"] for item in result["docs"]}
        self.assertEqual(purposes["docs/ops/deploy.md"], "runbook")
        self.assertEqual(purposes["runbooks/restore.md"], "runbook")
        self.assertEqual(purposes["docs/backup.md"], "runbook")
        self.assertEqual(purposes["docs/adr/0001-one.md"], "decision")
        self.assertEqual(purposes["docs/decisions/0002-two.md"], "decision")
        self.assertEqual(purposes["adr/0003-three.md"], "decision")
        self.assertEqual(purposes["docs/plans/next.md"], "plan")
        self.assertEqual(purposes["docs/specs/api.md"], "plan")
        self.assertEqual(purposes["ROADMAP.md"], "plan")
        self.assertEqual(purposes["docs/design/modules/core.md"], "plan")
        self.assertEqual(purposes["docs/design/page.md"], "architecture")
        self.assertEqual(purposes["docs/architecture/store.md"], "architecture")
        self.assertEqual(purposes["docs/research/cache.md"], "research")
        self.assertEqual(purposes["docs/prior-art/p.md"], "research")
        self.assertEqual(purposes["reports/r.md"], "research")
        self.assertEqual(purposes["docs/guide.md"], "guide")
        self.assertEqual(purposes["docs/custom.md"], "gallery")

    def test_line_and_risky_commands(self):
        fence = "\x60\x60\x60"
        repo = self.repo()
        self.add(repo, {
            "docs/line.md": "---\ntitle: Line doc\n---\n# Ignored heading\n\n> Draft for the owner.\n\n[Docs](/d) / [Guide](/g)\n\nNot approved. This sentence is useful and long enough to show as the line.\n",
            "docs/noline.md": "# Only title\n\nDraft for the owner.\n\nToo short.\n",
            "docs/risky-rm.md": "# T\n\nRun it.\n\n" + fence + "sh\nrm -rf build\n" + fence + "\n",
            "docs/risky-drop.md": "# T\n\nRun it.\n\n" + fence + "\nDROP TABLE users;\n" + fence + "\n",
            "docs/risky-docker.md": "# T\n\nRun it.\n\n" + fence + "sh\ndocker compose down -v\n" + fence + "\n",
            "docs/risky-git.md": "# T\n\nRun it.\n\n" + fence + "sh\ngit push --force origin main\n" + fence + "\n",
            "docs/risky-reset.md": "# T\n\nRun it.\n\n" + fence + "sh\ngit reset --hard HEAD~1\n" + fence + "\n",
            "docs/risky-kubectl.md": "# T\n\nRun it.\n\n" + fence + "sh\nkubectl delete pod x\n" + fence + "\n",
            "docs/risky-script.md": "# T\n\nRun it.\n\n" + fence + "sh\n./scripts/deploy.sh\n" + fence + "\n",
            "docs/risky-placeholder.md": "# T\n\nRun it.\n\n" + fence + "sh\nssh user@<host>\n" + fence + "\n",
            "docs/safe-restore.md": "# T\n\nExample answer: restore the file when needed.\n\n" + fence + "text\nrestore\n" + fence + "\n",
            "docs/safe-docker.md": "# T\n\nRun it.\n\n" + fence + "sh\ndocker run --rm image\n" + fence + "\n",
            "docs/safe-git.md": "# T\n\nRun it.\n\n" + fence + "sh\ngit push origin main\n" + fence + "\n",
            "docs/safe-json.md": "# T\n\nExample.\n\n" + fence + "json\n{\"cmd\": \"rm -rf /\"}\n" + fence + "\n",
            "docs/arabic.md": "# دليل التشغيل\n\nهذه جملة عربية واضحة تشرح كيفية تشغيل المشروع للجميع.\n",
        })
        result = self.run_docs(repo)
        items = self.by_path(result)
        self.assertEqual(items["docs/line.md"]["line"], "This sentence is useful and long enough to show as the line.")
        self.assertIsNone(items["docs/noline.md"]["line"])
        self.assertEqual(items["docs/arabic.md"]["title"], "دليل التشغيل")
        self.assertTrue(items["docs/arabic.md"]["line"].startswith("هذه جملة عربية"))
        for name in ("risky-rm", "risky-drop", "risky-docker", "risky-git", "risky-reset", "risky-kubectl", "risky-script", "risky-placeholder"):
            self.assertTrue(items["docs/%s.md" % name]["risky"], name)
        for name in ("safe-restore", "safe-docker", "safe-git", "safe-json"):
            self.assertFalse(items["docs/%s.md" % name]["risky"], name)

    def test_updated_is_last_commit_time_per_path(self):
        repo = self.repo()
        self.add(repo, {"docs/change.md": "# Change\n\nThe first version has a long enough sentence here.\n"})
        first = self._git(repo, "log", "-1", "--format=%cI", "--", "docs/change.md").strip()
        time.sleep(1.05)
        self.add(repo, {"docs/other.md": "# Other\n\nAnother file changed in a later commit for testing.\n"})
        result = self.run_docs(repo)
        self.assertEqual(self.by_path(result)["docs/change.md"]["updated"], first)
        time.sleep(1.05)
        self.add(repo, {"docs/change.md": "# Change\n\nThe second version has a long enough sentence here.\n"})
        second = self._git(repo, "log", "-1", "--format=%cI", "--", "docs/change.md").strip()
        result = self.run_docs(repo)
        self.assertEqual(self.by_path(result)["docs/change.md"]["updated"], second)
        self.assertNotEqual(first, second)
