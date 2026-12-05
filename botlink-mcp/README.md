# botlink-mcp

MCP server that exposes **botlink** end to end: reading tasks, creating them,
collecting diffs, harvesting PRs, deleting tasks (incl. the short-lived GitHub
repo) and running the web pnpm checks at a task's base commit. It also FRONTS
the botlink web service: everything on the hostname that is not `/mcp` is
proxied to the local botlink process, so **one hostname serves both** —
`https://botlink.bitrails.dev` (web) and `https://botlink.bitrails.dev/mcp`.

- Endpoints: `https://botlink.bitrails.dev/mcp` (preferred; `mcp.bitrails.dev/mcp` also works)
- Auth: `Authorization: Bearer <BOTLINK_MCP_BEARER_TOKEN>` when set (env file
  `/opt/botlink-mcp/botlink-mcp.env`, chmod 600; currently EMPTY = auth off, because Gemini Web registers a bare endpoint) **plus** the per-task botlink URL
  (with its 32-hex token) passed to every tool call — the same capability the
  web page honors. Wrong task token = the fetch 404s.
- Transport: stateless Streamable HTTP (`sessionIdGenerator: undefined`,
  JSON responses) — one server+transport per request, no session state.

## Tools

Read tools (safe for any model):

| Tool | Caller | What it does |
| --- | --- | --- |
| `get_task` | model | round guidance + prompt + task metadata + the indexed file manifest (paginated) |
| `search_snapshot` | model | substring/regex search across snapshot files, context snippets |
| `read_snapshot_file` | model | one file, line-sliced, capped, with `next_start_line` |
| `read_snapshot_files` | model | BATCH: up to 10 files in one call; even per-file budget; per-file truncation + `next_start_line` |
| `read_raw_chunk` | model | byte-range pagination over prompt/snapshot |
| `get_diffs` | harness | list a task's posted diffs, or read one by name |
| `get_draft_diff` | model | the draft overlay's unified git diff vs the base snapshot (check before completing) |

Lifecycle tools — **model side** (the web model working the task):

| Tool | What it does |
| --- | --- |
| `task_status` | report `delivered` → `started` → `progress` (end every round with it) → `completed`/`failed` events |
| `apply_edits` | ONE call per round with ALL edits: whole-file `content`, exact `search`+`replace` (must match exactly once), or `delete:true`; all-or-nothing — a 422 comes back as readable per-edit errors to fix and retry |
| `complete_task` | submit the draft (an empty draft is noted and skipped) then mark `completed` with the summary as note; returns the stored diff name |

Lifecycle tools — **harness side** (the Claude Code session that owns the task):

| Tool | What it does |
| --- | --- |
| `create_task` | snapshot a repo on this host at a commit (repomix, secret-swept) with `source_session`/`root_dir`/`model_hint` meta; publishes the short-lived GitHub export repo by default (`github: true`); returns task id, link, GitHub repo URL and the wait command |
| `list_tasks` | pulls and lists tasks with totals, state and full links; filter by state/source/model (admin_token only if the admin key is on) |
| `post_diff` | post a raw git diff to a task (legacy channel; web models use `apply_edits` instead) |
| `harvest_prs` | pull new PR diffs from the task's GitHub export repo (admin token) |
| `pickup_task` | mark the task `picked_up` (who=harness) and delete the task's GitHub export repo via `botlink cleanup <id>` (always run; the CLI itself skips repo-less tasks and is idempotent when the repo is already gone) |
| `delete_task` | delete the task (local + storage box; with `github: true` the export repo first — admin token) |
| `run_checks` | worktree at the task's base commit + `pnpm install` + one web suite (`check`/`lint`/`test`), one run at a time; ADVISORY — the merge gate stays authoritative |

### Harness flow (create → wait → review → pickup)

1. `create_task` — returns the task link (relay it to the human → web model), the
   GitHub repo URL, and a `wait:` command.
2. Run the wait command as a **visible background job** (Claude Code: Bash
   `run_in_background`) — it long-polls (`GET .../wait`) until the model reaches a
   terminal state (`completed`/`failed`/`picked_up`) or times out.
3. `get_diffs` — read the stored diff and review it.
4. `pickup_task` — marks the task `picked_up` and deletes the GitHub export repo
   (`botlink cleanup <id>`; the CLI skips repo-less tasks itself).
5. Optionally `run_checks`; `delete_task` when done with the task.

### Round guidance

Sent as the MCP server `instructions` (initialize response) and prepended to
every `get_task` output:

> Web chats fail after about 40 tool calls per turn: work in rounds of at most 30 tool calls.
> - First call task_status with state=delivered, then state=started.
> - Batch reads with read_snapshot_files (up to 10 files in one call) instead of repeated read_snapshot_file calls.
> - Batch ALL of a round's edits into ONE apply_edits call.
> - End each round with task_status state=progress and a note like "Round N: did X; next Y", then stop and tell the user "Round N done — reply continue".
> - When finished, check your work with get_draft_diff, then call complete_task with a short summary.

Every response is a plain `text` block capped ≤ ~45 KB (client-safe).
Task reads go through botlink's LOCAL API (`BOTLINK_ORIGIN`) and lifecycle
commands exec the botlink binary, so all authorization, sync and sweeping
live in one place; no outbound fetch to user-supplied hosts (no SSRF).

## Layout / deploy

Source here (skills repo). Runtime on the new VPS: `/opt/botlink-mcp`
(`dist/` + `node_modules/` + `botlink-mcp.env`), systemd unit `botlink-mcp.service`,
`Restart=always`. Env vars: `BOTLINK_MCP_PORT` (8792), `BOTLINK_MCP_BEARER_TOKEN`,
`BOTLINK_ORIGIN` (default `http://127.0.0.1:8791`), `BOTLINK_MCP_CACHE_DIR`,
`BOTLINK_MCP_CACHE_TTL_MS`, `BOTLINK_MCP_MAX_BYTES`.

```bash
npm install && npx tsc            # build
node dist/server.js               # run (needs botlink on BOTLINK_ORIGIN)
```

Smoke test (all four tools + auth) is the curl set in this file's history;
minimum check: `GET /healthz` → `{"ok":true}`, `POST /mcp` `tools/list`
without bearer → 401 when the access key is on, 200 when off.

## Registering a model (e.g. Gemini/Neon)

Add a remote MCP server: URL `https://botlink.bitrails.dev/mcp`. The access key is
off by default; when on (`botlink-keys enable access`) send
`Authorization: Bearer <BOTLINK_MCP_BEARER_TOKEN>` or use `/mcp?key=<token>`. Then paste a botlink task URL in
chat; the model follows the server `instructions` (round guidance): reports
`task_status delivered`/`started`, reads exactly what it needs
(`get_task`, `search_snapshot`, batched `read_snapshot_files`) — no multi-megabyte
dumps into context — and ships its work with one batched `apply_edits` call per
round, finishing with `get_draft_diff` + `complete_task`.

## Design notes

- Adapted from a Gemini-suggested blueprint (thank-you note in the git
  history); changed: fetches go to botlink's localhost API instead of the
  public URL (kills the SSRF allowlist), name `botlink-mcp`, our hostnames.
- The MCP server never holds task tokens beyond the per-call URL; the disk
  cache under `/tmp` (or `BOTLINK_MCP_CACHE_DIR`) does contain snapshot copies —
  root-only permissions, same trust level as botlink's data dir.
