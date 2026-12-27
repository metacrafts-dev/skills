"""Tests for engine.adapters.runbook."""
import json, os
from tests.base import BoardTest
from engine import project
from engine.adapters import runbook

FENCE = "\x60\x60\x60"

class _Base(BoardTest):
    def put(self, repo, path, content):
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as handle: handle.write(content)

    def commit(self, repo, message="add"):
        self._git(repo, "add", "-A")
        self._git(repo, "commit", "-q", "-m", message)

    def add(self, repo, files, message="add"):
        for path, content in files.items(): self.put(repo, path, content)
        self.commit(repo, message)

    def collect(self, repo, settings=None):
        return runbook.collect(project.find(repo), settings or {"readRefs": ["main"]}, None)

class RunbookTest(_Base):
    def test_package_scripts_depth_and_managers(self):
        repo = self.repo()
        self.add(repo, {
            "package.json": json.dumps({"scripts": {
                "dev": "vite", "build": "vite build", "test": "vitest", "lint": "eslint .", "seed": "node seed.js",
            }}),
            "package-lock.json": "{}",
            "packages/web/package.json": json.dumps({"scripts": {"start": "next start", "build": "next build"}}),
            "packages/web/yarn.lock": "# yarn lockfile v1\n",
            "packages/web/deep/nested/package.json": json.dumps({"scripts": {"deepscript": "echo deep"}}),
            ".env": "SECRET_VALUE_SHOULD_NEVER_APPEAR=1\n",
        })
        result = self.collect(repo)
        markdown = result["markdown"]
        self.assertIn("## Run it", markdown)
        self.assertIn("## Build", markdown)
        self.assertIn("## Test", markdown)
        self.assertIn("## Other scripts", markdown)
        self.assertNotIn("## Check before a change is done", markdown)
        self.assertIn("Run the dev script.", markdown)
        self.assertIn(FENCE + "sh\nnpm run dev\n" + FENCE, markdown)
        self.assertIn("From \x60package.json\x60.", markdown)
        self.assertIn(FENCE + "sh\nyarn start\n" + FENCE, markdown)
        self.assertIn("From \x60packages/web/package.json\x60.", markdown)
        self.assertIn("npm run build", markdown)
        self.assertIn("npm run test", markdown)
        self.assertIn("npm run seed", markdown)
        self.assertNotIn("deepscript", markdown)
        self.assertNotIn("SECRET_VALUE_SHOULD_NEVER_APPEAR", markdown)
        self.assertEqual(result["from"], ["package.json", "packages/web/package.json"])
        self.assertTrue(runbook.detect(project.find(repo), {"readRefs": ["main"]}))

    def test_makefile_justfile_scripts_and_bin(self):
        repo = self.repo()
        self.add(repo, {
            "Makefile": "# Build the site\nbuild:\n\techo build\n\n.PHONY: build test\n# Run the test suite\ntest:\n\techo test\n\n# Package the release\nrelease:\n\techo release\n",
            "justfile": "# Start the server\nserve:\n    echo serve\n\n# Clean outputs\nclean:\n    echo clean\n",
            "scripts/test.sh": "#!/bin/sh\n# Run the compatibility check\necho ok\n",
            "scripts/deploy.sh": "#!/bin/sh\n# Deploy to staging\necho deploy\n",
            "bin/start": "#!/usr/bin/env bash\n# Start the application\necho start\n",
        })
        result = self.collect(repo)
        markdown = result["markdown"]
        self.assertIn("Build the site.", markdown)
        self.assertIn(FENCE + "sh\nmake build\n" + FENCE, markdown)
        self.assertIn("From \x60Makefile\x60.", markdown)
        self.assertIn("Run the test suite.", markdown)
        self.assertIn(FENCE + "sh\nmake test\n" + FENCE, markdown)
        self.assertIn("Package the release.", markdown)
        self.assertIn("make release", markdown)
        self.assertIn("Start the server.", markdown)
        self.assertIn(FENCE + "sh\njust serve\n" + FENCE, markdown)
        self.assertIn("From \x60justfile\x60.", markdown)
        self.assertIn("Clean outputs.", markdown)
        self.assertIn("just clean", markdown)
        self.assertIn("Run the compatibility check.", markdown)
        self.assertIn("./scripts/test.sh", markdown)
        self.assertIn("Deploy to staging.", markdown)
        self.assertIn("./scripts/deploy.sh", markdown)
        self.assertIn("Start the application.", markdown)
        self.assertIn("./bin/start", markdown)
        self.assertEqual(result["from"], ["Makefile", "bin/start", "justfile", "scripts/deploy.sh", "scripts/test.sh"])

    def test_gates_compose_pyproject_and_toolchains(self):
        repo = self.repo()
        self.add(repo, {
            "AGENTS.md": "# Agent notes\n\n## Before you commit\n\n" + FENCE + "sh\nnpm test\nnpm run lint\n" + FENCE + "\n\n" + FENCE + "sh\necho second gate\n" + FENCE + "\n",
            "CLAUDE.md": "# Claude\n\n## Gates\n\n" + FENCE + "sh\necho claude gate\n" + FENCE + "\n",
            "docker-compose.yml": "services:\n  web:\n    image: nginx\n  db:\n    image: postgres\n",
            "pyproject.toml": "[project.scripts]\nhello = \"pkg.cli:main\"\n\n[tool.poetry.scripts]\npoetrycmd = \"pkg:run\"\n",
            "app.sln": "Microsoft Visual Studio Solution File\n",
            "Cargo.toml": "[package]\nname = \"demo\"\n",
            "go.mod": "module example.com/demo\n",
        })
        result = self.collect(repo)
        markdown = result["markdown"]
        self.assertIn("## Check before a change is done", markdown)
        self.assertIn(FENCE + "sh\nnpm test\n" + FENCE, markdown)
        self.assertIn(FENCE + "sh\nnpm run lint\n" + FENCE, markdown)
        self.assertIn("From \x60AGENTS.md\x60.", markdown)
        self.assertNotIn("second gate", markdown)
        self.assertNotIn("claude gate", markdown)
        self.assertIn("docker compose up", markdown)
        self.assertIn("From \x60docker-compose.yml\x60.", markdown)
        self.assertIn(FENCE + "sh\nhello\n" + FENCE, markdown)
        self.assertIn("poetry run poetrycmd", markdown)
        self.assertIn("From \x60pyproject.toml\x60.", markdown)
        self.assertIn("dotnet build app.sln", markdown)
        self.assertIn("dotnet test app.sln", markdown)
        self.assertIn("cargo build", markdown)
        self.assertIn("cargo run", markdown)
        self.assertIn("cargo test", markdown)
        self.assertIn("go build ./...", markdown)
        self.assertIn("go run .", markdown)
        self.assertIn("go test ./...", markdown)
        self.assertEqual(result["from"], ["AGENTS.md", "Cargo.toml", "app.sln", "docker-compose.yml", "go.mod", "pyproject.toml"])

    def test_empty_headings_left_out_and_git_only_detect(self):
        repo = self.repo()
        self.assertFalse(runbook.detect(project.find(repo), {"readRefs": ["main"]}))
        result = self.collect(repo)
        self.assertEqual(result["from"], [])
        self.assertNotIn("## ", result["markdown"])
        self.add(repo, {"Makefile": "# Build it\nbuild:\n\techo hi\n"})
        self.put(repo, "Makefile", "# Working only\nwork:\n\techo work\n")
        result = self.collect(repo)
        self.assertIn("## Build", result["markdown"])
        self.assertIn("make build", result["markdown"])
        self.assertNotIn("## Run it", result["markdown"])
        self.assertNotIn("## Test", result["markdown"])
        self.assertNotIn("make work", result["markdown"])
        self.assertTrue(runbook.detect(project.find(repo), {"readRefs": ["main"]}))
        self.assertFalse(runbook.detect(project.find(repo), {"readRefs": ["missing"]}))
