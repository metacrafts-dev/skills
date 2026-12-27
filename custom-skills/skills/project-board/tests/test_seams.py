"""One test for each seam of the parcel: the small contract every module owes its neighbours."""
import contextlib, io, json, os, types
from unittest import mock
from tests.base import BoardTest, fake
from engine import VERSION, cli, cli_check, combine, ghapi, inbox, project, render, setup, share, store as store_mod, sync, sync_sources, timer
from engine.adapters import github

NOW = "2026-02-01T00:00:00+00:00"


def settings(**over):
    data = {"projectBoard": 1, "name": "demo", "mainRef": "main", "readRefs": [], "denyPaths": [],
            "adapters": {}, "lanes": [{"id": "core", "name": "Core", "serial": True}],
            "limits": {"recordBehindMinutes": 60, "questionHours": 24, "silentMinutes": 20}, "push": False}
    data.update(over); return data


def read_text(path):
    with open(path, "r", encoding="utf-8") as handle: return handle.read()


def read_assign(path, key):
    prefix = "window.BOARD.%s = " % key
    for line in read_text(path).splitlines():
        if line.startswith(prefix):
            return json.loads(line[len(prefix):].rstrip(";"))
    raise AssertionError(key)


class SeamTest(BoardTest):
    def board_for(self, repo, **over):
        found = project.find(repo)
        project.register(found, "tester")
        store_mod.Store(found).create(settings(**over))
        return found

    def test_seam1_every_adapter_gets_the_board_fields_and_github_the_parts(self):
        board = settings(adapters={"docs": {"on": True, "purposes": {"a": "plan"}}})
        parts = [{"id": "p", "tickets": ["#1"]}]
        docs = sync_sources.settings(board, board["adapters"]["docs"], "docs", parts)
        self.assertEqual(docs, {"mainRef": "main", "readRefs": [], "denyPaths": [], "limits": board["limits"],
                                "on": True, "purposes": {"a": "plan"}})
        self.assertNotIn("parts", docs)
        self.assertEqual(sync_sources.settings(board, {}, "github", parts)["parts"], parts)
        seen = {}

        def detect(found, given):
            return True

        def collect(found, given, before):
            seen.update(given)
            return {"issues": [], "prs": []}

        capture = types.SimpleNamespace(NAME="github", EVERY=1, detect=detect, collect=collect)
        found = self.board_for(self.repo(), adapters={"github": {"on": True, "token": "x"}}, denyPaths=["d"])
        with mock.patch.object(sync_sources, "adapters", return_value=[capture]):
            result = sync.sync(found, "tester", force=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual((seen["mainRef"], seen["readRefs"], seen["denyPaths"], seen["token"], seen["parts"]),
                         ("main", [], ["d"], "x", []))
        self.assertEqual(seen["limits"], board["limits"])

    def test_seam2_setup_stops_only_without_a_local_record(self):
        gone = os.path.join(self.root, "gone.git")
        repo = self.repo()
        self._git(repo, "remote", "set-url", "origin", gone)
        found = project.find(repo)
        self.assertEqual(setup.run(repo), ["needs you: the remote cannot be reached; a second record would appear"])
        self.assertNotIn("board", self._git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").split())
        self.assertFalse(os.path.isfile(os.path.join(self.home, "projects", found.id + ".json")))
        kept = self.repo("kept")
        self.board_for(kept, push=True)
        self._git(kept, "remote", "set-url", "origin", gone)
        os.unlink(os.path.join(self.home, "projects", project.find(kept).id + ".json"))  # only the record is left
        with mock.patch.object(sync, "sync", return_value={"ok": True}):
            lines = setup.run(kept)
        self.assertIn("already there: the board branch", lines)
        self.assertIn("made the project registration", lines)
        self.assertNotIn("needs you: the remote cannot be reached; a second record would appear", lines)
        self.assertTrue(os.path.isfile(os.path.join(self.home, "projects", project.find(kept).id + ".json")))

    def test_seam3_checks_have_one_shape_and_sync_hands_them_to_combine(self):
        found = self.board_for(self.repo())
        cli_check.stamp(found, ["q1"], NOW, "tester")
        cli_check.stamp(found, ["*"], NOW, "owner")
        self.assertEqual(project.read_json(os.path.join(found.state_dir, "checks.json")),
                         {"q1": {"at": NOW, "by": "tester"}, "*": {"at": NOW, "by": "owner"}})
        seen = {}

        def build(record, facts, sources, before, now):
            seen.update(facts)
            return {"meta": {}, "risks": [], "waiting": [], "changes": [], "smaller": {}}, [], None

        with mock.patch.object(sync_sources, "adapters", return_value=[]), mock.patch.object(combine, "build", build):
            sync.sync(found, "tester")
        self.assertEqual(seen["_checks"], {"q1": NOW, "*": NOW})

    def test_seam4_a_failing_program_raises_run_error_and_github_says_it_short(self):
        os.makedirs(os.path.join(self.home, "dry"), exist_ok=True)
        token = fake("ghp_", "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5")
        answer = os.path.join(self.home, "dry", "gh.json")
        project.write_json(answer, {"code": 1, "stderr": "gh: not logged in\nsecond line with token=" + token})
        with self.assertRaises(project.RunError) as caught:
            project.run("gh", ["api", "graphql"])
        self.assertEqual((caught.exception.program, caught.exception.code, caught.exception.line), ("gh", 1, "gh: not logged in"))
        self.assertEqual(project.run("gh", ["api", "graphql"], check=False), "")
        project.write_json(answer, {"code": 1, "stderr": "gh: could not talk to github; token=" + token + "\nsecond line"})
        with self.assertRaises(project.RunError) as caught:
            project.run("gh", ["api", "graphql"])
        self.assertEqual(caught.exception.line, "[hidden: looks like a secret]")
        self.assertEqual((ghapi.short("gh: not logged in"), ghapi.short("API rate limit exceeded"),
                          ghapi.short("Could not resolve to a Repository with the name 'x'.")),
                         ("gh is not logged in", "rate limit reached", "not found"))
        repo = self.repo()
        self._git(repo, "remote", "set-url", "origin", "https://github.com/owner/name.git")
        project.write_json(answer, {"code": 1, "stderr": "gh: You are not logged into any GitHub hosts."})
        with self.assertRaises(RuntimeError) as raised:
            github.collect(project.find(repo), {}, None)
        self.assertEqual(str(raised.exception), "gh is not logged in")

    def test_seam5_a_request_that_cannot_be_filed_goes_to_bad_and_shows_under_risks(self):
        found = self.board_for(self.repo())
        inbox.put(found.id, found.repo, "note", {"text": ""}, "tester")
        result = sync.sync(found, "tester")
        self.assertTrue(result["ok"], result)
        self.assertEqual(inbox.entries(found.id), [])
        bad = os.path.join(self.inbox, found.id, "bad")
        entry = project.read_json(os.path.join(bad, os.listdir(bad)[0]))
        self.assertEqual(entry["why"], "The note is empty.")
        risks = [row for row in read_assign(os.path.join(found.site_dir, "data", "risks.js"), "risks")
                 if "could not be filed" in row["what"]]
        self.assertEqual([(row["what"], row["why"]) for row in risks], [("1 saved item could not be filed", "The note is empty.")])

    def test_seam8_share_json_holds_url_and_port_and_where_prints_both(self):
        repo = self.repo()
        found = self.board_for(repo)
        os.makedirs(os.path.join(self.home, "dry"), exist_ok=True)
        project.write_json(os.path.join(self.home, "dry", "tailscale.json"), {"stdout": "https://box.example/"})
        share.share(port=8123)
        self.assertEqual(project.read_json(os.path.join(self.home, "share.json")), {"url": "https://box.example/", "port": 8123})
        share.share(port=8123)
        self.assertEqual(read_text(os.path.join(self.home, "dry.log")).count("tailscale serve --bg"), 1)
        old_cwd, out = os.getcwd(), io.StringIO()
        os.chdir(repo)
        try:
            with contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(["where"]), 0)
        finally:
            os.chdir(old_cwd)
        self.assertEqual(out.getvalue().splitlines(),
                         ["https://box.example/", "file://" + os.path.join(found.site_dir, "index.html")])

    def test_seam9_find_none_is_none_and_remove_keeps_the_branch(self):
        self.assertIsNone(project.find(None))
        repo = self.repo()
        found = self.board_for(repo)
        with mock.patch.object(sync_sources, "adapters", return_value=[]):
            self.assertTrue(sync.sync(found, "tester")["ok"])
        self.assertTrue(os.path.isdir(found.state_dir))  # there is state to remove
        code, out = self.board("remove", cwd=repo)
        self.assertEqual(code, 0, out)
        self.assertIn("the board branch stays in the repository", out)
        self.assertFalse(os.path.exists(found.state_dir))
        self.assertFalse(os.path.isfile(os.path.join(self.home, "projects", found.id + ".json")))
        self.assertEqual(store_mod.Store(project.find(repo)).branch(), "board")

    def test_seam10_a_document_that_disappears_loses_its_data_file(self):
        repo = self.repo()
        self.put(repo, "docs/a.md", "# A\n\nThe first document says something useful.\n")
        self.put(repo, "docs/b.md", "# B\n\nThe second document says something else.\n")
        self._git(repo, "add", "-A")
        self._git(repo, "commit", "-q", "-m", "docs")
        found = self.board_for(repo)
        rows = [{"id": name, "title": name, "purpose": "guide", "line": None, "path": "docs/%s.md" % name, "ref": "main",
                 "blob": self._git(repo, "rev-parse", "HEAD:docs/%s.md" % name).strip(), "updated": None, "risky": False}
                for name in ("a", "b")]
        facts = {"docs": {"docs": rows, "hidden": []}}
        render.write(found, {"docs": rows}, {}, facts)
        target = os.path.join(found.site_dir, "data", "docs")
        self.assertEqual(sorted(os.listdir(target)), ["a.js", "b.js"])
        with open(os.path.join(target, "stray.js"), "w", encoding="utf-8") as handle:
            handle.write("window.BOARD = {};\n")  # a file of a document nobody lists and no state remembers
        render.write(found, {"docs": rows[:1]}, {}, {"docs": {"docs": rows[:1], "hidden": []}})
        self.assertEqual(sorted(os.listdir(target)), ["a.js"])
        self.assertEqual(sorted(project.read_json(os.path.join(found.state_dir, "docs.json"))), ["a"])

    def put(self, repo, path, text):
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as handle: handle.write(text)

    def test_seam12_open_findings_are_risks_and_every_report_is_a_document(self):
        reports = [{"id": "r%d" % n, "path": "reports/r%d.md" % n, "title": "Report %d" % n, "status": "open", "open": n + 1,
                    "ref": "main", "updated": "2026-01-%02dT00:00:00+00:00" % (n + 1)} for n in range(7)]
        listed = {"id": "listed", "title": "Listed", "purpose": "guide", "path": "reports/r6.md", "ref": "main", "blob": "x"}
        page, _changes, _snapshot = combine.build({"board.json": settings()},
                                                 {"reports": {"reports": reports}, "docs": {"docs": [listed]}}, {}, None, NOW)
        risks = [row["what"] for row in page["risks"] if "open findings" in row["what"]]
        self.assertEqual(risks, ["%d open findings in Report %d" % (n + 1, n) for n in (6, 5, 4, 3, 2)])
        self.assertEqual([row["id"] for row in page["docs"]], ["listed"] + ["r%d" % n for n in range(6)])
        self.assertEqual(page["docs"][1]["purpose"], "research")

    def test_seam13_urls_come_from_github_or_from_the_documents_page(self):
        record = {"board.json": settings(),
                  "decisions/q.json": {"id": "q", "kind": "decision", "ask": "Which store?", "state": "answered",
                                       "answer": {"option": "a", "words": "Postgres", "at": NOW, "by": "owner"}, "home": None}}
        facts = {"decisions": {"decided": [{"id": "d1", "ask": "Use Postgres", "words": None, "at": None, "label": "docs/adr/x.md",
                                            "path": "docs/adr/x.md", "ref": "main"}]},
                 "docs": {"docs": [{"id": "docs-adr-x-md", "title": "X", "purpose": "decision", "path": "docs/adr/x.md", "ref": "main"}]},
                 "lessons": {"lessons": [{"id": "l1", "title": "L", "path": ".trail/learnings/l.md", "ref": "main"}]}}
        with_github, _c, _s = combine.build(record, dict(facts, github={"url": "https://github.com/o/n", "issues": [], "prs": []}), {}, None, NOW)
        rows = {row["id"]: row for row in with_github["decided"]}
        self.assertEqual(rows["d1"]["home"]["url"], "https://github.com/o/n/blob/main/docs/adr/x.md")
        docs = {row["id"]: row for row in with_github["docs"]}
        self.assertEqual(docs["docs-adr-x-md"]["url"], "https://github.com/o/n/blob/main/docs/adr/x.md")
        self.assertEqual(docs["l1"]["url"], "https://github.com/o/n/blob/main/.trail/learnings/l.md")
        without, _c, _s = combine.build(record, facts, {}, None, NOW)
        self.assertEqual({row["id"]: row for row in without["decided"]}["d1"]["home"]["url"], "documents.html#docs-adr-x-md")
        self.assertEqual({row["id"]: row for row in without["docs"]}["docs-adr-x-md"]["url"], "documents.html#docs-adr-x-md")
        self.assertIsNone({row["id"]: row for row in without["docs"]}["l1"]["url"])  # not on the documents page

    def test_seam14_parts_that_wait_for_each_other_are_a_risk(self):
        def part(pid, after):
            return {"id": pid, "name": pid, "lane": "core", "order": 1, "after": after, "goal": pid, "state": "idea", "steps": []}
        record = {"board.json": settings(), "parts/a.json": part("a", ["b"]), "parts/b.json": part("b", ["c"]),
                  "parts/c.json": part("c", ["a"]), "parts/d.json": part("d", ["d"]), "parts/e.json": part("e", [])}
        page, _changes, _snapshot = combine.build(record, {}, {}, None, NOW)
        risks = [(row["what"], row["why"]) for row in page["risks"] if row["what"] == "These parts wait for each other"]
        self.assertEqual(risks, [("These parts wait for each other", "a, b, c"), ("These parts wait for each other", "d")])

    def test_seam15_three_paths_write_the_unit_once_and_spaces_are_quoted(self):
        repo = self.repo()
        real = os.environ["PATH"]
        for extra in ("/one/bin", "/two/bin:/three/bin", "/four/bin:/five/bin"):
            with mock.patch.dict(os.environ, {"PATH": extra + ":" + real, "HOME": self.user_home}), \
                    mock.patch.object(sync, "sync", return_value={"ok": True}):
                setup.run(repo)
        unit = read_text(os.path.join(self.units, timer.SERVICE))
        self.assertTrue(unit.startswith("# project-board %s\n" % VERSION))
        self.assertIn("Environment=HOME=%s PATH=%s:%s" % (self.user_home, self.bin, timer.BASE_PATH), unit)
        self.assertEqual(read_text(os.path.join(self.home, "dry.log")).count("systemctl daemon-reload"), 1)
        with mock.patch.object(timer.shutil, "which", lambda tool: "/opt/tools/%s" % tool):
            path = timer._fixed_path("/opt/bin")
        self.assertEqual(path, "/opt/bin:%s:/opt/tools" % timer.BASE_PATH)
        self.assertIn('ExecStart="/opt/my bin/board" sync --all', timer._service("/opt/my bin"))

    def test_seam16_a_command_refresh_rings_once_when_the_timer_has_not_run(self):
        found = self.board_for(self.repo())
        os.makedirs(self.config, exist_ok=True)
        with open(os.path.join(self.config, "token.json"), "w", encoding="utf-8") as handle:
            json.dump({"bot": fake("123456:", "A" * 30)}, handle)
        with open(os.path.join(self.config, "chat.txt"), "w", encoding="utf-8") as handle:
            handle.write("424242\n")
        project.write_json(os.path.join(self.config, "ring.json"), {"tokenFile": "token.json", "tokenKey": "bot", "chatIdFile": "chat.txt"})
        state = os.path.join(found.state_dir, "sync.json")
        def curls():
            try: lines = read_text(os.path.join(self.home, "dry.log")).splitlines()
            except OSError: return []
            return [line for line in lines if line.startswith("curl ")]
        old = "2026-01-01T00:00:00+00:00"
        with mock.patch.object(sync_sources, "adapters", return_value=[]):
            sync.sync_all()
            self.assertEqual(curls(), [])
            project.write_json(state, {"at": old, "ok": True, "lastTimer": old})
            sync.sync(found, "tester")
            self.assertEqual(len(curls()), 1)
            self.assertIn("Updating stopped", read_text(os.path.join(self.home, "dry.log")))
            sync.sync(found, "tester")
            self.assertEqual(len(curls()), 1)
            sync.sync_all()
            self.assertEqual(len(curls()), 1)
            sync.sync(found, "tester")
            self.assertEqual(len(curls()), 1)
            project.write_json(state, {"at": old, "ok": True, "lastTimer": old})
            sync.sync(found, "tester")
            self.assertEqual(len(curls()), 2)

    def test_seam17_an_older_engine_leaves_the_pages_of_a_newer_one(self):
        found = self.board_for(self.repo())
        info = os.path.join(self.home, "engine.json")
        index = os.path.join(found.site_dir, "index.html")
        project.write_json(info, {"version": "9.9.9", "path": "/x", "timer": None})
        render.write(found, {}, {}, {})
        self.assertFalse(os.path.exists(index))
        self.assertEqual(project.read_json(info)["version"], "9.9.9")
        os.makedirs(found.site_dir, exist_ok=True)
        with open(index, "w", encoding="utf-8") as handle:
            handle.write("written by 9.9.9")
        render.write(found, {}, {}, {})
        self.assertEqual(read_text(index), "written by 9.9.9")  # the pages of the newer engine stay
        self.assertEqual(project.read_json(info)["version"], "9.9.9")
        project.write_json(info, {"version": VERSION, "path": "/x", "timer": None})
        render.write(found, {}, {}, {})
        self.assertNotEqual(read_text(index), "written by 9.9.9")
        self.assertEqual(project.read_json(info)["version"], VERSION)
        with mock.patch.object(sync_sources, "adapters", return_value=[]):
            sync.sync(found, "tester")
        self.assertEqual(project.read_json(os.path.join(found.state_dir, "sync.json"))["version"], VERSION)
