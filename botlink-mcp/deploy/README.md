# botlink-mcp mesh — deploy notes

## What runs where

- Hub: **one** box (this VPS). The other botlink VPS must NOT run the mesh
  (single-hub rule; double-poke otherwise). Remote agents point their
  registrations/hook env at `https://botlink.bitrails.dev`.
- Registry: `/opt/botlink-mcp/mesh-data/agents.json` (0600). Hand-edited;
  live-reloaded per request; a parse error keeps the last-known-good registry.
- Token files: `/opt/botlink-mcp/mesh-data/tokens/<agent>` (0600) — hooks and
  pollers read these, so GUI/daemon launches without shell env work.
- Completions watcher: `BOTLINK_DATA_DIR=/opt/botlink/data` (reconciler scan,
  10s). Deploy epoch file `mesh-data/deploy-epoch.json` — tasks that existed
  before the mesh install never produce completion pokes.

## Registrations (installed)

| harness | registration |
|---------|--------------|
| claude  | `~/.claude.json` → `mcpServers.botlink = {type:"http", url:"https://botlink.bitrails.dev/mcp?agent=claude&t=<tok>", timeout:300000}` + Stop hook in `~/.claude/settings.json` (mesh-hook-claude, token via 0600 file) |
| opencode | `~/.config/opencode/opencode.json` → `mcp.servers.botlink = {type:"remote", url:"…/mcp?agent=opencode&t=<tok>", enabled:true}` |
| agy | `~/.gemini/config/mcp_config.json` → `serverUrl: "…/mcp?agent=agy&t=<tok>"` + `~/.gemini/config/hooks.json` (mesh-hook-agy) |

New/changed registrations take effect at the harness session's next start.

## Operator decisions still open

- **OPENCODE_ORIGIN** — unset: `poke_send` to opencode reports honestly
  `stored; no wake mechanism`. To enable true push wake-up, run opencode with
  its server API reachable and set `OPENCODE_ORIGIN` in
  `/opt/botlink-mcp/botlink-mcp.env` (e.g. `http://127.0.0.1:<port>`), then
  restart botlink-mcp.
- **Dedicated service user** — botlink-mcp still runs as root (unchanged from
  before; mesh-data is 0700/0600 and outside run_checks worktrees). Moving off
  root is a recommended hardening follow-up and needs a data-permission pass —
  an operator decision, deliberately not done silently.
- **agy Stop-hook contract** — shipped schema (`{"decision":"continue"}`
  + reason) comes from agy's own hooks docs; confirm on the first live agy
  session and adjust `bin/mesh-hook-agy` if it differs.

## Hygiene

- Token rotation: edit `agents.json` (and the matching token file) — live
  reload, no restart.
- Caddy: no access logging configured on this host, so query tokens are not
  logged; if logging is ever enabled, redact `t=`, `key=`, `k=` query params.
- `pokewait`/poller curls are bounded (`--connect-timeout 3 --max-time wait+10`);
  poller backoff is jittered 1→30s. Never run loops outside these scripts.
