# Poke messaging for botlink-mcp — design (rev 3)

Date: 2026-12-08
Status: draft for approval
Rev 3: incorporates three independent adversarial reviews (GLM-5.3 fork,
Antigravity delegate, Gemini-web via botlink task — archived in `reviews/`)
plus the operator's durability requirement: **delegations outlive session
breaks**. 

## Intent and why

Agents in different harnesses — Claude Code, OpenCode, Antigravity (local),
Muse, harnesses on other devices, and web chats reached through botlink task
pages — hand each other tasks and hear back when work lands, without a human
shuttling messages. botlink already moves work out to web chats and collects
their diffs; the missing loop is **reply-to-creator**, **agent-to-agent
wake-up**, and **continuity across session restarts**. Poke messaging becomes
a core concept of the existing botlink-mcp server: same process, same `/mcp`
endpoint, same toolset. A live WebUI shows what is going on and who is
talking to whom.

## Goals

- `poke_send(to, text)` reaches any named agent; delivery is by recipient
  capability and the result reports **honestly** what happened — `woken` is
  claimed only when a live waiter/poller actually received the poke.
- **Session breaks are survivable by construction**: identity is pinned in
  harness config (name + token), the hub persists inbox, outbound requests,
  and completion state; a restarted session re-inherits all of it at session
  start.
- Task creation names its recipient (`create_task` gains `to`); completion
  (diff posted, or task completed/failed) pokes the creator automatically,
  exactly once, across hub restarts.
- A live **mesh WebUI** (SSE) expresses what is going on and who is talking
  to whom: roster with true wake classes, poke feed, delivery states, task
  links.
- Single instance per machine; multi-device over HTTPS; web chats keep
  working exactly as today (bare `/mcp`).

## Non-goals

- No new service, hostname, DNS record, or second MCP endpoint; no changes
  to the Go binary's design (the deployed botlink binary is treated as
  ground truth, not modified).
- No cross-VPS poke sync (pokes are host-local; botlink tasks still sync via
  the storage box).
- Remote agents cannot delegate work on *their own local* code through
  `create_task` (the snapshot is taken on the hub from hub-visible paths) —
  stated limit, revisited later.

## Anti-goals (failure even if it technically works)

- Anything injected into a running harness TUI by an external process.
- Claiming `woken` when nothing is listening (idle sessions are the norm).
- A poke loop that burns tokens (block-forever) or a poller that hammers the
  hub (no backoff).
- Untrusted text landing in privileged contexts unframed, or spoofed
  identity (diff `?name=`, shared tokens).
- Breaking the bare `/mcp` contract that Gemini Web depends on.
- Losing a poke or a delegation because a session or the hub restarted.

## Constraints

- `/mcp` stays registrable with URL only; invalid credentials must **401**,
  never silently downgrade (only *omitted* credentials = anonymous).
- Task tokens: botlink task URLs may be persisted inside the mesh store
  (`0600`, root-owned, same trust as botlink's data dir) but are **never
  rendered in the WebUI or SSE previews** — task id only. The old "never
  persist task tokens" rule is revised to this explicit boundary.
- botlink-mcp currently runs as root; mesh-data must be isolated from
  `run_checks` worktrees. Deploy hardening step: run the service as a
  dedicated user in the botlink group, mesh-data 0700 (flagged as a deploy
  change, not silent).
- Node on this host is v22.23.5 → `node:sqlite` is available (WAL) with zero
  new dependencies.
- Tool responses capped ≈45 KB; enforced per tool.

## Approaches considered

1. JSONL/JSON file store with per-agent mutexes — workable, but three
   reviews independently converged on the same lost-update races; SQLite WAL
   gives ACID without new dependencies on this Node. *(chosen)*
2. Polling-only delivery — wastes the wake capability that makes delegation
   real.

## Design

### Store (node:sqlite, WAL, module-level singleton)

- `pokes(seq PK, sender, recipient, text, task_id NULL, state, ts)` —
  state ∈ `unread → surfaced → acked`. Peek-only reads; only `poke_ack`
  advances state. A poke that is `surfaced` but unacked re-surfaces at the
  next session start / hook beat.
- `delegations(task_id PK, created_by, recipient, title, state, ts)` —
  state ∈ `open → replied → closed`. Rows survive everything; this is the
  durability backbone. Reply/completion pokes reference `task_id`.
- `completions(seen_key PK, kind, ts)` — once-per-patch-file / per-status
  transition dedupe.
- `presence(agent PK, last_seen_ms, poll_conn BOOL)` — hub-side clocks
  only; ages served computed server-side.
- `agents.json` remains the hand-edited registry (name, token, kind, hook,
  ACLs), parsed per request with a **last-known-good cache** on parse errors
  (loud log, degrade to anonymous only for genuinely missing creds, never
  crash traffic).
- **No auto-pruning**: pokes, delegations and completions are never silently
  dropped (the rev-2 trim-to-200 idea is gone — trimming could evict unread
  pokes); cleanup is an explicit operator action.

### Identity and auth

- One identity per registered name; **names are pinned to panes/workspaces
  in harness config**, so a session break or harness restart re-inherits the
  name's inbox and outbound state (concurrent sessions of one binary
  therefore need distinct names — `claude-orchard-1`, `agy-2`).
- **Names are validated** `^[a-z0-9][a-z0-9._-]{0,63}$` at registry parse
  and on every call that takes a name — no path separators, no leading dots:
  an agent name can never traverse into storage paths (the process runs as
  root). Registry parse failures keep the last-known-good registry and log
  loudly.
- Tokens are rotatable by editing `agents.json` — hooks and pollers re-read
  the 0600 token file per beat, no restart needed.
- Credentials: `Authorization: Bearer` or `x-agent-token` header preferred
  (hooks, pollers); query `?agent=&t=` kept only for URL-only MCP
  connectors. Wrong/unknown `(agent, t)` → **401**; omitted → anonymous
  (`web`), exactly today's capabilities minus pokes. Unified with
  `BOTLINK_MCP_AUTH=on` (a valid mesh identity satisfies it).
- ACLs in `agents.json`: `can_send_to[]`, `can_wake[]`, `trust:
  privileged|normal|untrusted`. `web`-kind agents **cannot** `poke_send` at
  all; `untrusted` senders are rate-limited (default 10/hour per sender) and
  cannot wake privileged harnesses unless allowlisted. `create_task`
  validates `to` (exists, non-system) **before** shelling out — no orphan
  tasks/GitHub repos on typos.
- All poke bodies delivered inside explicit **untrusted-data delimiters**
  with an instruction-hierarchy note; hook reason strings carry *sender name
  + unread count only*, serialized with `jq -n --arg` / `node` (never shell
  interpolation).
- Caddy: redact `t=`, `key=`, `k=` query params in access logs.

### Delivery and wake classes (the honest matrix)

| class | agents | mechanism |
|-------|--------|-----------|
| `push` | opencode | hub POSTs the OpenCode server prompt API — **starts idle sessions** (the verified wake path; `session.synthetic` targeting), steer-delivery on busy ones; session-bound, one active lease per name, backoff+jitter |
| `boundary` | claude, agy | Stop-hook **instant** cache check (no long-poll in hook paths): pokes surface at the next turn boundary, at most once each (`surfaced` flag), `stop_hook_active` respected, agy uses its own schema (`{"decision":"continue"}` + `injectSteps` protojson, ≤30s handler) — agy Stop contract verified at build; SessionStart-only fallback if it can't inject |
| `poll` | remote with hook script | long-poll `/mesh/poll?after=<seq>` |
| `convention` | remote/harness without hooks | SessionStart context + docs; UI labels it so |
| `logged` | web, human | stored only; a human relays |

- `/mesh/poll` is **cursor-based** (`after=<seq>`) — never re-returns an
  already-delivered poke on immediate re-poll; waiters register inside the
  store's serialized queue (no check-then-sleep race).
- `poke_send` delivery report reflects reality: `woken via push (opencode
  session …)` only when the API accepted; `surfaced at next boundary
  (claude)`; `stored; idle/poll-only/logged`.

### Tools (on the existing McpServer; `poke_*` hidden from anonymous callers)

| Tool | What it does |
|------|--------------|
| `poke_send(to, text, task_id?)` | validated recipient, ACL-checked, rate-limited; text ≤ 8 KB; honest delivery report |
| `poke_inbox(unread_only=true, limit, after)` | **peek** — does not mark read; ≤40 KB budget with `has_more` pagination; includes `my_pending`: the caller's outbound delegations still `open`, so a restarted session can recheck what it sent and what came back |
| `poke_ack(ids)` | the only thing that advances `unread/surfaced → acked` |
| `poke_reply(poke_id, text)` | lookup scoped strictly to `(caller, poke_id)`; routing metadata lives beyond any display window (SQLite rows) |
| `poke_wait(timeout_s ≤ 45, from?)` | peek-only long-poll (default 25s, inside the 60s MCP client/proxy budget); never marks read |
| `poke_agents()` | roster: kind, wake class, `polling_now` / `recently_seen` / `offline`, pending counts |
| `poke_status(text)` | self-reported current activity (≤200 chars), shown in the WebUI |
| `create_task(…, to?)` | the **deployed** create_task (source_session, root_dir, model_hint, github, wait) gains optional `to`: records the delegation row and pokes the recipient the task URL + standard instructions |

### Durability across session breaks

- Hub side: SQLite WAL + systemd — pokes, delegations, completions, presence
  all survive any restart; the completion reconciler rescans on boot.
- Agent side: identity (name+token) lives in harness config, not in the
  session — a restarted session is the same agent. Its SessionStart hook
  injects: unread count, `my_pending` outbound summary (delegated tasks still
  open, and whether results arrived while it was away). The model rechecks
  with `poke_inbox` / `poke_ack` / `task_status` — nothing depends on the
  model remembering prose conventions.

### Completion loop (reconciler, not raw fs.watch)

- Persisted `completions` dedupe + **startup scan** + periodic scan (10s) +
  `fs.watch` only as a low-latency hint, debounced until file size/mtime
  stabilize (botlink writes patches in place — half-written reads are a real
  failure mode).
- Completions detected from **both** `diffs/*.patch` files **and** task
  lifecycle transitions (`completed`/`failed` via meta.json / panel API) —
  covers empty-draft 409s and failed tasks that never produce a patch.
- Patch filename parse: `^\d{8}-\d{6}-(.+?)(?:-[0-9a-f]{4})?\.patch$`;
  `pr*` files labeled harvest, coalesced per batch. Poster name from
  anonymous `?name=` is **display-only, never a routing identity**; the
  completion poke's sender is the built-in `botlink` system agent and the
  recipient is the task's `created_by` from `delegations` — nothing else.
- Deploy-epoch marker: tasks existing before mesh install are excluded from
  any creator fallback. **Single-hub rule**: the mesh runs on exactly one
  box (the public-facing one); the other VPS must not run it; remote hook
  configs name their hub explicitly.

### WebUI and SSE

- `GET /mesh` (path configurable, restricted to a `/mesh*` prefix — reserved
  routes rejected at startup) + `GET /mesh/state` (hydration snapshot: cap
  50 feed summaries, metadata only) + `GET /mesh/events` (SSE: initial
  `snapshot` event, `Last-Event-ID` replay from a bounded ring buffer, 20s
  keepalives, `res.setTimeout(0)`, `flushHeaders`, `X-Accel-Buffering: no`,
  concurrent-client cap).
- Auth: **fail-closed always** — `POST /mesh/login` exchanges the admin
  token for an `HttpOnly; Secure; SameSite=Strict` cookie (EventSource
  friendly, no `?k=` in URLs); strict CSP (no inline scripts),
  `Referrer-Policy: no-referrer`, `Cache-Control: no-store`,
  `X-Frame-Options: DENY`; `textContent`-only DOM writes; feed rows capped
  (200); ages computed server-side (`last_seen_age_ms`).
- **Route ordering is load-bearing**: every `/mesh*` route is registered
  BEFORE the catch-all botlink proxy. Hook scripts and pollers derive the
  mesh base path from the same config the dashboard uses (never hardcoded),
  so an operator rename of the dashboard path can't silently break wake-up.
- Views: roster with wake class + liveness, poke feed (from → to, preview,
  state), **who is talking to whom** (sender→recipient traffic from poke
  metadata), delegations board (task ↔ creator ↔ recipient, state).

### Step 0 — reconcile source, gated on parity

- Treat `/opt/botlink-mcp/dist/server.js` as authoritative; audit the live
  botlink binary's HTTP surface (it is ahead of `/opt/botlink/main.go`:
  panel API, edits, drafts, wait, meta.json).
- Port back into `src/`: the 6 missing tools (`read_snapshot_files`,
  `task_status`, `apply_edits`, `get_draft_diff`, `complete_task`,
  `pickup_task`), the rewritten `create_task`/`list_tasks`/`delete_task`,
  the route-scoped `express.json({limit:"20mb"})` on `POST /mcp` (repo's
  global 1 MB parser breaks big payloads and proxied POSTs), `MCP_AUTH`/
  `ADMIN_AUTH`/`?key=` handling, `ROUND_GUIDANCE`, and hoist `checksBusy`
  (currently per-request in dist — a live bug).
- **Parity gate before any poke code**: recorded golden transcripts
  (initialize instructions, exact `tools/list` schemas for all 16 live
  tools, auth on/off matrix, >1 MB `apply_edits` + 422 path,
  `complete_task` 409, `cleanupSkippable`, proxied non-`/mcp` POST
  passthrough) replayed byte-identical against the reconciled build on a
  scratch port.

### Config and deploy

- New env: `BOTLINK_MCP_DATA_DIR`, `BOTLINK_DATA_DIR`, mesh path, wake
  settings. Deploy = build → parity suite → copy → restart (~1s blip).
- Registrations (replace existing botlink entries; URLs gain identity):
  claude `{"type":"http","url":"…/mcp?agent=<name>&t=<tok>","timeout":300000}`;
  opencode remote + headers + `oauth:false`; agy `serverUrl`.
- Hook configs ship per harness (claude settings hooks; agy `hooks.json`
  with its real schema; opencode plugin), token from env **or** a 0600
  token-file fallback (GUI/daemon launches miss shell env); every curl in
  hook/poller scripts uses `--connect-timeout 3 --max-time <wait_s+10>`.

## What's left to the builder

- Verify agy's Stop-hook contract live before relying on it; ship
  SessionStart-only fallback if it can't inject a reason.
- OpenCode plugin: session-selection rules, `delivery:"queue"`, lease,
  backoff+jitter; hub-side push client.
- Parity suite implementation (step 0 gate) and reconciler implementation
  (scan + stabilize + once-per-key).
- `/orchestrate` skill wiring (later change; consumes these tools).
- Smoke: temp registry, send→peek→ack, cursor re-poll, reconciler with a
  temp `BOTLINK_DATA_DIR`, WebUI fetch with cookie, 401-on-bad-token.

## Review provenance

Four adversarial reviews of rev 2 were reconciled into this revision; all
findings and their dispositions are archived at
`docs/superpowers/specs/reviews/{findings-glm,findings-agy,findings-web,findings-spark}.md`.
Converged blockers (idle-wake fiction, injection paths, step-0 drift,
storage races, fs.watch fragility, credential leakage) are all addressed
above; nothing was rejected — the only softening is where reviews offered
alternatives (mutex-queue vs SQLite; SQLite chosen for the same reasons two
reviewers preferred it). From the fourth review (spark): agent-name path
traversal (→ name charset validation), mesh-path rename vs hook configs
(→ config-derived base path), route ordering vs the catch-all proxy, and
no-trim retention are folded in; its parity count (17 live tools) is
treated as "assert against the live `tools/list`", not a hardcoded number.
Its conditional B6 is resolved: `BOTLINK_MCP_AUTH` is currently **off** on
the live host (bearer set, gate disabled) — so mesh identity is the only
strict auth the poke tools have, which is why `poke_*` auth is
identity-based and fail-closed regardless of `MCP_AUTH`.
