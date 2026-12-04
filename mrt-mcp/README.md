# mrt-mcp

Read-only MCP server that exposes **botlink** tasks to external AI models
(Gemini/Neon, Spark, ...) over Streamable HTTP. First use of a general "dev
communication with my tools" surface; more tools can be added beside these.

- Endpoint: `https://mcp.bitrails.dev/mcp` (new VPS, behind the same
  cloudflared tunnel as botlink; origin `127.0.0.1:8792`)
- Auth: `Authorization: Bearer <MRT_BEARER_TOKEN>` when set (env file
  `/opt/mrt-mcp/mrt-mcp.env`, chmod 600; currently EMPTY = auth off, because Gemini Web registers a bare endpoint) **plus** the per-task botlink URL
  (with its 32-hex token) passed to every tool call — the same capability the
  web page honors. Wrong task token = the fetch 404s.
- Transport: stateless Streamable HTTP (`sessionIdGenerator: undefined`,
  JSON responses) — one server+transport per request, no session state.

## Tools (all read-only)

| Tool | What it does |
| --- | --- |
| `get_task` | prompt + task metadata + the indexed file manifest (paginated) |
| `search_snapshot` | substring/regex search across snapshot files, context snippets |
| `read_snapshot_file` | one file, line-sliced, capped, with `next_start_line` |
| `read_raw_chunk` | byte-range pagination over prompt/snapshot |

Every response is a plain `text` block capped ≤ ~45 KB (client-safe).
Snapshots are fetched from botlink's LOCAL API (`BOTLINK_ORIGIN`), so no
outbound fetch to user-supplied hosts happens (no SSRF); repomix file offsets
are indexed once per task and cached (TTL 30 min).

## Layout / deploy

Source here (skills repo). Runtime on the new VPS: `/opt/mrt-mcp`
(`dist/` + `node_modules/` + `mrt-mcp.env`), systemd unit `mrt-mcp.service`,
`Restart=always`. Env vars: `MRT_PORT` (8792), `MRT_BEARER_TOKEN`,
`BOTLINK_ORIGIN` (default `http://127.0.0.1:8791`), `MRT_CACHE_DIR`,
`MRT_CACHE_TTL_MS`, `MRT_MAX_BYTES`.

```bash
npm install && npx tsc            # build
node dist/server.js               # run (needs botlink on BOTLINK_ORIGIN)
```

Smoke test (all four tools + auth) is the curl set in this file's history;
minimum check: `GET /healthz` → `{"ok":true}`, `POST /mcp` `tools/list`
without bearer → 401.

## Registering a model (e.g. Gemini/Neon)

Add a remote MCP server: URL `https://mcp.bitrails.dev/mcp`, header
`Authorization: Bearer <MRT_BEARER_TOKEN>`. Then paste a botlink task URL in
chat; the model calls `get_task`, `search_snapshot`, and
`read_snapshot_file` to pull exactly the files it needs — no multi-megabyte
dumps into context.

## Design notes

- Adapted from a Gemini-suggested blueprint (thank-you note in the git
  history); changed: fetches go to botlink's localhost API instead of the
  public URL (kills the SSRF allowlist), name `mrt-mcp`, our hostnames.
- The MCP server never holds task tokens beyond the per-call URL; the disk
  cache under `/tmp` (or `MRT_CACHE_DIR`) does contain snapshot copies —
  root-only permissions, same trust level as botlink's data dir.
