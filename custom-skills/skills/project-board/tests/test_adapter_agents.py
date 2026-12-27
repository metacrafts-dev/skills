"""Tests for engine.adapters.agents."""
import datetime
import json
import os
import sqlite3
import time
from unittest import mock

from tests.base import BoardTest

from engine import project
from engine.adapters import agents as ag


def _iso(seconds):
    return datetime.datetime.fromtimestamp(seconds).astimezone().replace(microsecond=0).isoformat()


def _write(path, text, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode) as handle:
        handle.write(text)


class AgentsAdapterTest(BoardTest):
    def setUp(self):
        super().setUp()
        self.proc = os.path.join(self.root, "proc")
        os.makedirs(self.proc, exist_ok=True)
        self.boot = 1700000000
        _write(os.path.join(self.proc, "stat"), "btime %d\n" % self.boot)

    def _repo_and_tree(self, branch="feat"):
        repo = self.repo()
        tree = self.worktree(repo, branch)
        return repo, project.find(repo), tree

    def _fake_proc(self, pid, comm, args, cwd, state="S", ticks=0):
        folder = os.path.join(self.proc, str(pid))
        os.makedirs(folder, exist_ok=True)
        _write(os.path.join(folder, "comm"), comm + "\n")
        _write(os.path.join(folder, "cmdline"), b"\0".join(arg.encode() for arg in args) + b"\0", "wb")
        os.symlink(cwd, os.path.join(folder, "cwd"))
        rest = " ".join(["0"] * 18 + [str(ticks)])
        _write(os.path.join(folder, "stat"), "%d (%s) %s %s\n" % (pid, comm, state, rest))

    def _db(self, rel, statements):
        path = os.path.join(self.user_home, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        conn = sqlite3.connect(path)
        try:
            for sql, params in statements:
                conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()
        return path

    def _collect(self, found):
        with mock.patch.object(ag, "PROC", self.proc):
            return ag.collect(found, {}, None)

    def test_processes_relay_suspended_and_filter(self):
        repo, found, tree = self._repo_and_tree("feat")
        outside = os.path.join(self.root, "outside")
        os.makedirs(outside)
        self._fake_proc(100, "claude", ["claude"], tree)
        self._fake_proc(101, "node", ["node", "/opt/app/relay.mjs", "--cd", tree], outside)
        self._fake_proc(102, "codex", ["codex"], tree, state="T")
        self._fake_proc(103, "bash", ["/usr/local/bin/opencode"], tree)
        self._fake_proc(104, "claude", ["claude"], outside)
        self._fake_proc(105, "python3", ["python3", "script.py"], tree)
        self._fake_proc(106, "agy", ["agy"], tree, state="Z")
        self.assertTrue(ag.detect(found, {}))
        facts = self._collect(found)
        rows = facts["agents"]
        self.assertEqual({row["tool"] for row in rows}, {"claude", "relay", "codex", "opencode"})
        by_tool = {row["tool"]: row for row in rows}
        for tool in ("claude", "relay", "codex", "opencode"):
            self.assertEqual(by_tool[tool]["branch"], "feat")
            self.assertEqual(by_tool[tool]["movedAt"], _iso(self.boot))
        self.assertEqual(by_tool["claude"]["status"], "working")
        self.assertEqual(by_tool["relay"]["cwd"], tree)
        self.assertEqual(by_tool["codex"]["status"], "suspended")
        self.assertEqual(by_tool["opencode"]["status"], "working")
        self.assertEqual(by_tool["opencode"]["cwd"], tree)

    def test_sessions_all_tools_newest_wins(self):
        repo = self.repo()
        wt1 = self.worktree(repo, "one")
        wt2 = self.worktree(repo, "two")
        found = project.find(repo)
        now = time.time()
        ms = int(now * 1000)
        claude_dir = os.path.join(self.user_home, ".claude", "sessions")
        _write(os.path.join(claude_dir, "busy.json"), json.dumps(
            {"pid": os.getpid(), "cwd": wt1, "status": "busy", "updatedAt": ms - 10000}))
        _write(os.path.join(claude_dir, "idle.json"), json.dumps(
            {"pid": os.getpid(), "cwd": wt1, "status": "idle", "updatedAt": ms}))
        _write(os.path.join(claude_dir, "dead.json"), json.dumps(
            {"pid": 99999999, "cwd": wt1, "status": "busy", "updatedAt": ms + 1000}))
        old_codex = os.path.join(self.user_home, ".codex", "state_1.sqlite")
        _write(old_codex, b"not a database", "wb")
        os.utime(old_codex, (now - 100, now - 100))
        codex = self._db(".codex/state_2.sqlite", [
            ("CREATE TABLE threads (cwd TEXT, updated_at)", ()),
            ("INSERT INTO threads VALUES (?, ?)", (wt1, ms)),
            ("INSERT INTO threads VALUES (?, ?)", (wt2, int((now - 90000) * 1000))),
        ])
        os.utime(codex, (now, now))
        self._db(".local/share/opencode/opencode.db", [
            ("CREATE TABLE session_v2 (directory TEXT, time_updated, time_busy, time_idle)", ()),
            ("INSERT INTO session_v2 VALUES (?, ?, ?, ?)", (wt1, ms, ms, ms - 5000)),
            ("INSERT INTO session_v2 VALUES (?, ?, ?, ?)", (wt1, ms - 1000, ms, ms - 1000)),
            ("INSERT INTO session_v2 VALUES (?, ?, ?, ?)", (wt2, ms, ms - 5000, ms)),
        ])
        self._db(".gemini/antigravity-cli/conversation_summaries.db", [
            ("CREATE TABLE conversation_summaries (workspace_uris, status, not_fully_idle, has_waiting_steps, last_modified_time)", ()),
            ("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)",
             (json.dumps(["file://" + wt1]), "busy", 1, 0, ms)),
            ("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)",
             (json.dumps([wt2]), "idle", 0, 1, ms)),
        ])
        self._db(".minimax/v2/sqlite/runtime-state.sqlite", [
            ("CREATE TABLE local_runtime_sessions (workspace_dir, status, updated_at_ms)", ()),
            ("INSERT INTO local_runtime_sessions VALUES (?, ?, ?)", (wt1, "waiting", ms)),
            ("INSERT INTO local_runtime_sessions VALUES (?, ?, ?)", (wt2, "busy", ms)),
            ("INSERT INTO local_runtime_sessions VALUES (?, ?, ?)", (wt1, "idle", ms - 90000 * 1000)),
        ])
        self._fake_proc(200, "claude", ["claude"], wt1)
        facts = self._collect(found)
        self.assertNotIn("note", facts)
        def row(tool, branch):
            hits = [item for item in facts["agents"] if item["tool"] == tool and item["branch"] == branch]
            self.assertEqual(len(hits), 1, (tool, branch, facts["agents"]))
            return hits[0]
        self.assertEqual(row("claude", "one")["status"], "idle")
        self.assertEqual(row("claude", "one")["movedAt"], _iso(ms / 1000))
        self.assertEqual(row("codex", "one")["status"], "working")
        self.assertEqual(row("codex", "one")["movedAt"], _iso(ms / 1000))
        self.assertEqual(row("opencode", "one")["status"], "working")
        self.assertEqual(row("opencode", "two")["status"], "idle")
        self.assertEqual(row("agy", "one")["status"], "working")
        self.assertEqual(row("agy", "one")["cwd"], wt1)
        self.assertEqual(row("agy", "two")["status"], "waiting")
        self.assertEqual(row("minimax-code", "one")["status"], "waiting")
        self.assertEqual(row("minimax-code", "two")["status"], "working")

    def test_missing_file_table_column_notes_and_no_proc(self):
        repo, found, tree = self._repo_and_tree("feat")
        self._db(".codex/state_1.sqlite", [("CREATE TABLE other (x)", ())])
        self._db(".local/share/opencode/opencode.db", [
            ("CREATE TABLE session_v2 (directory TEXT, time_updated)", ())])
        self._db(".minimax/v2/sqlite/runtime-state.sqlite", [
            ("CREATE TABLE local_runtime_sessions (id INTEGER)", ())])
        with mock.patch.object(ag, "PROC", os.path.join(self.root, "no-proc")):
            facts = ag.collect(found, {}, None)
        self.assertEqual(facts["agents"], [])
        note = facts.get("note", "")
        for name in ("claude", "codex", "opencode", "agy", "minimax-code"):
            self.assertIn(name, note)
        claude_dir = os.path.join(self.user_home, ".claude", "sessions")
        _write(os.path.join(claude_dir, "one.json"), json.dumps(
            {"pid": os.getpid(), "cwd": tree, "status": "idle", "updatedAt": time.time() * 1000}))
        os.unlink(os.path.join(self.user_home, ".minimax/v2/sqlite/runtime-state.sqlite"))
        self._db(".minimax/v2/sqlite/runtime-state.sqlite", [
            ("CREATE TABLE local_runtime_sessions (workspace_dir, status, updated_at_ms)", ()),
            ("INSERT INTO local_runtime_sessions VALUES (?, ?, ?)", (tree, "busy", time.time() * 1000)),
        ])
        with mock.patch.object(ag, "PROC", os.path.join(self.root, "no-proc")):
            facts = ag.collect(found, {}, None)
        tools = {row["tool"] for row in facts["agents"]}
        self.assertEqual(tools, {"claude", "minimax-code"})

    def test_credential_table_never_read_with_authorizer(self):
        repo, found, tree = self._repo_and_tree("feat")
        secret = self.fake("cred", "ential-value-", "12345")
        self._db(".codex/state_1.sqlite", [
            ("CREATE TABLE threads (cwd TEXT, updated_at)", ()),
            ("INSERT INTO threads VALUES (?, ?)", (tree, time.time() * 1000)),
            ("CREATE TABLE credential (value TEXT)", ()),
            ("INSERT INTO credential VALUES (?)", (secret,)),
        ])
        real_connect, seen = sqlite3.connect, []
        def guarded(*args, **kwargs):
            conn = real_connect(*args, **kwargs)
            def authorizer(action, arg1, arg2, dbname, source):
                if action == sqlite3.SQLITE_READ:
                    seen.append((arg1, arg2))
                    if arg1 == "credential":
                        return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK
            conn.set_authorizer(authorizer)
            return conn
        with mock.patch.object(ag, "PROC", self.proc):
            with mock.patch.object(ag.sqlite3, "connect", side_effect=guarded):
                facts = ag.collect(found, {}, None)
        tables = {table for table, _ in seen}
        self.assertIn("threads", tables)
        self.assertNotIn("credential", tables)
        self.assertNotIn(secret, json.dumps(facts))
        codex = [row for row in facts["agents"] if row["tool"] == "codex"]
        self.assertEqual(len(codex), 1)
        self.assertEqual(codex[0]["branch"], "feat")
        self.assertRegex(codex[0]["movedAt"], r"^\d{4}-\d\d-\d\dT")
