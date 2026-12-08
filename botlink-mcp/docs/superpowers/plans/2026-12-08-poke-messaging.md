# Poke Messaging Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add poke messaging (agent-to-agent delegation + wake-up + dashboard) as core tools of botlink-mcp, per approved design rev 3.

**Architecture:** One process (existing botlink-mcp). Step 0 reconciles repo src to the deployed dist behind a parity gate; the mesh is new modules (`src/mesh/*`) on a `node:sqlite` WAL store, registered into the existing `/mcp` McpServer and expressed over new `/mesh*` HTTP routes that sit **before** the catch-all botlink proxy.

**Tech Stack:** TypeScript (ESM), Express 5, @modelcontextprotocol/sdk 1.25, zod 3, `node:sqlite` (built-in), `node:test` (built-in) — **zero new npm dependencies**.

**Spec:** `docs/superpowers/specs/2026-12-08-poke-messaging-design.md` (rev 3). Reviews archived at `docs/superpowers/specs/reviews/`.

## Global Constraints

- No new npm dependencies. SQLite via `node:sqlite`; tests via `node --test`.
- Agent names match `^[a-z0-9][a-z0-9._-]{0,63}$`; validate at registry parse and every tool call.
- Invalid `(agent, t)` credentials → HTTP 401. Only *omitted* credentials are anonymous.
- Tool responses ≤ ~45 KB; poke text ≤ 8 KB; `poke_inbox` response ≤ 40 KB with `has_more`.
- No auto-pruning of pokes/delegations/completions.
- `poke_wait` default 25 s, max 45 s; peek-only; never marks read.
- `woken`/`push` claimed only when a live waiter/pusher actually received the poke.
- Every `/mesh*` route registered **before** the catch-all botlink proxy; `BOTLINK_MCP_MESH_PATH` must match `^/mesh(/.*)?$` (boot-fail otherwise).
- Poke bodies delivered inside untrusted-data delimiters; hook reason strings carry sender + count only, JSON via `jq -n --arg` (never shell interpolation); hook/poller curls use `--connect-timeout 3 --max-time <wait_s+10>`.
- No tmux anywhere. No changes to the Go binary.
- Heavy commands (`npx tsc`, `node --test`) run through `/root/.cache/tmp/bos-delegate/heavy` (host rule).
- Commits end with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.

## Review Focus

1. Poke text containing `"`, `\`, newlines, `$(…)` must never break hook JSON or execute — test: hook harness feeds a crafted poke, asserts output parses as JSON and carries no poke text (Task 8).
2. Invalid `(agent, t)` must 401, not downgrade to anonymous — test asserts 401 + that anonymous callers get no `poke_*` tools (Task 4, Task 5).
3. Concurrent `poke_send` + `poke_inbox` + `poke_ack` on one inbox must lose nothing — interleaved Promise.all test (Task 3).
4. A diff that lands while the service is down must produce exactly one completion poke after restart — boot-scan test against a temp data dir (Task 6).
5. `poke_inbox` at the 40 KB budget must paginate (`has_more`), never truncate mid-message or drop unread rows (Task 5).

---

### Task 1: Parity harness (golden recorder/checker)

**Files:**
- Create: `scripts/parity.mjs`

**Interfaces:**
- Produces: `node scripts/parity.mjs --build <distDir> --port <p> --record|--check [--env-file <f>]` — boots `dist/server.js` with `BOTLINK_MCP_PORT=<p>`, `BOTLINK_MCP_DATA_DIR=<tmp>`, isolated env; deterministic golden set normalized (volatile ids/dates → `<id>`/`<ts>` placeholders).
- Golden set: `initialize` (instructions string), `tools/list` (names + full JSON schemas), anonymous vs `?agent=&t=` tool lists (poke visibility), auth matrix (`MCP_AUTH=on` × none/`?key=`/bearer; invalid pair → 401), error shapes for invalid args on `create_task`, `complete_task`, >1 MB body → 422 shape, proxied non-`/mcp` POST passthrough (botlink's 404 JSON for unknown path).

- [ ] **Step 1:** Write `scripts/parity.mjs` (record/check modes, temp data dir per run, normalization map at top of file).
- [ ] **Step 2:** Record goldens from the **deployed dist copied to a scratch dir**: `/root/.cache/tmp/bos-delegate/heavy node scripts/parity.mjs --build /opt/botlink-mcp/dist --port 8793 --record` → writes `test/goldens.json`. Expect: recorded, exit 0.
- [ ] **Step 3:** Re-check against same build: `--check` passes (proves harness determinism).
- [ ] **Step 4:** Commit `feat: parity harness for botlink-mcp builds`.

### Task 2: Phase 0 — reconcile `src/` to deployed dist (parity-gated)

**Files:**
- Modify: `src/server.ts`, `src/repomix-index.ts` (if drifted vs `dist/repomix-index.js`)

**Interfaces:**
- Consumes: Task 1 harness (`--check`).
- Produces: repo src byte-equivalent to deployed behavior: tools `read_snapshot_files`, `task_status`, `apply_edits`, `get_draft_diff`, `complete_task`, `pickup_task` restored; `create_task` (source_session/root_dir/model_hint/github-default-true/wait), `list_tasks` (panel API), `delete_task` (cleanupSkippable); `express.json({limit:"20mb"})` scoped to `POST /mcp` only; `MCP_AUTH`/`ADMIN_AUTH`/`?key=`; `ROUND_GUIDANCE`; `checksBusy` at module scope.

- [ ] **Step 1:** Diff `dist/server.js` vs `src/server.ts` tool-by-tool; list deltas in the PR/commit body.
- [ ] **Step 2:** Port the deltas (mechanical transcription from dist, TS-idiomatic, no behavior changes).
- [ ] **Step 3:** `/root/.cache/tmp/bos-delegate/heavy npx tsc` → clean.
- [ ] **Step 4:** `/root/.cache/tmp/bos-delegate/heavy node scripts/parity.mjs --build dist --port 8794 --check` (build fresh to scratch dist) → PASS.
- [ ] **Step 5:** Commit `feat: reconcile src to deployed dist (parity-gated)`.

### Task 3: Mesh store + registry

**Files:**
- Create: `src/mesh/store.ts`, `tests/store.test.mjs`

**Interfaces (produced):**
- `openStore(dataDir): Store` with `insertPoke({sender,recipient,text,taskId?})→seq`, `listPokes(agent,{unreadOnly,limit,after})→{pokes,hasMore}`, `ackPokes(agent,seqs)→n`, `getPoke(agent,seq)`, `pokeCountBySender(sender,sinceMs)→n`
- `insertDelegation({taskId,createdBy,recipient,title})`, `getDelegation(taskId)`, `setDelegationState(taskId,state)`, `listOpenDelegationsCreatedBy(agent)`
- `seenCompletion(key)→boolean` (INSERT OR IGNORE → true only first time)
- `touchPresence(agent,pollConn?)`, `listPresence()→[{agent,lastSeenMs,pollConn}]`
- `loadRegistry(dataDir)→{agents:Map<name,AgentDef>,error?}` — AgentDef `{name,token,kind:"harness|remote|web|human|system",hook:"claude|agy|opencode|none",trust:"privileged|normal|untrusted",canSendTo?:string[],canWake?:string[]}`; last-known-good cache `mesh-data/agents.cache.json` (0600) on parse error; name regex validated per entry; built-in `botlink` system agent merged in.

- [ ] **Step 1:** Write `tests/store.test.mjs` (node:test): name-regex cases (`../x`, `a/b`, `.hidden`, 65 chars → reject); interleaved `Promise.all(insertPoke×5, listPokes, ackPokes)` loses nothing and states advance only via ack; `seenCompletion` twice → true then false; registry cache survives a corrupt `agents.json`; WAL file exists after open.
- [ ] **Step 2:** Run `node --test tests/store.test.mjs` → FAIL (module missing).
- [ ] **Step 3:** Implement `src/mesh/store.ts` per signatures; schema exactly `pokes(seq INTEGER PK AUTOINCREMENT, sender, recipient, text, task_id, state DEFAULT 'unread', ts)`, `delegations(task_id TEXT PK, created_by, recipient, title, state DEFAULT 'open', ts)`, `completions(seen_key TEXT PK, kind, ts)`, `presence(agent TEXT PK, last_seen_ms, poll_conn)`; `PRAGMA journal_mode=WAL`; all writes on the single connection (serialized by SQLite).
- [ ] **Step 4:** Test → PASS. **Step 5:** Commit `feat(mesh): sqlite store + agents registry`.

### Task 4: Identity, ACLs, rate limit

**Files:**
- Create: `src/mesh/identity.ts`, `tests/identity.test.mjs`

**Interfaces:**
- Consumes: Task 3 (`loadRegistry`, `pokeCountBySender`).
- Produces: `resolveIdentity(req, registry) → {status:"agent", agent} | {status:"anon"} | {status:"invalid"}` — reads `Authorization: Bearer`, `x-agent-token`, then query `agent`+`t` (query **only** when headers absent); header+query conflict → invalid. `canSend(from, toDef) → {ok, reason?}` (web-kind never; `canSendTo` allowlist wins; untrusted rate-limited 10/h). `canWake(from, toDef)`.

- [ ] **Step 1:** Tests: wrong token → invalid; omitted → anon; query fallback works; conflict → invalid; web sender denied; untrusted 11th poke/hour denied; allowlisted untrusted→privileged send ok.
- [ ] **Step 2:** FAIL → **Step 3:** implement → **Step 4:** PASS → **Step 5:** Commit `feat(mesh): identity, ACLs, rate limit`.

### Task 5: Wake + mesh MCP tools wired into server.ts

**Files:**
- Create: `src/mesh/wake.ts`, `src/mesh/tools.ts`, `tests/tools.test.mjs`
- Modify: `src/server.ts` (register mesh tools; per-identity `tools/list`; env `BOTLINK_MCP_DATA_DIR`, `OPENCODE_ORIGIN`)

**Interfaces:**
- Consumes: Tasks 3–4.
- Produces: `registerWaiter(agent, fn)→unregister`; `deliver(store, registry, fromAgent, toAgent, {text,taskId}) → {cls, report}` — push only if `toAgent.hook==="opencode"` and `OPENCODE_ORIGIN` set: POST `{origin}/api/session/{id}/prompt` `{text, delivery:"steer"}` (session id from `toAgent.ocSession` or most-recent via `{origin}/session`); single attempt, no retry. Else honest classes per spec table.
- `registerMeshTools(server, deps)` registers `poke_send`, `poke_inbox`, `poke_ack`, `poke_reply`, `poke_wait`, `poke_agents`, `poke_status` (zod schemas; anonymous callers never get them — `createMrtServer(identity)` skips registration); `create_task` schema gains optional `to:` — validated (exists, kind ≠ system) **before** exec; on success inserts delegation + pokes recipient with task URL + standard bot instructions.

- [ ] **Step 1:** Tests (`tests/tools.test.mjs`): anonymous registration list has no `poke_*`; agent registration has exactly the 7 + create_task has `to`; `poke_send` >8 KB → error text; delivery report says `stored; idle` when no waiter, `woken via push` is asserted **only** with a fake OPENCODE_ORIGIN http server that 200s; `poke_inbox` paginates at 40 KB (`has_more:true`, all rows intact); `poke_wait` with a waiter resolves < 1 s and does NOT mark read; `poke_ack` then `unread_only` empty; `poke_reply` on another agent's seq → error; `create_task(to:"nope")` errors without exec (assert botlink CLI not invoked via injectable runner).
- [ ] **Step 2:** FAIL → **Step 3:** implement wake.ts + tools.ts + server.ts wiring → **Step 4:** PASS + parity still green (`--check`) → **Step 5:** Commit `feat(mesh): poke tools, wake, honest delivery`.

### Task 6: Completion reconciler

**Files:**
- Create: `src/mesh/reconciler.ts`, `tests/reconciler.test.mjs`
- Modify: `src/server.ts` (start on boot with `BOTLINK_DATA_DIR`, epoch file `mesh-data/deploy-epoch.json`)

**Interfaces:**
- Consumes: Task 3 store.
- Produces: `startReconciler({store, dataDir, intervalMs=10_000, epochMs}) → {stop()}` — scans `<dataDir>/tasks/*/diffs/*.patch` + `<dataDir>/tasks/*/meta.json` state; stabilizes each candidate across two scans (size+mtime equal); once-per `"<taskId>/<filename>"` (and once per status transition key); parse `^\d{8}-\d{6}-(.+?)(?:-[0-9a-f]{4})?\.patch$`; `pr*` → kind `harvest` (coalesce: one poke per scan-batch); completion poke sender = `botlink` system agent → delegation `created_by` only when delegation exists and task started after epoch; lifecycle transitions (`completed`/`failed`) from meta.json or panel API also emit; no delegation + post-epoch CLI task → poke `human`.

- [ ] **Step 1:** Tests: temp data dir; patch present **before** start (downtime case) → exactly one completion poke; same file re-scanned → no second; `pr…` → harvest label; failed task without patch → poke; no delegation + pre-epoch task → silent.
- [ ] **Step 2:** FAIL → **Step 3:** implement → **Step 4:** PASS → **Step 5:** Commit `feat(mesh): completion reconciler`.

### Task 7: Mesh HTTP — poll/login/state/events + dashboard

**Files:**
- Create: `src/mesh/http.ts`, `src/mesh/dashboard.ts` (exports `DASHBOARD_HTML`, `DASHBOARD_JS`), `tests/http.test.mjs`
- Modify: `src/server.ts` — call `registerMeshHttp(app, deps)` **before** the catch-all proxy registration.

**Interfaces:**
- Produces: `registerMeshHttp(app, deps)` routes (under `BOTLINK_MCP_MESH_PATH`, default `/mesh`): `POST …/login` (admin token → `botlink_mesh` HttpOnly+Secure+SameSite=Strict cookie, constant-time compare, fail-closed), `GET …/state` (cookie/bearer; JSON snapshot: roster+presence ages server-side, 50 feed rows metadata-only, delegations), `GET …/events` (SSE: `snapshot` on connect, `Last-Event-ID` replay from ring buffer(500), 20 s `: keepalive`, `res.setTimeout(0)`, `flushHeaders()`, `X-Accel-Buffering: no`, cap 25 clients), `GET …/poll?agent&t&after=<seq>&wait_s≤45` (cursor + in-process waiter registered inside store turn; 401 invalid), `GET …` + `GET …/app.js` (static strings; headers: CSP `default-src 'none'; script-src 'self'`, `no-store`, `no-referrer`, `X-Frame-Options: DENY`; JS uses `textContent` only).
- `DASHBOARD_JS` fetches `<base>/state`, renders roster (wake class, `polling_now/recently_seen/offline`), feed, sender→recipient counts, delegations board.

- [ ] **Step 1:** Tests: boot app on ephemeral port; login sets cookie attrs; state without auth → 403; events sends snapshot then keepalive (2 s wait); poll immediate re-poll after seq → empty; poll with waiter wakes on poke_send; wrong `t` → 401; mesh path `/evil` → boot throws; `GET /mesh` 200 with CSP header before proxy would ever see it.
- [ ] **Step 2:** FAIL → **Step 3:** implement → **Step 4:** PASS + parity green → **Step 5:** Commit `feat(mesh): poll/login/SSE dashboard`.

### Task 8: Hook + poller scripts, opencode plugin

**Files:**
- Create: `bin/mesh-lib.sh`, `bin/mesh-hook-claude`, `bin/mesh-hook-agy`, `bin/mesh-poller`, `bin/opencode-plugin/mesh.js`, `tests/hooks.test.mjs`

**Interfaces:**
- Consumes: `/mesh/poll` cursor semantics; env `BOTLINK_MESH_URL`, `BOTLINK_MESH_AGENT`, token from `BOTLINK_MESH_TOKEN` **or** `BOTLINK_MESH_TOKEN_FILE` (0600).
- Behavior: claude hook reads stdin JSON (respects `stop_hook_active` → exit 0 when true), polls with `after=<cursor>` from state file, on new pokes emits `jq -n --arg r "Pokes from <senders>: n unread — call poke_inbox."` block JSON — **never** poke text; agy variant emits `{"decision":"continue","reason":…}`; poller loops with backoff 1→30 s jitter; plugin (JS) equivalent for opencode with session targeting.

- [ ] **Step 1:** `tests/hooks.test.mjs` boots the full app on a scratch port, seeds a poke whose text is `x"$(touch /tmp/pwned)"'\n'${…}`, runs `bin/mesh-hook-claude` with fake stdin → output parses as JSON, contains sender+count only, `/tmp/pwned` does not exist; `stop_hook_active:true` → no block; cursor advances (second run → no block).
- [ ] **Step 2:** FAIL → **Step 3:** implement scripts (all curls `--connect-timeout 3 --max-time <wait+10>`) → **Step 4:** PASS → **Step 5:** Commit `feat(mesh): harness hooks + poller`.

### Task 9: Deploy + live smoke (operator-visible steps)

**Files:**
- Create: `deploy/mesh-agents.example.json`, `deploy/README.md` (registration snippets, Caddy log-redaction snippet, systemd dedicated-user change — flagged, not silent)
- Modify: `/opt/botlink-mcp` runtime + harness registrations (live steps, run only after Tasks 1–8 green)

- [ ] **Step 1:** `npx tsc` + full `node --test tests/` + parity `--check` green through `heavy`.
- [ ] **Step 2:** Bootstrap `/opt/botlink-mcp/mesh-data/` (0700): `agents.json` with `claude`, `agy`, `opencode`, `human` (+tokens, kinds, hooks); deploy dist; restart `botlink-mcp.service`; `curl /healthz` → `{"ok":true}`.
- [ ] **Step 3:** Live smoke: registration URLs applied (claude `timeout:300000`, opencode headers+`oauth:false`, agy `serverUrl`); `poke_send` claude→opencode→claude round trip through the real harnesses; boot-scan catches the existing adversarial-review task completion; dashboard loads via login cookie.
- [ ] **Step 4:** Commit `feat(mesh): deploy configs + smoke results`; report the dedicated-user change decision to the operator.

## Notes for implementers

- Phase 0 (Tasks 1–2) is mechanical transcription from `/opt/botlink-mcp/dist/server.js` — do not "improve" behavior; the parity gate is the arbiter.
- Mesh code must assume the per-request-stateless server model: any mutable module-level state lives in the store or an explicitly single-instance object created once at boot (`server.ts` bottom), never inside `createMrtServer()`.
- Everything is behind the existing `bearerAuth`-less bare `/mcp`; mesh tools self-guard via identity. `MCP_AUTH=on` must keep working for web chats (valid mesh identity satisfies it — Task 4 resolves this before `bearerAuth` runs).
