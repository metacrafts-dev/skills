"""The joined fixture: a repository with a remote, two worktrees, documents, an ADR, package.json and a gh stub.

Every joined test builds the same project and then drives the real commands, so the modules meet the way
they do for a user. The invariants that must hold whatever happens are checked here too.
"""
import hashlib, io, json, os, shutil, subprocess, sys, time
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests.base import BOARD, BoardTest
from engine import cli, project as P, setup, sync

RAW = "git@github.com:owner/harbor.git"
REPO_URL = "https://github.com/owner/harbor"
FILES = {
    "README.md": "# Harbor\n\nThe harbor app takes orders and payments.\n",
    "docs/guide.md": "# Guide\n\nThis guide explains how to run the harbor app on a laptop.\n",
    "docs/adr/0001-postgres.md": "# Use Postgres\n\nStatus: accepted\n\nDate: 2026-01-02\n\nWe keep the orders in Postgres.\n",
    "docs/decisions.md": "| ID | Decision | Status | Date |\n|---|---|---|---|\n| D1 | Use Postgres | decided | 2026-01-02 |\n| D2 | Use Redis for the cart | decided | 2026-01-03 |\n",
    "plans/checkout.md": "# Checkout plan\n\nThe checkout plan lists the steps of the checkout part.\n",
    "package.json": json.dumps({"name": "harbor", "scripts": {"build": "node build.js", "start": "node server.js", "test": "node test.js"}}, indent=2) + "\n",
    ".trail/learnings/2026-01-05-cache.md": "---\ntitle: Cache invalidation\ndate: 2026-01-05\n---\n# Cache invalidation\n\nAlways invalidate the cache after a deploy.\n",
    "reports/nightly_report.md": "# Nightly report\n\nStatus: needs review\n\n- Severity: high - the cart is lost\n- Severity: low - resolved\n",
    "reports/audit.txt": "Audit of the harbor app\n\nStatus: needs review\n\nSeverity: high - the checkout form loses the cart\nSeverity: low - resolved\n",
}
KEYS = {
    "waiting": ("id", "kind", "ask", "explain", "terms", "options", "steps", "pick", "because", "adviceFrom", "undo",
                "blocks", "about", "asked", "source", "full", "missing", "old", "maybeAnswered"),
    "guesses": ("title", "why", "label", "url"), "carrying": ("ask", "words", "at", "state"),
    "decided": ("id", "ask", "words", "at", "home"), "lanes": ("id", "name", "serial"),
    "parts": ("id", "name", "lane", "after", "goal", "state", "stateNote", "steps", "bug", "conflict", "evidence",
              "tests", "moved", "links"),
    "architecture": ("id", "name", "components"),
    "now": ("part", "what", "who", "branch", "moved", "state"), "risks": ("what", "why", "label", "url"),
    "lists": ("name", "total", "done", "next", "url"), "tests": ("name", "at", "ok", "commit", "part"),
    "notes": ("kind", "text", "at", "done"),
    "docs": ("id", "title", "purpose", "line", "path", "ref", "updated", "risky", "url"),
    "changes": ("at", "kind", "part", "text", "label", "url"),
}
PAGES = ("index.html", "decisions.html", "documents.html", "roadmap.html", "architecture.html")


def stamp(days=0, hours=0):
    """An ISO time in UTC, as GitHub writes it."""
    moment = datetime.now(timezone.utc) - timedelta(days=days, hours=hours)
    return moment.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def read_assign(path, key):
    """The value one data file assigns to window.BOARD.<key>; a file that does not parse is a failure."""
    prefix = "window.BOARD.%s = " % key
    with open(path, "r", encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    if not lines or lines[0] != "window.BOARD = window.BOARD || {};":
        raise AssertionError("%s does not start like a data file" % path)
    for line in lines:
        if line.startswith(prefix):
            return json.loads(line[len(prefix):].rstrip(";"))
    raise AssertionError("%s not found in %s" % (key, path))


class JoinedTest(BoardTest):
    def joined(self, name="harbor"):
        """The project: main with documents, an ADR, a decision table, a plan, package.json, a lesson and two reports;
        a remote that answers to a GitHub address; two worktrees; a gh stub with issues and pull requests."""
        repo = self.repo(name)
        self.repo_path = repo
        self.bare = os.path.join(self.root, "remotes", "%d-%s.git" % (self._repos, name))
        self.to_github(repo)
        for path, text in FILES.items():
            full = os.path.join(repo, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as handle:
                handle.write(text)
        self._git(repo, "add", "-A")
        self._git(repo, "commit", "-q", "-m", "harbor")
        self._git(repo, "push", "-q", "origin", "main")
        self.trees = [repo, self.worktree(repo, "feat/checkout"), self.worktree(repo, "feat/payments")]
        self.gh_stub()
        return repo

    def to_github(self, repo):
        """The push address really is a GitHub one; a stand-in for ssh takes git to the bare repository.
        (url.insteadOf would not do: `git remote get-url --push` answers with the rewritten address.)"""
        ssh = os.path.join(self.root, "ssh-stand-in")
        with open(ssh, "w", encoding="utf-8") as handle:
            handle.write('#!/bin/sh\nfor last; do :; done\ncommand=${last%%%% *}\nexec git "${command#git-}" "%s"\n' % self.bare)
        os.chmod(ssh, 0o700)
        self._git(repo, "config", "core.sshCommand", ssh)
        self._git(repo, "config", "ssh.variant", "simple")
        self._git(repo, "remote", "set-url", "origin", RAW)

    def gh_stub(self, visibility="PRIVATE"):
        def issue(number, title, state="OPEN", reason=None, closed=None):
            return {"number": number, "title": title, "state": state, "stateReason": reason,
                    "labels": {"nodes": [{"name": "ready-for-human"}] if number == 7 else []},
                    "createdAt": stamp(days=9), "updatedAt": stamp(days=1), "closedAt": closed,
                    "url": "%s/issues/%d" % (REPO_URL, number), "body": "", "parent": None, "blockedBy": {"nodes": []}}

        def pull(number, title, state, branch, closes, merged=None):
            return {"number": number, "title": title, "state": state, "isDraft": False, "headRefName": branch,
                    "createdAt": stamp(days=5), "updatedAt": stamp(days=1), "mergedAt": merged,
                    "mergeCommit": {"oid": "a" * 40} if merged else None, "url": "%s/pull/%d" % (REPO_URL, number),
                    "body": "", "closingIssuesReferences": {"nodes": [{"number": n} for n in closes]}}

        repository = {
            "visibility": visibility, "url": REPO_URL, "nameWithOwner": "owner/harbor",
            "issues": {"pageInfo": {"hasNextPage": False, "endCursor": None},
                       "nodes": [issue(1, "Checkout form"), issue(4, "Search index"), issue(7, "Which currency does the owner want?")]},
            "openPrs": {"nodes": [pull(6, "Checkout form", "OPEN", "feat/checkout", [1])]},
            "mergedPrs": {"nodes": [pull(3, "Payments", "MERGED", "feat/payments", [2], stamp(days=2)),
                                    pull(5, "Search index", "MERGED", "feat/search", [4], stamp(days=1))]},
            "closedIssues": {"nodes": [issue(2, "Payments", "CLOSED", "COMPLETED", stamp(days=2))]},
        }
        os.makedirs(os.path.join(self.home, "dry"), exist_ok=True)
        P.write_json(os.path.join(self.home, "dry", "gh.json"), {"stdout": json.dumps({"data": {"repository": repository}})})
        P.write_json(os.path.join(self.home, "dry", "systemctl.json"), {"stdout": "active"})

    def save(self, args, cwd=None, stdin=None):
        """One board command in this process, without the refresh a save would start in the background."""
        old_cwd, old_in, old_out = os.getcwd(), sys.stdin, sys.stdout
        os.chdir(cwd or self.repo_path)
        sys.stdin, sys.stdout = io.StringIO(stdin or ""), io.StringIO()
        try:
            with mock.patch.object(sync, "wake", lambda found: None):
                code = cli.main([str(arg) for arg in args])
            return code, sys.stdout.getvalue().strip()
        finally:
            os.chdir(old_cwd)
            sys.stdin, sys.stdout = old_in, old_out

    def shell(self, args, cwd=None, stdin=None):
        """One board command as its own process, the way a tool starts it."""
        kwargs = {"cwd": cwd or self.repo_path, "capture_output": True, "text": True, "timeout": 60,
                  "env": os.environ.copy(), "input": stdin or ""}
        result = subprocess.run([BOARD] + [str(arg) for arg in args], **kwargs)
        return result.returncode, ((result.stdout or "") + (result.stderr or "")).strip()

    def strays(self):
        """Other processes that live in this test's folder: the refreshes that saves started in the background."""
        root = os.path.realpath(self.root)
        found = []
        for name in os.listdir("/proc"):
            if not name.isdigit() or int(name) == os.getpid():
                continue
            try:
                cwd = os.readlink("/proc/%s/cwd" % name)
            except OSError:
                continue
            cwd = os.path.realpath(cwd[:-10] if cwd.endswith(" (deleted)") else cwd)
            if cwd == root or cwd.startswith(root + os.sep):
                found.append(int(name))
        return found

    def settle(self, found, tries=60):
        """Refresh until this process held the lock and nobody else is writing: a save may have started a refresh."""
        result = {}
        for _ in range(tries):
            result = sync.sync(found, "tester")
            if not result.get("skipped") and not self.strays():
                return result
            time.sleep(0.05)
        return result

    def complete(self, site=None):
        """Every data file of the page is there, parses, and has the keys of guides/page-data.md."""
        site = site or P.find(self.repo_path).site_dir
        data = os.path.join(site, "data")
        out = {}
        for name, keys in KEYS.items():
            rows = read_assign(os.path.join(data, name + ".js"), name)
            self.assertIsInstance(rows, list, name)
            for row in rows:
                for key in keys:
                    self.assertIn(key, row, (name, row.get("id") or row.get("title") or row.get("text")))
            out[name] = rows
        meta = read_assign(os.path.join(data, "meta.js"), "meta")
        for key in ("project", "slug", "snapshot", "generated", "recordAt", "recordBehind", "sources", "days"):
            self.assertIn(key, meta)
        out["meta"], out["smaller"] = meta, read_assign(os.path.join(data, "changes.js"), "smaller")
        for page in PAGES:
            self.assertTrue(os.path.isfile(os.path.join(site, page)), page)
        for row in out["docs"]:
            if row.get("path") or row.get("purpose") == "runbook":
                self.assertTrue(os.path.isfile(os.path.join(data, "docs", row["id"] + ".js")), row["id"])
        for root, _folders, names in os.walk(site):
            self.assertFalse([name for name in names if name.startswith(".tmp-")], root)
        return out

    def keep(self, site=None):
        """With PROJECT_BOARD_KEEP=<folder>, leave a copy of the data this test produced, for tests/page_check.mjs."""
        target = os.environ.get("PROJECT_BOARD_KEEP")
        if not target:
            return
        site = site or P.find(self.repo_path).site_dir
        shutil.copytree(os.path.join(site, "data"), target, dirs_exist_ok=True)

    def worktree_state(self, paths=None):
        """HEAD, the index, refs/remotes/* and every working file of each worktree, as they are right now."""
        out = {}
        for path in paths or self.trees:
            digest = hashlib.sha256()
            for root, folders, names in os.walk(path):
                folders[:] = sorted(name for name in folders if name != ".git")
                for name in sorted(names):
                    if name == ".git":
                        continue
                    full = os.path.join(root, name)
                    digest.update(os.path.relpath(full, path).encode("utf-8"))
                    with open(full, "rb") as handle:
                        digest.update(handle.read())
            out[path] = {
                "head": self._git(path, "rev-parse", "HEAD").strip(),
                "symbolic": self._git(path, "symbolic-ref", "HEAD").strip(),
                "index": self._git(path, "ls-files", "--stage"),
                "remotes": self._git(path, "for-each-ref", "--format=%(refname) %(objectname)", "refs/remotes"),
                "files": digest.hexdigest(),
            }
        return out

    def assert_untouched(self, before, paths=None):
        """No worktree lost anything: not refs/remotes/*, not the index, not HEAD, not a working file."""
        after = self.worktree_state(paths)
        for path in before:
            for key in ("head", "symbolic", "index", "remotes", "files"):
                self.assertEqual(before[path][key], after[path][key], "%s of %s" % (key, path))
