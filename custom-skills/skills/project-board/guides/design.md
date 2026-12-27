# Project board: design and module contract

Python 3.9+ standard library only. Every file under 300 lines. Every subprocess has a timeout. Every age calculation goes through `clock.age(then,now)` (engine/clock.py): a time in the future (over 60 s) counts as very old = due and gives one risk "The clock of this computer jumped". Every age goes through `clock.age(then, now)`; a future time is very old. Every git call strips inherited `GIT_*`, uses `GIT_OPTIONAL_LOCKS=0` and `project.GIT_SAFE`: `-c core.hooksPath=/dev/null -c core.fsmonitor=false -c gc.auto=0 -c maintenance.auto=false`. It never writes index, `HEAD`, `FETCH_HEAD` or refs. Working-tree status also disables each repository filter (`-c filter.<name>.clean/smudge/process/required`); filters are asked per working folder with a `config.worktree` (`--worktree` included), and a failed question or a name outside `[A-Za-z0-9._-]` leaves `dirty` null. Tests use `unittest`, derive from `tests/base.py`, and throwaway repositories in a temp folder.

## 1. Who does what

| Thing | Exists | Owner |
|---|---|---|
| Record: questions/parts/notes/words | one branch per project, in that repository | the project |
| Engine and timer | once per user account | nobody; any tool can start/repair it |
| Page | one folder per project under one site folder | the refresh |

**Every project sets itself up.** Any tool runs `board setup`; many may run at once, so each step adds only what is missing.

## 2. The refresh: one timer, many tools

A tool never owns the timer: sessions end, four tools would mean four timers.

1. **One timer**, `project-board.timer`, every 2 minutes runs `board sync --all` through registered projects one by one; `sync --all` prints one line per problem and exits 1 when a project failed, was killed, could not push, or the disk is full; `setup` installs it when missing or different and repairs it.
2. **One lock per project** (`flock`, freed on death). A refresh writes `again`, tries the lock and leaves if taken. The holder removes `again` before each round, repeats while present, and wakes a successor if it survives the 90 s deadline.
3. **Saving wakes the refresh**: each save starts `board sync` in the background (new session, streams `/dev/null`; its process group ends itself after 120 s).
4. **Without a timer** step 3 still runs; read-only commands (`check`, `show`, `where`) refresh when the last is older than 2 minutes. A command refresh and `check` compare `lastTimer` with the clock: older than 10 minutes, or missing 10 minutes after registration, is "The timer has not run since HH:MM." as risk and ring.
5. **In a sandbox** (no git/home/network) the item goes to inbox `/tmp/project-board-<uid>/` as a request file named by its entry id; any refresh files it. A request stays until its operation succeeds: git, lock, checkout and network errors retry without limit (2 minutes, then 30 minutes after 10 tries); refusal by content moves it to `bad/` with reason. `pending` and `quarantined` are risks until filed, retried or removed. `sync --all` also runs valid sandbox `setup` requests of unregistered projects, finishing one only with registration and record marker; without a timer `setup` prints the outside command.
6. Commands never use the network; only refresh and `setup` do.
7. **Several skill copies** may exist. `setup` copies engine files into `<state home>/engine/.new-<random>/`, hashes every file into `files.json`, verifies it, and renames it to `<VERSION>-<first 8 of sha256(files.json)>`; points `~/.local/bin/board` there, installs a newer `VERSION`, removes old copies except the last two; the skill's `board` hands over to a newer copy (§3). `setup`, the timer check and hand-over verify `files.json` (extra or changed = broken); a broken copy is replaced from skill or previous good copy; adapters run only from `files.json`.

## 3. Folders

```
<skill>/board                  entry: hands over to a newer installed engine, else runs engine/cli.py
<skill>/engine/*.py  adapters/ forms/  guides/  page/  tests/
~/.local/state/project-board/     mode 0700
  engine.json                  {version,path,timer:"system"|"user"|null}
  engine/<VERSION>-<sha8>/     installed copies (last two kept): board, engine/, forms/, page/, files.json
  setup.lock
  projects/<id>.json           {id,slug,name,repo,commonDir,roots:[sha..],public,publicFor,visibilityAt,visibilityError,addedAt,addedBy}
  state/<id>/                  lock,again,sync.json,sources/<name>.json,previous.json,changes.jsonl,checks.json,rung.json,inbox-tries.json,docs.json,docs.rules.json,.git-fetch-at,.git-unpushed.json
  site/index.html, projects.js the list of projects
  site/<slug>/                 pages, data/, data/docs/, days/<YYYY-MM-DD>/data/
~/.config/project-board/allow.json    machine-local allowances, never in the record
/tmp/project-board-<uid>/<id>/<time>-<random>.json       inbox entry; folder 0700, owner checked, no symlinks followed
```

Variables move paths: `PROJECT_BOARD_HOME` (state), `PROJECT_BOARD_BIN` (`~/.local/bin`), `PROJECT_BOARD_UNITS` (units), `PROJECT_BOARD_INBOX`, `PROJECT_BOARD_CONFIG` (`~/.config/project-board`), `PROJECT_BOARD_USER_HOME` (agents adapter). `PROJECT_BOARD_DRY=1` replaces `systemctl`/`tailscale`/`curl`/`gh` by a stub logging `$PROJECT_BOARD_HOME/dry.log` (program, argument count, cleaned stdin) and answering from `$PROJECT_BOARD_HOME/dry/<program>.json`. **Tests derive from `tests/base.py`, which sets all to a temp folder**; touching the real home, `/etc`, real inbox or real phone is a fault.

`id` = first 12 hex of sha256 of the real git common dir path. `slug` = main worktree folder in `[a-z0-9-]`, with `-<id[:4]>` when taken. `roots` = up to five root commits of `mainRef` else remote default else `HEAD`; never board refs; saved at registration. `public` is true/false/null; `publicFor` = sha256 of the real push address (`git remote get-url --push`); a changed address resets `public` null; visibility over 30 minutes is asked again; `visibilityAt` and `visibilityError` record check time and failure.

`allow.json` is `{"<project id>":{"files":["/abs/folder/*"],"push":"<sha256>"}}`. `board allow <folder pattern>` adds a pattern; `board allow --push` stores the hash of the present push address, not only the project. File allowances compare real paths, follow no symlink out of an allowed folder, and accept regular files only.

## 4. The record (branch)

Branch `board`; if it exists without `board.json` containing `"projectBoard":1`, use `project-board`. Remote branches count only by exact full ref name (`refs/remotes/<remote>/board`; `origin/feature/board` is not a record). Reading order: local branch, else remote. The branch is never written while a symbolic ref or checked out in any working folder (`Blocked` says why).

```
board.json            {projectBoard:1,name,mainRef,readRefs:[..],denyPaths:[..],adapters:{name:{on:bool,...settings}},lanes:[{id,name,serial}],limits:{recordBehindMinutes:60,questionHours:24,silentMinutes:20},push:true|false}
decisions/<id>.json   {id,kind:"decision"|"action",ask,explain,terms:{},options:[{id,do,gain,cost}],steps:[..],pick,because,adviceFrom,undo,blocks:[..],about:[..],asked,by,state:"waiting"|"answered"|"done"|"dismissed",missing:[..],answer:{option,words,at,by}|null,home,doneAt,why,later?:bool}
parts/<id>.json       {id,name,lane,order,after:[..],goal,state:"idea"|"researched"|"planned"|"approved",steps:[{name,ticket?,done?:time}],tickets:[..],branches:[..],plan:"<ref>:<path>@<blob8>"|null,bug:{what,since,ticket?}|null,note,at,by,live?:"on"|"off"|null}
notes/<id>.json       {id,kind:"note"|"task",text,at,by,done:time|null}
terms/<slug>.json     {word,meaning,at,by}
guesses/<slug>.json   {key,why,at,by}      a dismissed guess
```
ids match `^[a-z0-9][a-z0-9-]{1,47}$`. JSON sorted, 2 spaces, UTF-8, final newline. Times ISO 8601 with offset, to the second.

## 5. Modules

**engine/safe.py**: `looks_secret(text)` catches private key headers, `ghp_`/`github_pat_`, `sk-`, `AKIA`, `xox[bap]-`, Telegram bot tokens, JWTs, and `password|token|secret|api_key` with `=`/`:` and 16+ non-space chars of 3.5+ bits entropy; `clean(obj)->(obj,hits)` replaces nested secret strings by "[hidden: looks like a secret]"; `denied(path,extra)` blocks `.env*` parts, secret/credential/password/id_rsa/.pem/.key/.p12 names, and fnmatch `extra`; `ident(text)`; `no_login`.

**engine/project.py**: `find(cwd)->Project|None` (`id,slug,name,repo,common,home,state_dir,site_dir`); `git(project,*args,input=None,env=None,timeout=20,check=True)` with `GIT_SAFE`; `register(project,by)` saves `roots`, keeps `public`/`publicFor`; `registered()`, `remove(id)` (deletes registration/state, keeps branch), `tool()` (parent process name, else `PROJECT_BOARD_BY`, else "terminal"), `now()`, `run(program,args,input=None,timeout=20,check=True)` for systemctl/tailscale/curl/gh (failure: `RunError` with hidden secrets). Access: `allowed(project,path)` (repository files or `allow.json` pattern, real paths, regular files), `allows_pattern`, `allow`, `may_push(project)->(bool,why)`: public true never; else only when `publicFor` matches the one push address (`get-url --push --all`; more than one = no push) and `visibilityAt` is under 30 minutes, or `allow.json` push names that hash; stale visibility is asked again and failure refuses with `visibilityError`. `identity(project)->(ok,common,roots)`, `remote_url`, `roots`.

**engine/store.py**: `Store(project)`; all git uses `project.GIT_SAFE`. `branch()`, `new_name()`, `head()`, `read(path)`, `all(prefix="")` (one commit via `cat-file --batch`; blobs over 256 KB are not read, `RecursionError`/`MemoryError` unreadable), `log(limit)`, `at(time)`, `filed(entry_id)` (`requests.json`). `change(fn,message,trailers="")`: `fn(read)` returns `({path:dict|None},result)`; temp index tree, `commit-tree`, `update-ref <ref> <new> <old>`; moved ref retries 200 times; a lock file is waited out up to 5 s, then the save goes to the inbox with "The record is locked by <path> (since <time>). If no git command runs, remove it.", which `check` shows; no change no commit; author `project-board <project-board@localhost>`. `create(settings)`: first commit, adopts remote branch. `exchange(timeout=None)->str`: deadline clamps every git call; fetch `--no-write-fetch-head --no-tags --no-recurse-submodules --refmap= <remote> +refs/heads/<branch>:refs/project-board/remote`; fast-forward or field-by-field merge (our change stays; both changed -> later record; dicts merge key by key; `after`, `tickets`, `branches`, `about`, `blocks` merge as sets; steps by name; answered vs changed question keeps answer and adds `<id>-2` waiting; two answers to one revision keep `otherAnswers` with conflict; `board.json` without base: remote wins; a merge writes dropped values to `merge-notes.json`, newest 50, shown by `check` for 7 days; `requests.json` and `merge-notes.json` merge as unions, newest 500 requests); push without force to exactly that address, via env-only remote (`GIT_CONFIG_COUNT`,`remote.project-board-push.url`) keeping passwords out of arguments; refusal retries up to 10 times; returns "pushed","same","local only: <why>","failed: <why>","local only: out of time"; never pushes when `push` false, no remote, or `may_push` refuses. `writable()` sets `blocked`.

**engine/inbox.py**: `put(id,repo,op,args,by)`; `entries(id)` returns `(name,request)` oldest first (owner, mode, no links; unreadable -> `bad/`); `take(id)->[entry]` adds `id` (file name) and `project`, leaving files; `finish(entry)` deletes; `reject(entry,why)` moves to `bad/` with reason; `ids()`. Refused requests older than 30 days go. Requests stay until finished or rejected; `quarantined(id)` lists `bad/`, `retry(id,name)` moves one back. `sync_inbox` calls `cli.apply(found,entry)`; the commit records `requests.json` and `store.filed(id)` skips a request saved before a kill.

**engine/items.py**: pure `ask`,`answer`,`part`,`set_field`,`note`,`done`; `revision(item)` = first 12 hex of sha256 over `(kind,ask,explain,options,steps)`; answers keep the `ask` and `rev` they were given for; `answer`/`done`/`set` carry `rev`, mismatch refused; an answered question cannot be rewritten without `again`; `live` takes "on","off"/null; `later` boolean. `missing` lists what is unexplained (explain under 40 chars, under 2 options, option lacking `gain`/`cost`, no `pick`/`because`, action without steps, absent `undo`, short forms/codes in visible text, minus known everyday words). Invalid JSON, bad id or secret text is refused; else saved with `missing`.

**engine/cli.py**: commands `ask`/`answer`/`part`/`set`/`note`/`bug`/`fix`/`done`/`ok`/`check`/`show`/`help`, `board show inbox` (waiting and refused saves), `board retry <id>`, engine `setup`/`sync`/`share`/`remove`/`where`; `board allow ...` is handled in `board` before cli. `apply(project,op,args=None,by=None,entry=None)` files one inbox request: sets `refiled`, returns "Already filed: <id>" if `store.filed(entry id)`, else saves the `requests.json` entry; `ok` stamps `checks.json`. Input file or `-`; replies ≤3 lines (`check` 10); exit 0/1/2 = saved/refused/usage. After save: inbox if not writable, else `sync.wake`. `check` prints most urgent first: send failure, waiting or refused saves, timer/facts older than 10 minutes, what a merge left out in 7 days, missing/unconfirmed/changed, else "Nothing is due."; stamps `checks.json`.

**engine/sync.py**: `sync(project,by,force=False,from_timer=False)->dict`, `sync_all()`, `wake(project)`, `stale_refresh(found,seconds=120)`. Identity first: repo exists, common dir equals `commonDir`, roots overlap saved `roots`; else "not found since <time>: <why>", nothing read/written. Order: lock, inbox, sources before exchange (fresh github facts feed `access.refresh_visibility`), `store.exchange(timeout=remaining)`, due adapters, `combine.build`, changes, `render.write`, `ring.ring`, `sync.json`. 90 s per project; remaining time passes to inbox, exchange, render and ring. Adapter processes: `board _adapter <name>` sets `PR_SET_PDEATHSIG` on Linux, at most 4 at once, 25 s, its group killed on every exit; failure keeps old facts/time and `{ok:false,note}`. Settings add `**adapters[name]`; github also `parts`. Visibility binds to `publicFor`: a changed address drops old github facts. `sync_all()` and `wake` run every project in its own process group (`board sync` for it) and kill the group after 120 s; the next project always gets its turn; the killed one gets the risk "The refresh was stopped after 2 minutes" and `sync.json` (`stopped`) says so. `engine/fetching.run(project,settings,seconds)` runs before the adapters, inside the limit, at most 60 s, only when the module exists. `changes.jsonl` keeps the newest 2000 lines (rewrite by rename); `engine/.new-*` older than 1 hour and `bad/` entries older than 30 days are removed. `sync.json` has `version`, `lastTimer` (`sync --all`), `exchange:{at,result,okAt}`, `pending`, `quarantined`, `notFoundSince`, `stopped`; exchange failure risk "The board could not be sent to the remote since HH:MM: <why>", two hours ring once. Empty configured sources give note/risk "nothing found with these settings".

**engine/timer.py**: `install()->str`, `state()->{"kind","active","last"}`, `remove()`. uid 0: `/etc/systemd/system`; others `~/.config/systemd/user`. Service: oneshot, `KillMode=control-group`, `Nice=15`, `IOSchedulingClass=idle`, `TimeoutStartSec=10min`, `MemoryMax=1G`, `TasksMax=64`, `Environment=HOME=... PATH=...`, `ExecStart=<home>/.local/bin/board sync --all` (link points to installed engine copy, surviving a deleted skill folder), first line `# project-board <VERSION>`. Fixed PATH: bin folder, standard system folders, then git/gh/tailscale folders. ``install()` rewrites only when version older, ExecStart differs or unit missing; else repairs an inactive timer. Timer `OnBootSec=1min`, `OnUnitActiveSec=2min`, `AccuracySec=15s`, `Unit=project-board.service`; no systemd: "none".

**engine/setup.py**: `run(cwd)->list[str]`. Work under `setup.lock` (branch, defaults, registration, copy, link, timer, note); first refresh starts after lock release. Builds and verifies a generation as in §2.7 and replaces broken copies; `engine.json` gets `path` (with `source`). Lines start "made"/"already there"/"needs you"; settings outside the repository not covered by `allow.json` give "needs you: allow access to <path> with: board allow <folder pattern>". Unreachable remote with no local record stops with "needs you: the remote cannot be reached; a second record would appear", creating nothing. Never edits working files: prints `forms/note.md`, names the lacking file (`CLAUDE.md` else `AGENTS.md`).

**engine/share.py**: `share(port=8088,off=False)->list[str]`: only on `board share`, `tailscale serve --bg --http=<port> <site folder>`; says the address; refuses a used port; the same port again only says it; `--off` ends only what it started. `share.json` is `{url,port}`.

**engine/fetching.py**: `run(project,settings,seconds)->{ok,note,at}` fetches before the adapters, at most 60 s, `--no-recurse-submodules`, default unpack limits; a timeout kills its group (SIGTERM, 3 s, SIGKILL) and sweeps new, closed, earlier-written temporary object names. Failures wait 5 min, 30 min, 2 h, then 6 h; `fetch.json` then says "Branches on the remote could not be read since <time>".

**engine/fetchlib.py**: `mermaid()->bool`: downloads mermaid@13.0.0 from jsdelivr into state once, checks sha256, copies to `site/<slug>/lib/`; else page shows diagram source.

**engine/ring.py**: `ring(project,waiting,stopped,timeout=None)->str`. One message for all new questions, once per id and `asked`. A `later` question never rings; first refresh stores `done:false`, so removing `later` rings it once. Token/chat files from `~/.config/project-board/ring.json` {tokenFile,tokenKey,chatIdFile,link}; curl gets address, chat id, parse mode and text only via `--config -` on stdin (arguments just `-sS --max-time 20 --config -`); text is cleaned. No file: no ringing.

**engine/adapters/<name>.py**: `NAME`, `EVERY`, `detect(project,settings)->bool`, `collect(project,settings,before)->dict`; raises on failure.

| Adapter | EVERY | Facts |
|---|---|---|
| git | 120 | `{mainRef,mainSha,branches:[{name,sha,at,ahead,behind,remote:bool,unpushed:int}],worktrees:[{path,branch,sha,movedAt,dirty}],tags:[{name,at,sha}],commits24h,merges24h,note?}`; `worktrees[].branch` is the checked-out branch; worktree commit times from one `for-each-ref`; the fetch is `fetching.run`'s step; `ok`/`note` come from `<state dir>/fetch.json`; only successful counts are cached; a failed count is null and adds `note: some counts are not known` |
| github | 300 | `{repo,private,url,issues:[{number,title,state,reason,labels,createdAt,updatedAt,closedAt,parent,blockedBy:[open numbers],excerpt,url}],prs:[{number,title,state,draft,branch,closes:[..],createdAt,updatedAt,mergedAt,mergeSha,url}],note?}`; open, closed/merged in 30 days and parts' issues; one or two GraphQL queries via `gh`; `private` feeds visibility; `note` for missing fields/login/rate limit/not found |
| agents | 120 | `{agents:[{tool,cwd,branch,status:"working"\|"idle"\|"waiting"\|"suspended",movedAt}],note?}` this project's worktrees only; `tool` may be `relay`; `note` names missing tool files |
| docs | 600 | `{docs:[{id,title,purpose,line,path,ref,blob,updated,risky}],hidden:[{path,why}],deniedCount:int}`; `deniedCount` counts hidden denied paths; hidden rows give path and why (denied path/symlink/too large/unreadable) |
| runbook | 600 | `{markdown,from:[..]}` generated "Build, run, serve and test" |
| decisions | 600 | `{decided:[{id,ask,words,at,label,url,path,ref,blob,updated}]}` from decision records/tables (closed map tickets added by `combine`) |
| lists | 600 | `{lists:[{name,total,done,next,url}]}` lists from settings |
| testlogs | 120 | `{runs:[{name,at,ok:true\|false\|null,commit,path}]}` from settings glob/patterns, newest 50 |
| lessons | 600 | `{lessons:[{id,title,at,url,line,path,ref,blob,updated}]}` from `.trail/learnings/` front matter, newest 30, shown as documents |
| reports | 600 | `{reports:[{id,path,title,status,open:int,line,ref,blob,updated}]}` EGM-like `*_report.md` or folders `runs/`, `reports/`, with `Status:` and counted `Severity:` lines without `resolved` |
| guesses | 300 | `{guesses:[{key,title,why,label,url}]}` from settings text patterns; outside files need an allowance. `combine` guesses tickets from github facts: open, no open blocker, label `ready-for-human`, `wayfinder:grilling`/`wayfinder:prototype`, or OWNER in title |

Settings naming files outside the repository are refused with "not allowed on this computer: <path>. Run: board allow '<path>'"; `setup` lists them as "needs you".

**engine/combine.py**: pure `build(record,facts,sources,before,now)->(page,changes,snapshot)`; `page` follows `page-data.md`. `facts["_checks"]` is `{id:time}` from `checks.json`. Decisions, lessons and documents link via `facts.github.url`, ref and path; without GitHub to `documents.html#<id>`. A `later:true` question is not counted as waiting. `meta.deniedDocs` = docs `deniedCount` + hidden rows with why "denied path".

**engine/render.py**: `write(found,page,record,facts,timeout=None)`: data files via temp file + rename only when changed; `</`, U+2028, U+2029 escaped; pages copied if missing or older; document bodies from git by blob only when new; gone documents lose their file, day doc lists pruned, temp files swept; day copy without documents; project list; `timeout` bounds the refresh and document git reads.

## 6. States of a part

The script finds these; the first rule that fits wins. Tickets are `tickets` and `steps[].ticket`. Branches are `branches`, names where a ticket number stands alone (`(^|[/t-])<n>([-_]|$)`), or head branches of pull requests closing a ticket.

1. **released**: finished as in 2 and a tag contains the merge; `stateNote` = "in version <tag>". Live is never guessed; the record's `live` field ("on"/"off") adds "live" or "live, switched off" only where it fits.
2. **completed**: every ticket closed as completed, or every step done; and no open pull request.
3. **tested**: a test run with `ok` true names its branch head commit.
4. **in review**: an open pull request that is not a draft.
5. **building**: a draft pull request, a branch ahead, or a worktree changed within 14 days.
6. **merged**: a pull request merged, nothing of 3-5 fits, work left; `stateNote` = "partly merged"; counts as built, not finished.
7. else the written state.

Two sources disagree (`conflict`): record says idea/researched/planned and script finds 3-6; merged but ticket open; plan blob not confirmed; open question's ticket closed ("maybe answered", shown there).
A bug: `bug` in record, or open "bug"-labelled issue naming the part's ticket as parent or in its excerpt.
Changes compare with `before`, only for sources healthy both times: started/step/completed/bug/fixed/released/decided; a first run fills 7 days from close/merge/tag times; commits only counted.
Risks: conflicts, cycle in `after`, failed newest test run, branches with commits off remote 6 hours, open report findings, failing sources, hidden documents, saved items pending or quarantined, exchange failure, timer not run, empty configured source, "record is behind", hidden secret text, the clock jumped.

## 7. Safety on the way out

Every text from git or gh passes `safe.no_login` and `safe.clean` before it is stored.

`sync` runs `safe.clean` over record and facts after reading, and page/changes/snapshot before writing: a secret becomes "[hidden: looks like a secret]" and one risk ("A text was hidden", "looks like a secret"); all written files see clean data. A document with a hidden hit is not written ("A document is hidden"). Denied document names are only counted, never shown. Pushing checks visibility and `allow.json`. Tests join fake token pieces. The page treats all text as untrusted.
