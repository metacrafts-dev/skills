# Project board: design and module contract

For whoever changes the engine. Agents that only use the board do not need this file.

Python 3.9+ standard library only. Every file under 300 lines. Every subprocess has a timeout. Every git call removes inherited `GIT_*` variables, sets `GIT_OPTIONAL_LOCKS=0` and never touches a working folder, the index, `HEAD`, `FETCH_HEAD` or `refs/remotes/*`. Tests use `unittest` and throwaway repositories in a temp folder.

## 1. Who does what

| Thing | Exists | Owner |
|---|---|---|
| Record: questions, parts, notes, words | one branch per project, in that project's repository | the project |
| Engine and timer | once per user account on a computer | nobody; every tool can start or repair it |
| Page | one folder per project under one site folder | the refresh |

**Every project sets itself up.** Any tool runs `board setup` inside the project. It may run many times, from many tools, at the same moment: each step first looks, then adds only what is missing.

## 2. The refresh: one timer, many tools

A tool never owns the timer: sessions end, and four tools would mean four timers.

1. **One timer of the operating system**, `project-board.timer`, every 2 minutes, runs `board sync --all`. It goes through all registered projects one after another. `setup` installs it when it is missing or different; a second tool finds it and leaves it.
2. **Each project has one lock** (`flock`, freed by the system when a process dies). Whoever wants a refresh first writes the file `again`, then tries the lock; when it is taken, it leaves. The holder removes `again` before each round, works while it finds one, and looks once more after it let the lock go (and tries the lock again if it is there). So no wish is lost.
3. **Saving wakes the refresh.** After each save the command starts `board sync` for that project in the background, so the page is current in seconds: a new session, all three streams on `/dev/null`, so that no tool waits for it.
4. **Without a timer** (no systemd, or it stopped) step 3 still runs, and any `board` command starts a refresh when the last one is older than 2 minutes. `check` says "the timer is stopped".
5. **In a sandbox** (no git writes, no home folder, no network) the command leaves the item in the inbox `/tmp/project-board-<uid>/`. The next refresh by anybody files it. `sync --all` reads every inbox folder, also those of projects that are not registered yet: `setup` in a sandbox leaves a request with the path of the repository, and the refresh runs that setup. If this computer has no timer yet, `setup` says so and prints the one command that has to run outside the sandbox.
6. Commands never use the network. Only the refresh and `setup` do.
7. **Several copies of the skill** may exist, one per tool. `~/.local/bin/board` points to one of them. `setup` moves the link only to a newer `VERSION`, or when the target is gone. An older copy hands over to the newer one.

## 3. Folders

```
<skill>/board                  entry: runs engine/cli.py
<skill>/engine/*.py  adapters/ forms/  guides/  page/  tests/
~/.local/state/project-board/     mode 0700
  engine.json                  {version, path, timer: "system"|"user"|null}
  setup.lock
  projects/<id>.json           {id, slug, name, repo, commonDir, public: true|false|null, addedAt, addedBy}
  state/<id>/                  lock, again, sync.json {at, ok, version, lastTimer, ..}, sources/<name>.json, previous.json, changes.jsonl, checks.json, rung.json, .git-fetch-at
  site/index.html, projects.js the list of projects
  site/<slug>/                 the pages, data/, data/docs/, days/<YYYY-MM-DD>/data/
/tmp/project-board-<uid>/<id>/<time>-<random>.json       the inbox; folder 0700, owner checked, no symlinks followed
```

Every place outside the repository can be moved by a variable: `PROJECT_BOARD_HOME` (state), `PROJECT_BOARD_BIN` (`~/.local/bin`), `PROJECT_BOARD_UNITS` (unit files), `PROJECT_BOARD_INBOX`, `PROJECT_BOARD_CONFIG` (`~/.config/project-board`), `PROJECT_BOARD_USER_HOME` (where the agents adapter looks). `PROJECT_BOARD_DRY=1` replaces `systemctl`, `tailscale`, `curl` and `gh` by a stub that writes the call to `$PROJECT_BOARD_HOME/dry.log` and answers from `$PROJECT_BOARD_HOME/dry/<program>.json` when that exists. **Every test derives from `tests/base.py`, which sets all of them to a temp folder.** A test that could touch the real home, `/etc`, the real inbox or a real phone is a fault.

`id` = first 12 hex digits of sha256 of the real path of the git common dir: all worktrees of a repository are one project. `slug` = folder name of the main worktree, in `[a-z0-9-]`, with `-<id[:4]>` when taken.

## 4. The record (branch)

Branch `board`. If a branch `board` exists without a `board.json` that contains `"projectBoard": 1`, it is somebody else's: use `project-board` instead. Reading order: local branch, else the remote one.

```
board.json            {projectBoard:1, name, mainRef, readRefs:[..], denyPaths:[..], adapters:{name:{on:bool, ...settings}}, lanes:[{id,name,serial}], limits:{recordBehindMinutes:60, questionHours:24, silentMinutes:20}, push:true|false}
decisions/<id>.json   {id, kind:"decision"|"action", ask, explain, terms:{}, options:[{id,do,gain,cost}], steps:[..], pick, because, adviceFrom, undo:"easy"|"hard"|"never"|null, blocks:[..], about:[..], asked, by, state:"waiting"|"answered"|"done"|"dismissed", missing:[..], answer:{option,words,at,by}|null, home, doneAt, why}
parts/<id>.json       {id, name, lane, order, after:[..], goal, state:"idea"|"researched"|"planned"|"approved", steps:[{name, ticket?, done?:time}], tickets:[..], branches:[..], plan:"<ref>:<path>@<blob8>"|null, bug:{what,since,ticket?}|null, note, at, by}
notes/<id>.json       {id, kind:"note"|"task", text, at, by, done:time|null}
terms/<slug>.json     {word, meaning, at, by}
guesses/<slug>.json   {key, why, at, by}      a dismissed guess
```
ids match `^[a-z0-9][a-z0-9-]{1,47}$`. JSON is written with sorted keys, 2 spaces, UTF-8, final newline. Times are ISO 8601 with offset, to the second.

## 5. Modules

**engine/safe.py** - `looks_secret(text) -> str|None` (name of the pattern: private key header, `ghp_`/`github_pat_`, `sk-`, `AKIA`, `xox[bap]-`, Telegram bot token, JWT, or `password|token|secret|api_key` followed by `=` or `:` and 16+ non-space characters of at least 3.5 bits entropy); `denied(path, extra) -> bool` (any part of the path equal to or starting with `.env`; names containing `secret`, `credential`, `password`, `id_rsa`, `.pem`, `.key`, `.p12`; plus fnmatch patterns in `extra`); `ident(text) -> slug`.

**engine/project.py** - `find(cwd) -> Project | None` with `id, slug, name, repo, common, home, state_dir, site_dir`; `git(project, *args, input=None, env=None, timeout=20, check=True) -> str`; `register(project, by)`, `registered() -> list[Project]`, `remove(id)`; `tool() -> str` (walks the parent processes in /proc: claude, codex, opencode, agy, minimax-code, cmd, zcode, cursor; else `PROJECT_BOARD_BY`, else "terminal"); `now() -> str`; `run(program, args, input=None, timeout=20, check=True) -> str` (one of systemctl, tailscale, curl, gh; a failing program raises `RunError(program, code, first line of stderr with secrets hidden)`, with `check=False` the text comes back as before). `find(None)` is None: a registered project is found by its folder and listed by `registered()`. `remove(id)` deletes the registration and the state folder, keeps the branch, and says so.

**engine/store.py** - `Store(project)`:
- `branch() -> str|None`, `head() -> sha|None`, `read(path) -> dict|None`, `all(prefix="") -> dict[path, dict]` (one commit, `git cat-file --batch`), `log(limit) -> [{at, subject}]`, `at(time) -> sha|None`.
- `change(fn, message) -> result`: calls `fn(read)` which returns `({path: dict|None}, result)`; builds the tree with a temporary `GIT_INDEX_FILE`, `commit-tree`, then `update-ref <ref> <new> <old>`. When the ref moved it starts again from reading, up to 200 tries with a short random wait. `fn` therefore must be free of side effects. No change means no commit. Author is `project-board <project-board@localhost>`, signing off.
- `create(settings)`: first commit; adopts the remote branch when there is one.
- `exchange() -> str`: fetch with `git -c gc.auto=0 -c maintenance.auto=false fetch --no-write-fetch-head --no-tags --refmap= <remote> +refs/heads/<branch>:refs/project-board/remote` (without the empty `--refmap=` git also moves `refs/remotes/*`; tested); if one side contains the other, move forward; else merge: for each file changed on our side since the merge base (empty tree when there is none) take our change, field by field when the other side changed it too, the later `at`/`asked`/`answer.at` wins; `board.json` without a common base: the remote one wins whole; commit with both parents; push without force, through a remote that exists only in the environment (`GIT_CONFIG_COUNT`, `remote.project-board-push.url`), because a push by the usual name moves `refs/remotes/*` and an address in the arguments could show a password; on refusal repeat up to 10 times. Returns "pushed", "same", "local only: <why>" or "failed: <why>". Never pushes when `push` is false, there is no remote, or the project is public or of unknown visibility.
- `writable() -> bool`. The inbox is `engine/inbox.py`: `put(id, repo, op, args, by)`, `entries(id) -> [(name, request)]` oldest first (checks owner, mode and links; a file that cannot be read is moved to `bad/`), `forget(id, name)` for a request that was carried out, `reject(id, name, request, why)` for one that could not be (it goes to `bad/` with the reason, never lost), `ids()`. A request stays in the inbox until it is filed, so a refresh that dies in the middle loses nothing.

**engine/items.py** - pure: `ask(raw, known_terms, now, by) -> (item, missing)`, `answer(...)`, `part(...)`, `set_field(item, field, value)`, `note(...)`, `done(...)`. `missing` names what is not explained: no `explain` (under 40 characters), a decision with fewer than 2 options, an option without `gain` or `cost`, no `pick` or `because`, an action without steps, `undo` absent, and short forms or codes in the visible texts that nobody explained: `[A-Z]{2,}[0-9]*`, `[A-Z][0-9]+(\.[0-9]+)?`, `#[0-9]+`, minus known words, minus a small list of everyday ones (OK, PC, URL, API, ID, PDF, AI, UTC, GB, MB). Invalid JSON, a bad id, or text that `looks_secret` is refused; everything else is saved, with `missing` stored.

**engine/cli.py** - commands: `ask`, `answer`, `part`, `set`, `note`, `bug`, `fix`, `done`, `ok`, `check`, `show`, `help`, and for the engine `setup`, `sync`, `share`, `remove`, `where`. `ok <id>` says "I looked, this question or part is still right" and stamps it in `checks.json`; the stamps also go through the inbox. `board set board <field>:=<json>` changes `board.json`: the fields of guides/settings.md only (`adapters.<name>` and `limits.<name>` change one source or one limit), types as in section 4. `board part` with `plan: "<ref>:<path>"`, and `board set <id> plan=...`, add `@<first 8 of the blob>` themselves and refuse a ref or path that does not exist; `origin/x` is read from `refs/project-board/heads/x` when that exists. `where` prints the address of `share.json` when the page is shared, and always the file to open. `apply(project, op, args, by)` files one request of the inbox (what `sync` calls); a request that comes back a second time is filed once. Input is a file name or `-`; without either the form is printed; never waits for a terminal. Replies are at most 3 lines (`check` 10). Exit 0 = saved, 1 = refused, 2 = wrong usage. After a save: inbox when not writable, else `sync.wake(project)`.
`ask` with an id that is already answered: refused with "you already have an answer: <words>, <date>", unless `"again": "<why>"` is given. `ask` replies with up to 2 open questions that share an `about` entry.
`check` prints, most urgent first: timer or facts older than 10 minutes; questions with `missing`; questions not confirmed for `questionHours`; answers not carried out; parts whose facts moved since the last record; else "Nothing is due." and stamps `checks.json`.

**engine/sync.py** - `sync(project, by, force=False, from_timer=False) -> dict`, `sync_all()`, `wake(project)`. Order: take the lock, file the inbox, `store.exchange()`, run each adapter that is on and due (`EVERY`), 25 s each, up to 4 at the same time; a failing one keeps its last good facts with their time and gets `{ok:false, note}`; `combine.build`; append changes; `render.write`; ring; write `sync.json`; if `again` exists, once more. A project gets 90 s at most. Each adapter gets `{**mainRef, readRefs, denyPaths, limits, **adapters[name]}` as settings, github also `parts`. An inbox request that cannot be filed goes to `bad/` with the reason and becomes one risk ("<n> saved item(s) could not be filed: <why>"). `sync.json` keeps the `version` that wrote it and `lastTimer` (set by `sync --all` only); a refresh started by a command that finds `lastTimer` older than 10 minutes rings "Updating stopped" once per stop. `sync_all()` also runs valid `setup` requests of projects that are not registered yet.

**engine/timer.py** - `install() -> str`, `state() -> {"kind","active","last"}`, `remove()`. uid 0: units in /etc/systemd/system; others: `~/.config/systemd/user`. Service: oneshot, `Nice=15`, `IOSchedulingClass=idle`, `TimeoutStartSec=10min`, `Environment=HOME=... PATH=...`, `ExecStart=<home>/.local/bin/board sync --all`; first line `# project-board <VERSION>`. The PATH is fixed: the bin folder, `/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin`, then the real folders of `git`, `gh` and `tailscale` when they are elsewhere, sorted, so no tool rewrites what another wrote. `install()` rewrites the service only when the version in the file is older, the ExecStart target differs or the unit is missing; values with spaces are quoted. Timer: `OnBootSec=1min`, `OnUnitActiveSec=2min`, `AccuracySec=15s`. No systemd: returns "none".

**engine/setup.py** - `run(cwd) -> list[str]`, whole run under `setup.lock`: project, branch (fetches the remote one first; when the remote cannot be reached and there is no local record, it stops with "needs you: the remote cannot be reached; a second record would appear" and creates nothing), defaults for `board.json` found by looking (`mainRef` = the remote's default branch, or `dev`/`develop` when that is ahead), registration, link, timer, first refresh. Lines start with "made", "already there" or "needs you". It never edits a file of the working folder: it prints the note (`forms/note.md`) and names the file that lacks it (`CLAUDE.md` when there is one, because Claude Code then reads only that, and `AGENTS.md`).
**engine/share.py** - `share(port=8088, off=False) -> list[str]`: once per computer, only on `board share`: `tailscale serve --bg --http=<port> <site folder>`; says the address; refuses a port in use; a second call with the same port only says the address; `board share --off` ends only what it started. `share.json` is `{url, port}`.
**engine/fetchlib.py** - `mermaid() -> bool`: the first time a document needs it, download `https://cdn.jsdelivr.net/npm/mermaid@13.0.0/dist/mermaid.min.js` into the state folder, check its sha256, copy it to `site/<slug>/lib/`. Without it the page shows the source of the diagram.

**engine/ring.py** - `ring(project, waiting, stopped) -> str`. One message for all new questions, once per question id and `asked`. Telegram: token file and chat id file from `~/.config/project-board/ring.json` {tokenFile, tokenKey, chatIdFile, link}; the token is sent to curl through stdin config, never in the arguments, never printed. No file: no ringing.

**engine/adapters/<name>.py** - `NAME`, `EVERY` (seconds), `detect(project, settings) -> bool`, `collect(project, settings, before) -> dict`. Raises on failure. Facts:

| Adapter | EVERY | Facts |
|---|---|---|
| git | 120 | `{mainRef, mainSha, branches:[{name, sha, at, ahead, behind, remote:bool, unpushed:int}], worktrees:[{path, branch, sha, movedAt, dirty}], tags:[{name, at, sha}], commits24h, merges24h, note?}`; fetches first, into `refs/project-board/heads/*`, at most every 5 minutes (the time of the last fetch is `.git-fetch-at`); `note` says why a fetch failed |
| github | 300 | `{repo, private, url, issues:[{number, title, state, reason, labels, createdAt, updatedAt, closedAt, parent, blockedBy:[open numbers], excerpt, url}], prs:[{number, title, state, draft, branch, closes:[..], createdAt, updatedAt, mergedAt, mergeSha, url}], note?}`; open ones, those closed or merged in 30 days, and those named by parts; one or two GraphQL queries through `gh`; `note` says when the server does not know an optional field; "not logged in", "rate limit" and "not found" become short notes for the page |
| agents | 120 | `{agents:[{tool, cwd, branch, status:"working"\|"idle"\|"waiting"\|"suspended", movedAt}], note?}` only for this project's worktrees; `tool` may be `relay`; `note` says which tool's files were missing |
| docs | 600 | `{docs:[{id, title, purpose, line, path, ref, blob, updated, risky}], hidden:[{path, why}]}` |
| runbook | 600 | `{markdown, from:[..]}` the generated "Build, run, serve and test" |
| decisions | 600 | `{decided:[{id, ask, words, at, label, url, path, ref, blob, updated}]}` from decision records and decision tables (closed map tickets are added by `combine`) |
| lists | 600 | `{lists:[{name, total, done, next, url}]}` checklists and "only on paper" lists from the settings |
| testlogs | 120 | `{runs:[{name, at, ok:true\|false\|null, commit, path}]}` from a glob and patterns in the settings, newest 50 |
| lessons | 600 | `{lessons:[{id, title, at, url, line, path, ref, blob, updated}]}` from `.trail/learnings/` front matter, newest 30; shown as documents |
| reports | 600 | `{reports:[{id, path, title, status, open:int, line, ref, blob, updated}]}` EGM and similar: files `*_report.md` or folders `runs/`, `reports/`, with a `Status:` line and counted `Severity:` lines without `resolved` |
| guesses | 300 | `{guesses:[{key, title, why, label, url}]}` from text patterns in files named in the settings. Tickets are guessed by `combine` from the github facts: open, no open blocker, and label `ready-for-human`, or a `wayfinder:grilling`/`wayfinder:prototype` label, or OWNER in the title |

**engine/combine.py** - pure: `build(record, facts, sources, before, now) -> (page, changes, snapshot)`; `page` follows `page-data.md`. `facts["_checks"]` is `{id: time}` from `checks.json`. Decisions, lessons and documents get their `url` from `facts.github.url`, the ref and the path; without GitHub they link to `documents.html#<id>` when the document is listed there. Lessons and reports are documents too, unless `docs` lists the same id or file. A report with open findings is one risk, "<n> open findings in <title>", five at most, newest first. A cycle in `after` is a risk: "These parts wait for each other: a, b".
**engine/render.py** - `write(project, page, record, facts)`: each data file through a temp file and rename, only when its content changed; `</`, U+2028 and U+2029 escaped; pages copied when they are missing or were written by an older version (an older engine hands over: it does not copy pages a newer one wrote); document bodies from git by blob, only new blobs, and a document that is gone loses its data file; temp files of a killed refresh are swept; the day copy without documents; the project list.

## 6. States of a part

The script finds these; the first rule that fits wins. Tickets are `tickets` and `steps[].ticket`. Branches are `branches`, or names where a ticket number stands alone (`(^|[/t-])<n>([-_]|$)`), or head branches of pull requests that close a ticket.

1. **released**: finished as in 2, and a tag contains the merge. `stateNote` = "in version <tag>". Whether it is live is never guessed.
2. **completed**: every ticket is closed as completed, or every step is done; and no open pull request.
3. **tested**: a test run with `ok` true names the head commit of its branch.
4. **in review**: an open pull request that is not a draft.
5. **building**: a draft pull request, a branch that is ahead, or a worktree with changes that moved within 14 days.
6. **merged**: a pull request of it is merged, nothing of 3-5 fits, and work is left. `stateNote` = "partly merged". It counts as being built, not as finished.
7. else the written state.

Two sources disagree (`conflict`): the record says idea, researched or planned and the script finds 3-6; merged but its ticket is open; the plan's blob is not the confirmed one; a ticket of an open question is closed ("maybe answered", shown at the question).
A bug: `bug` in the record, or an open issue with a label containing "bug" that names the part's ticket as parent or in its excerpt.
Changes come from comparing with `before`, and only for sources that were healthy both times: kinds started, step, completed, bug, fixed, released, decided. A first run fills the last 7 days from close, merge and tag times. Commits are only counted.
Risks: conflicts, a cycle in `after`, a failed newest test run, branches with commits that are on no remote for 6 hours, open findings in a report, sources that fail, hidden documents, a saved item that could not be filed, "record is behind".

## 7. Safety on the way out

`render` runs `looks_secret` over every string it writes, also ticket excerpts and documents: a hit is replaced by "[hidden: looks like a secret]" and listed under risks, a document with a hit is not written at all. Tests build fake tokens by joining strings, so that no scanner stops a push. The page treats every text as untrusted.
