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

| Tool | What it does |
| --- | --- |
| `get_task` | prompt + task metadata + the indexed file manifest (paginated) |
| `search_snapshot` | substring/regex search across snapshot files, context snippets |
| `read_snapshot_file` | one file, line-sliced, capped, with `next_start_line` |
| `read_raw_chunk` | byte-range pagination over prompt/snapshot |
| `get_diffs` | list a task's posted diffs, or read one by name |

Lifecycle tools (for the harness that owns the work):

| Tool | What it does |
| --- | --- |
| `create_task` | snapshot a repo on this host at a commit (repomix, secret-swept), optionally publish the short-lived GitHub repo; returns the public link |
| `list_tasks` | all tasks (needs the botlink admin token) |
| `post_diff` | post a git diff to a task (what the page's input box does) |
| `harvest_prs` | pull new PR diffs from the task's GitHub export repo (admin token) |
| `delete_task` | delete the task (local + storage box; with `github: true` the export repo first — admin token) |
| `run_checks` | worktree at the task's base commit + `pnpm install` + one web suite (`check`/`lint`/`test`), one run at a time; ADVISORY — the merge gate stays authoritative |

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
without bearer → 401.

## Registering a model (e.g. Gemini/Neon)

Add a remote MCP server: URL `https://mcp.bitrails.dev/mcp`, header
`Authorization: Bearer <BOTLINK_MCP_BEARER_TOKEN>`. Then paste a botlink task URL in
chat; the model calls `get_task`, `search_snapshot`, and
`read_snapshot_file` to pull exactly the files it needs — no multi-megabyte
dumps into context.

## Design notes

- Adapted from a Gemini-suggested blueprint (thank-you note in the git
  history); changed: fetches go to botlink's localhost API instead of the
  public URL (kills the SSRF allowlist), name `botlink-mcp`, our hostnames.
- The MCP server never holds task tokens beyond the per-call URL; the disk
  cache under `/tmp` (or `BOTLINK_MCP_CACHE_DIR`) does contain snapshot copies —
  root-only permissions, same trust level as botlink's data dir.
