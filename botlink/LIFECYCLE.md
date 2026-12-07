# botlink task lifecycle, edits and panel — contract

Shared contract for parcels P1–P6. Every worker codes against THIS file; do not change
names, routes, JSON field names or file names without the orchestrator.

## Why
- Web models (Gemini Neon via MCP, Meta Spark via HTTP) hand-write unified diffs badly.
  They now send **whole files or search/replace edits**; botlink keeps a **draft overlay**
  per (task, model) and generates the real `git diff` itself.
- Every task always has both channels: the botlink link (prompt, snapshot, HTTP API; synced to the
  storage box) **and** a short-lived public GitHub repo holding the **real file tree**, which Gemini
  imports without spending MCP tool calls.
- A harness (Claude Code session) creates the task, the human relays the link to a web model,
  the model reports status, and the harness waits on a long-poll and picks the result up.

## Files in a task dir (`$BOTLINK_DIR/tasks/<id>/`)
Existing: `task.json`, `prompt.md`, `snapshot.txt`, `diffs/*.patch`.
**Never add fields to `task.json`.** The old VPS runs an older binary that rewrites it and drops unknown fields.
New:
- `meta.json`: `{"source_session":"…","root_dir":"…","model_hint":"…"}` (written once at create; empty strings allowed for model_hint).
- `events.jsonl`: append-only, one JSON object per line:
  `{"ts":"<RFC3339 UTC>","state":"<state>","who":"<name>","note":"<text>","pct":<0-100 or -1>}`
- `base.tar.gz`: gzipped `git archive` of `base_sha`, written at create time from the clean clone — the exact base file bytes. Never served over HTTP.
- `drafts/<who>/files/<repo-relative path>`: full new content of each changed or added file.
- `drafts/<who>/deleted.txt`: repo-relative paths deleted in the draft, one per line.

`<who>` is the name the model gives: `[a-z0-9._-]{1,40}` after lowercasing; anything else is rejected with 400.
Paths must be clean and relative: reject an absolute path, any `..` segment, any `.git` segment (case-insensitive), a backslash or a NUL with 400.
Size limits: 2 MB per file and 16 MB per edits request.
Every write to these files is followed by `syncUp(id, <sub>)` like the existing diffs code.

## States
`created` → `delivered` → `started` → (`progress`)* → `completed` | `failed` → `picked_up`.
- `created` is written by `botlink create`. `picked_up` is set by the harness. `delivered`/`started`/`progress`/`completed`/`failed` are set by the model.
- Current state = the state of the last event whose state is not `progress`, or `progress` if a
  progress event came after it. Current pct = the pct of the last event with pct ≥ 0, else -1 —
  except that a `completed` task (and a `picked_up` task that was completed) always reports pct 100
  (completion paths post no pct, so a stale last progress value must not survive); `failed` keeps
  its last reported pct.
- Transitions are not enforced beyond: unknown state → 400; `picked_up` only via POST (not the GET form).

## HTTP routes (all under `/t/{id}/{token}/`, token-gated exactly like the existing routes)
| Method & path | Body / query | Response |
|---|---|---|
| `POST status` | JSON `{"state","who","note","pct"}` (`pct` optional, default -1; note ≤ 4000 chars) | `200 {"ok":true,"state":<current>,"pct":<current>}` |
| `GET status/set` | query `state, who, note, pct` (for crawler-style fetchers) | same as POST; rejects `picked_up` |
| `GET status` | — | `200 {"state","pct","meta":{…},"events":[…],"drafts":{"<who>":<files changed>}}` |
| `GET wait` | query `until` (default `completed`; matches `completed`/`failed`/`picked_up` or later), `timeout` seconds (default 600, max 14400) | Long-poll. Re-check the events file every 2 s. Return `200` + the `GET status` JSON once the state is terminal, else `408` + the same JSON when the timeout is hit |
| `POST edits` | query `name=<who>`; JSON `{"edits":[E…]}` where E is `{"path","content"}` (write whole file) or `{"path","search","replace"}` (search must match **exactly once** in the current draft-or-base content) or `{"path","delete":true}` | All-or-nothing. `200 {"ok":true,"files_changed":N}`, or `422 {"ok":false,"errors":[{"index":i,"path":p,"error":"…"}]}` with nothing written |
| `GET draft` | query `name=<who>` | `200 text/plain` unified git diff of the draft vs the base snapshot (empty body if no changes) |
| `POST draft/submit` | query `name=<who>` | Generates the diff, stores it via the existing `storePatch` as a posted diff, `200 {"ok":true,"diff":"<stored file name>"}`; `409` if the draft is empty |
| `POST diffs` (existing) | — | Now also validated: `git apply --check` against the base files from `base.tar.gz` (the snapshot for old tasks). On failure: `422` + the git error text; nothing stored |

`wait` is capped at 64 concurrent waiters (503 when full); run it on the box that serves the public link.

**Base content** of a path = its exact bytes from `base.tar.gz`, limited to the paths in the swept
snapshot: a gzipped `git archive` of `base_sha`, created at create time from the clean clone and never
served over HTTP. The archive holds the whole tree — including files repomix leaves out
(`.gitignore`'d, default-ignored, binaries) that the secret sweep never saw — so `taskBase` in
`botlink/drafts.go` reads it (regular files only for content, `.git` paths skipped, every entry path
kept for the refusal check) and keeps only the entries whose path is also a key of
`parseSnapshot(snapshot.txt)`. **Edits to unswept repo paths are refused**: an edit (any kind) to a
path that is in the full archive but not in the snapshot gets 422 `path not in snapshot` (a delete or
search/replace would echo unswept content through the draft diff; a write would forge a new-file diff
that collides with the real repo), and `checkPatch` rejects a raw patch touching one the same way.
A path in neither the snapshot nor the archive is a new file and still allowed. The result is cached
per task id by the archive's and the snapshot's mtime. Old tasks without `base.tar.gz` fall back to
parsing `snapshot.txt` (repomix plain: blocks of
`================\nFile: <path>\n================\n<content>`; see `botlink-mcp/src/repomix-index.ts`
and `botlink/snapshot.go`'s `parseSnapshot`) — that parse is lossy (trimmed whitespace, ambiguous
trailing newline, forgeable `File:` headers), which is why the archive exists. Note that
`git archive` honours `export-ignore`/`export-subst` in `.gitattributes`, so those files may differ
from the checked-out tree.
**Diff generation:** in a temp dir, `git init`, write the base files for the touched paths, commit,
apply the overlay (writes and deletes), then `git diff` (default `a/` `b/` prefixes; new files and deletes included). Remove the temp dir.

## Keys (both optional, off by default)
- `BOTLINK_ADMIN_AUTH=on` (botlink.env, read by both services) enforces the admin key; `BOTLINK_MCP_AUTH=on` (botlink-mcp.env) enforces the access key on `/mcp` (Bearer header or `?key=`). Toggle with `botlink-keys`.
- With the admin key off, `/panel`, `/` and `list_tasks`/`harvest_prs`/`delete_task` are open to anyone.
- Panel rows and detail pages show the full task link (`BOTLINK_PUBLIC_URL`, default `https://botlink.bitrails.dev`).

## Admin panel (the gating below applies when the admin key is on)
- `GET /panel` — mobile-first HTML list (or markdown in **bot mode** when `Accept` lacks `text/html`, or via `?format=md|html`; sets `Vary: Accept`). Shows totals per state, server-side sorting (`?sort=created|status&order=asc|desc`, default `created desc`), shortened task/GitHub links with Copy buttons, and multi-select mass actions (**Copy links**, **Delete**).
- `GET /panel/t/{id}` — detail page (same HTML/markdown bot-mode negotiation): description, meta, collapsible prompt, events timeline (newest first), drafts (who, files changed, link to the draft diff), posted diffs, full task link with Copy button, GitHub repo, and Delete button.
- `GET /panel/api/tasks` — the same data as JSON (honours `sort` and `order`). `?pull=1` first copies tasks that exist only on the storage box (header `X-Botlink-Pull: failed` if that fails).
- `POST /panel/api/delete` — bulk delete (`{"ids":[...]}`, max 200). Requires `adminOK`, `X-Botlink-Panel: 1`, and `Content-Type: application/json` (otherwise 403). Cleans up each task's GitHub repo first (aborting deletion for that task on cleanup error) and returns `200 {"deleted":[...],"failed":[{"id":"...","error":"..."}]}`.
- Auth: either an `Authorization: Bearer <BOTLINK_ADMIN_TOKEN>` header, or the `botlink_admin` cookie.
  `GET /panel?key=<token>` checks the key in constant time, then sets the cookie (HttpOnly, Secure, SameSite=Strict, Path=/panel, 30 days) and redirects to `/panel`. An unauthenticated HTML `GET /panel` shows a key form (401) that `POST /panel` (form field `key`) checks the same way; unauthenticated markdown `GET /panel` returns 401 plain text hinting `Authorization: Bearer <admin key>`; other panel routes without auth get 404.
- Refresh & CSP: stdlib `html/template` + minimal vanilla JS with a per-response CSP nonce (`connect-src 'self'`). Pages reload every 15 s only while the tab is visible and nothing is selected (or the prompt `<details>` is closed on the detail page).

## CLI
- `botlink create` gets new flags `-source <session name>` (required), `-root <dir>` (defaults to `-repo`) and `-model <hint>`.
  `-github` now **defaults to true**; `-github=false` opts out. Writes `meta.json` and a `created` event.
  Existing output lines stay as they are, plus one new line: `wait: curl -s "http://127.0.0.1:<port>/t/<id>/<token>/wait?timeout=14400"`.
- The GitHub export repo contains the **snapshot's path set with exact bytes from base.tar.gz** (exactly what was secret-swept),
  plus `PROMPT.md` (the prompt) and `README.md`. The README explains how to work: send edits through the MCP
  `apply_edits` tool, or through `POST <link>/edits`; a PR is also accepted and gets harvested.
- `botlink sweep -older 72h`: for every task with a GitHub repo that is in state `picked_up`, or `completed`/`failed` and older than 24 h, or older than the `-older` value, run the existing cleanup.
  A systemd timer unit (`botlink-sweep.service` + `.timer`, hourly) is committed in `botlink/` but **not installed**.

## MCP tools (botlink-mcp; all proxy the HTTP routes above via BOTLINK_ORIGIN, plus the task URL)
- `create_task`: new required parameters `source_session` and `root_dir`, optional `model_hint`; `github` defaults to true. It returns the link, the GitHub repo and the wait command.
- `task_status(url, who, state, note?, pct?)` posts a status event.
- `apply_edits(url, who, edits[])`.
- `get_draft_diff(url, who)`.
- `complete_task(url, who, summary, pct?=100)`: draft/submit (skipped if the draft is empty), then the `completed` status with summary as the note and pct (default 100).
- `pickup_task(url)` (harness side): `picked_up` status, then `botlink cleanup <id>` if the task has a GitHub repo.
- `read_snapshot_files(url, paths[≤10], max_lines_each?)`: batch read.
- **Waiting (harness side).** Right after `create_task`, run the returned `wait:` command as ONE
  background job (up to 14400 s); re-issue only when it exits 408. Never a short re-poll loop.
  When it exits 200: `get_diffs` → review/apply → `pickup_task` (posts `picked_up` and deletes the
  GitHub repo).
- **Round guidance.** It goes in the server `instructions` and at the top of the `get_task` output: web chats fail after about 40 tool calls per turn. Work in rounds of **≤ 30 calls**. First call `task_status delivered`, then `started`. Batch reads with `read_snapshot_files` and batch all of a round's edits into **one** `apply_edits`. End each round with `task_status progress` and a note "Round N: did X; next Y", then stop and tell the user "Round N done — reply continue". When finished, check with `get_draft_diff`, then `complete_task`.
