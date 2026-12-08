diff --git a/REVIEW.md b/REVIEW.md
new file mode 100644
index 0000000..5a2d61a
--- /dev/null
+++ b/REVIEW.md
@@ -0,0 +1,208 @@
+# Adversarial Design Review — Poke Messaging for `botlink-mcp` (`DESIGN.md` rev 2)
+
+Ranked findings, most damaging first. Citations reference snapshot files (`DESIGN.md`, `deployed-dist-server.js`, `repo-src-server.ts`, `botlink-main.go`, `botlink-README.md`).
+
+---
+
+## 1. [BLOCKER] Claude Code / Antigravity `Stop` hooks cannot wake idle sessions, and unread-poll semantics create infinite block loops (Axis 1)
+
+**What breaks:** The core claim that Claude Code `Stop` hooks provide "true wake-up" (`DESIGN.md:65, 117, 130, 148–150`) and honest delivery reporting (`woken via hook (claude)`).
+
+**Concrete failure scenarios:**
+1. **Idle dead-zone (violates Anti-goal #2):** A `Stop` hook only fires at the moment an assistant turn finishes. Once the hook exits and Claude sits idle at the prompt, no hook is running. A poke arriving 30 seconds later sits unread until a human types. If the `Stop` hook tries to hold open via `GET /mesh/poll?wait_s=60`, it freezes the human's terminal for 60s after *every* turn and still drops into the idle dead-zone once `wait_s` or Claude Code's hook timeout expires.
+2. **Infinite token-burning loop:** `/mesh/poll` returns unread pokes without marking them read (`poke_inbox` marks them read, `DESIGN.md:142–144, 184`). If the `Stop` hook blocks with `{"decision":"block","reason":"Poke from <sender>: ..."}` and Claude answers without calling `poke_inbox` (e.g., because the reason already showed the message, or it calls `poke_reply` directly), the poke remains unread. When Claude finishes that turn, `Stop` fires again, `/mesh/poll` returns the exact same unread poke, and `Stop` blocks again indefinitely. `DESIGN.md` also omits checking Claude Code's `stop_hook_active` stdin field.
+3. **Dishonest delivery status:** `poke_send` reports `woken via hook (claude)` (`DESIGN.md:130`) purely from static `agents.json` metadata, even when Claude is idle or closed and no hook will run.
+4. **Unverified `agy` hook schema:** `DESIGN.md:151–153` plans to reuse "the same script" for Antigravity CLI without knowing whether `agy`'s `Stop` hook shares Claude Code's stdin/stdout JSON contract or supports reason injection at all; even if it does, it inherits the same idle dead-zone.
+
+**Required design change:**
+- Stop claiming `Stop` hooks wake idle sessions. Report `woken` *only* when an active in-memory `/mesh/poll` waiter actually received the poke during `poke_send`; otherwise report `stored; idle (surfaces on next turn/session start)`.
+- Introduce a 3-state delivery lifecycle (`unread` -> `surfaced_by_hook` -> `read`/`acked`) or monotonic poll cursor so a `Stop` hook blocks at most once per poke, and enforce Claude Code's `stop_hook_active` loop guard in the hook script.
+- Treat Antigravity as `SessionStart`-only until its exact `Stop` stdin/stdout contract is verified before implementation.
+
+---
+
+## 2. [BLOCKER] OpenCode background long-poll plugin triggers a tight steer storm and double-wakes multi-window sessions (Axis 1)
+
+**What breaks:** OpenCode plugin wake-up (`DESIGN.md:117, 154–155`) under unread-based `/mesh/poll`, multiple sessions, and hub restarts.
+
+**Concrete failure scenarios:**
+1. **Tight re-delivery / steer storm:** Because `/mesh/poll` returns unread pokes and does not advance a cursor or mark them delivered, the plugin receives poke `P1`, calls `steer()`, and immediately loops to call `/mesh/poll` again milliseconds later—before the LLM has executed `poke_inbox`. The hub sees `P1` is still unread and returns immediately, creating a tight loop hammering the hub and firing `steer()` continuously into the running session.
+2. **Multi-window double-wake and target ambiguity:** `DESIGN.md:106` allows one shared identity per harness binary (`opencode`). If two OpenCode windows (or subagent sessions) are open, both plugins poll `/mesh/poll?agent=opencode`, both receive `P1`, and both steer their sessions into executing the same delegated task concurrently. The design also omits how the plugin selects a target session ID when multiple sessions exist or none is active.
+3. **Reconnect storm on hub restart/error:** A 1s deploy restart (`DESIGN.md:229`) or 401/502 error causes naive long-poll loops without backoff to spin at 100% CPU and flood logs.
+
+**Required design change:**
+- Make `/mesh/poll` cursor-based (`?after=<seq>`) or lease-based (`claim_ttl_s`), never repeatedly returning the same unread poke on immediate re-poll.
+- Enforce single active consumer lease per agent identity (or require per-session identities) and specify exact session-selection rules in the OpenCode plugin.
+- Mandate exponential backoff with jitter (e.g., 1s -> 30s cap) on non-200/network errors.
+
+---
+
+## 3. [BLOCKER] Pokes open prompt-injection, POSIX `sh` command/JSON injection, and anonymous identity-spoofing paths into privileged harnesses (Axis 2)
+
+**What breaks:** Trust boundaries between untrusted/low-trust senders and privileged local harnesses (`claude`, `opencode`, `agy`), plus Anti-goal #4 ("Spoofable identity").
+
+**Concrete failure scenarios:**
+1. **Shell/JSON injection in POSIX `sh + curl` hook script:** `DESIGN.md:149, 255` specifies a POSIX `sh + curl` script emitting `{"decision":"block","reason":"Poke from <sender>: …call poke_inbox"}`. Interpolating untrusted poke text containing `"`, `\`, newlines, or shell metacharacters (`$(...)`, backticks) in `sh` either produces invalid JSON (silently breaking wake-up) or executes arbitrary commands on the agent's host.
+2. **Cross-trust prompt injection & inbox-eviction DoS:** Any registered agent (including a low-trust `web` or `remote` agent) can send up to 8 KB directly into a root-adjacent VPS harness's `Stop` hook `reason` (treated by harnesses as high-authority continuation feedback) and `poke_inbox` without untrusted-data framing. Worse, with no rate limit and a 200-entry trim (`DESIGN.md:222`), a compromised or runaway sender can send 200 pokes in seconds and permanently evict legitimate unread pokes before the recipient reads them.
+3. **Unauthenticated poster impersonation on completion pokes:** Any external bot holding only a task URL can `POST /t/<id>/<token>/diffs?name=claude` (`botlink-main.go:803, 848`). The completion loop extracts `claude` from the patch filename, pokes the creator claiming `diff posted by claude`, and routes `poke_reply` to the real registered `claude` agent (`DESIGN.md:195–198`)—impersonating a registered agent without holding its token.
+
+**Required design change:**
+- Never embed raw poke text in `Stop` hook `reason`; pass only static text + sender name + unread count, serialized via a proper JSON encoder (`jq -n --arg ...` or `node`), never shell string concatenation.
+- Wrap poke bodies returned by `poke_inbox` in explicit untrusted-data delimiters; add sender->recipient ACLs (e.g., `web` cannot trigger wake-ups on privileged `harness` agents) and per-sender rate limits; never evict `unread` pokes before older `read` pokes during trimming.
+- Treat `?name=` from anonymous diff POSTs as untrusted display text only—do not route `poke_reply` to a registered agent based on an unauthenticated patch filename.
+
+---
+
+## 4. [BLOCKER] Step 0 severely understates `repo-src` vs `deployed-dist` drift and will break 6 live MCP tools and proxied uploads on first deploy (Axis 4)
+
+**What breaks:** Live web-chat editing/lifecycle contract and proxied botlink HTTP fronting.
+
+**Concrete failure scenarios:**
+1. **Six missing tools and broken tool schemas:** `DESIGN.md:231–238` claims `deployed-dist-server.js` only adds auth modes and `ROUND_GUIDANCE`. Diffing `repo-src-server.ts` (591 lines) against `deployed-dist-server.js` (868 lines) reveals:
+   - **6 live tools missing entirely from `repo-src-server.ts`:** `read_snapshot_files`, `task_status`, `apply_edits`, `get_draft_diff`, `complete_task`, `pickup_task`.
+   - **Breaking signature/behavior changes on existing tools:** `create_task` in `deployed-dist-server.js:284–359` requires `source_session` and `root_dir`, adds `model_hint`, defaults `github: true` (not `false`), passes `-source`/`-root`/`-model`/`-github=...` to the CLI, and emits the `wait:` command; `list_tasks` (`360–404`) calls `/panel/api/tasks?pull=1` JSON with filters instead of `GET /`; `delete_task` (`462–491`) uses `cleanupSkippable` so tasks without GitHub repos do not fail deletion.
+   - **Global 1 MB body parser breaks `apply_edits` and proxied POSTs:** `repo-src-server.ts:528` mounts `app.use(express.json({ limit: "1mb" }))` globally, which rejects `apply_edits` payloads up to 16 MB and consumes JSON request streams before the fallback proxy (`repo-src-server.ts:563`). `deployed-dist-server.js:815` moved `express.json({ limit: "20mb" })` strictly onto `app.post("/mcp", ...)`.
+2. **`task_create_for` mismatch with live `botlink create`:** `DESIGN.md:189` defines `task_create_for(to, title, desc, prompt, repo, sha)`—omitting `source_session`, `root_dir`, `model_hint`, and `github` that the live `botlink` binary expects (`deployed-dist-server.js:311–322`).
+3. **Unaudited drift in `repomix-index` and `botlink-main.go`:** `dist/repomix-index.js` is absent from the snapshot, and `botlink-main.go` in the snapshot is older than the deployed `botlink` binary (it lacks `/panel/api/tasks`, `status`, `edits`, `draft`, `draft/submit`, `wait`, `meta.json`, and `-source`/`-root`/`-model` flags).
+
+**Required design change:**
+- Expand Step 0 to port *all* 6 missing tools, updated schemas, and route-scoped `20mb` JSON middleware from `deployed-dist-server.js`, and audit `dist/repomix-index.js` and the actual deployed `botlink` Go source.
+- Align `task_create_for` parameters with live `create_task` (deriving `source_session` from caller identity if desired, but explicitly accepting `root_dir`, `model_hint`, and `github`).
+- Gate Step 0 with an automated parity test suite asserting: exact `initialize` instructions, exact `tools/list` names + JSON schemas for all 16 existing tools, `MCP_AUTH`/`ADMIN_AUTH` off/on matrix, >1 MB `apply_edits` + 422 formatting, `complete_task` 409 empty-draft path, `cleanupSkippable`, and proxied non-`/mcp` POST body passthrough.
+
+---
+
+## 5. [BLOCKER] Stateless per-request `McpServer` + read-modify-write JSONL/JSON files guarantees lost pokes, corrupt inboxes, and missed wakeups (Axis 6)
+
+**What breaks:** Inbox durability ("The inbox write is the guarantee", `DESIGN.md:123`), `task-links.json`, `agents.json` hot reload, and `poke_wait`/`/mesh/poll` wakeups.
+
+**Concrete failure scenarios:**
+1. **Lost pokes & corrupted JSONL:** `DESIGN.md:221–223` describes `pokes/<agent>.jsonl` as "append-only, per-agent, read-flag per line, trimmed to last 200." Mutating per-line read flags and trimming the head require full read-modify-write rewrites—it is *not* append-only. Because every `/mcp` POST spawns an independent `McpServer` (`deployed-dist-server.js:817`) alongside concurrent `/mesh/poll` and `fs.watch` callbacks, a `poke_inbox` rewrite racing a `poke_send` append silently overwrites and deletes the newly appended poke; two concurrent rewrites interleave and corrupt the JSONL file permanently.
+2. **`task-links.json` lost updates:** Concurrent `create_task`/`task_create_for` calls perform unlocked read-modify-write on `task-links.json`, clobbering earlier links so completion pokes never reach their creators.
+3. **`poke_wait` / `/mesh/poll` check-then-sleep race:** A waiter reads an empty inbox file and yields before registering its in-memory notification listener; a concurrent `poke_send` writes and notifies zero listeners; the waiter then sleeps up to 240s while an unread poke sits on disk.
+4. **Live-read `agents.json` crash on manual edit:** Hand-editing `agents.json` (`DESIGN.md:97`) produces partial/invalid JSON mid-save; concurrent requests calling `JSON.parse` either throw 500s across all MCP/poll calls or fail closed/downgrade every agent to anonymous.
+5. *(Existing proof of this bug class: `deployed-dist-server.js:700` declares `let checksBusy = false;` inside `createMrtServer()`, so the guard resets on every HTTP request.)*
+
+**Required design change:**
+- Replace unlocked JSONL/JSON rewrites with a single module-level store—ideally SQLite in WAL mode (single file, ACID transactions, concurrent readers, zero rewrite races), or a strict per-agent async mutex queue over an append-only log + separate cursor file + atomic write-tmp-rename.
+- Perform check-and-register for `poke_wait`/`/mesh/poll` synchronously inside the same per-agent serialized store queue so wakeups cannot be missed.
+- Cache the last-known-good parsed `agents.json` on syntax error (logging an alert) instead of breaking live traffic, and hoist `checksBusy` to module scope during Step 0.
+
+---
+
+## 6. [BLOCKER] `fs.watch` on `${BOTLINK_DATA_DIR}/tasks/*/diffs/` fails on Linux inotify, reads half-written diffs, drops diffs across restarts, and breaks across two VPSes (Axis 3)
+
+**What breaks:** The automated diff-to-creator completion loop (`DESIGN.md:191–205`).
+
+**Concrete failure scenarios:**
+1. **Linux `fs.watch` does not work as specified:** `fs.watch` does not accept glob paths (`tasks/*/diffs/`). On Linux, `fs.watch(root, { recursive: true })` misses files moved into place by `syncDown`'s `os.Rename(tmp, tasks/<id>)` (`botlink-main.go:158`) and races `acceptPatch`'s `os.MkdirAll(ddir)` + `os.OpenFile` (`botlink-main.go:810–820`). Worse, `acceptPatch` writes directly into `<fname>.patch` without temp-file rename (`botlink-main.go:820–834`), so `fs.watch` fires on 0-byte creation *before* a multi-MB diff finishes writing (creator wakes and reads a truncated patch) and fires multiple `change` events per upload (duplicate pokes).
+2. **Restart/deploy gap:** Any diff posted during `botlink-mcp`'s ~1s deploy restart or crash is never seen by `fs.watch` and the creator is never poked.
+3. **Cross-VPS zero-poke and double-poke split brain:** `botlink-main.go:127–129` returns early from `syncDown(id)` if `task.json` already exists locally. If Agent A creates a task on VPS-1 (`task-links.json` exists only on VPS-1) and a bot posts its diff to VPS-2, VPS-2 uploads to `hostbrr:botlink`, **VPS-1 never pulls the diff**, and Agent A is **never poked**. Conversely, if VPS-2 pulls a task created on VPS-1 (e.g., via `list_tasks` `?pull=1`), VPS-2 has no `task-links.json` entry and mistakes it for a post-deploy CLI task, firing a spurious duplicate poke to `human`.
+4. **Empty-draft completions and `failed` tasks are invisible:** `complete_task` on an empty draft (`409`, `deployed-dist-server.js:646–656`, common for review tasks) and `task_status(state="failed")` write **no `.patch` file**, so watching `diffs/*.patch` leaves the creator waiting forever.
+
+**Required design change:**
+- Replace pure `fs.watch` with a persisted `seen_completions` table/file + startup and periodic reconciliation scan (e.g., every 10s, using `fs.watch` only as a low-latency trigger), debouncing newly seen `.patch` files until size/mtime stabilize.
+- Detect completions from *both* `diffs/*.patch` and task lifecycle status transitions (`completed` / `failed` via `meta.json` or `/panel/api/tasks`).
+- Define explicit multi-VPS ownership: either designate a single hub VPS for poke-tracked tasks (routing diff POSTs there or polling `/panel/api/tasks?pull=1` on the hub) and disable the completion watcher on non-hub VPSes, or carry creator identity in synced task metadata.
+
+---
+
+## 7. [BLOCKER] Query-string tokens (`?t=`, `?k=`), fail-open `ADMIN_AUTH`, missing HTTP security headers, persisted task tokens, and root `run_checks` break credential isolation (Axes 2 & 8)
+
+**What breaks:** Confidentiality of `BOTLINK_ADMIN_TOKEN`, per-agent tokens, per-task capability tokens, and `DESIGN.md`'s own security constraints.
+
+**Concrete failure scenarios:**
+1. **Public exposure when `ADMIN_AUTH` is off:** In `deployed-dist-server.js:21–24`, both `MCP_AUTH` and `ADMIN_AUTH` are **off by default** (`=== "on"`). Using the existing admin check for `/mesh` and `/mesh/events` without fail-closed enforcement exposes the live dashboard, agent roster, poke text previews, and task URLs to the public internet.
+2. **Master admin token in URL query string (`?k=`) + XSS takeover:** `DESIGN.md:163` claims `?k=` is "same as botlink's index," but `botlink-main.go:716–722` actually requires `Authorization: Bearer` (only stale `botlink-README.md:49` mentions `?k=`). Putting `?k=` in browser URLs for `/mesh` and `EventSource('/mesh/events?k=...')` leaks the master admin token into Caddy access logs, browser history, screenshots, and `Referer` headers. Express routes in `deployed-dist-server.js` set **none** of Go's `harden()` headers (`CSP`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, `X-Frame-Options: DENY`). Any `innerHTML` bug in the no-framework dashboard rendering untrusted poke text or `poke_status` allows XSS to steal `BOTLINK_ADMIN_TOKEN` straight from `window.location.search`.
+3. **Query-string agent tokens (`?agent=&t=`) + silent auth downgrade + `MCP_AUTH` conflict:** Every `/mcp?agent=&t=` and `/mesh/poll?agent=&t=` logs plaintext tokens in Caddy unless explicitly scrubbed. Worse, `DESIGN.md:99` downgrades invalid `(agent, t)` pairs to anonymous `web` instead of returning HTTP `401`, silently hiding broken/rotated credentials. And when `BOTLINK_MCP_AUTH=on`, `deployed-dist-server.js:781–799` enforces `BEARER_TOKEN` / `?key=`—conflicting with the `?agent=&t=` URLs in `DESIGN.md:241–244`.
+4. **Direct violation of Constraint line 73 (persisted task tokens) and per-identity isolation (line 262):** `poke_send(..., task_url)` and `task_create_for` persist full task URLs (containing 32-hex task capability tokens) in `pokes/<agent>.jsonl` and stream them over `/mesh/events` to `/mesh`, directly contradicting "Task tokens stay per-call; the MCP never persists them" (`DESIGN.md:73`) and "no on-behalf reads; per-identity isolation stays" (`DESIGN.md:262`).
+5. **Root process runs untrusted `pnpm` next to `agents.json`:** `botlink-mcp` runs as `root` (`DESIGN.md:71`) while `run_checks` executes `pnpm install` and `pnpm test` on task snapshots (`deployed-dist-server.js:754–758`), letting any task repo read `0600` `/opt/botlink-mcp/mesh-data/agents.json` and steal every agent's token.
+
+**Required design change:**
+- Make `/mesh` and `/mesh/events` strictly fail-closed (always require auth even when `BOTLINK_ADMIN_AUTH` is off). Replace `?k=` with a `POST /mesh/login` exchanging the admin token for an `HttpOnly; Secure; SameSite=Strict` session cookie (which `EventSource` sends automatically without URL tokens).
+- Apply `harden()` security headers (`Content-Security-Policy` disallowing inline scripts, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, `X-Frame-Options: DENY`) to all `/mesh*` routes, and mandate `textContent`-only DOM rendering in the dashboard.
+- Accept `Authorization: Bearer` on `/mesh/poll` (keep query params only for URL-only MCP connectors) and add Caddy query-redaction rules. Return `401` when `agent` or `t` is supplied but invalid (only *omitted* params fall through to anonymous `web`), and specify whether valid `(agent, t)` satisfies `BOTLINK_MCP_AUTH=on`.
+- Redact task tokens (and optionally poke bodies, showing metadata/counts only or explicit reveal) in `/mesh` and `/mesh/events`, and either avoid persisting task tokens in JSONL or explicitly revise Constraint line 73 with a documented threat model.
+- Drop `root` for `botlink-mcp` (run as a dedicated user in the `botlink` group) and isolate `run_checks` from `mesh-data/`.
+
+---
+
+## 8. [MAJOR] Poster-name parsing breaks on real `botlink` patch filenames, and CLI vs pre-deploy tasks are indistinguishable (Axis 3)
+
+**What breaks:** `poke_reply` routing on completion pokes (`DESIGN.md:195–198`) and the `creator=human` fallback (`DESIGN.md:201–204`).
+
+**Concrete failure scenarios:**
+1. **Filename format mismatch:** `botlink-main.go:436–438, 496, 815–818` produces `YYYYMMDD-HHMMSS-<name>.patch` (timestamp itself contains a hyphen), `YYYYMMDD-HHMMSS-<name>-<4hex>.patch` on same-second collision, and `YYYYMMDD-HHMMSS-pr<N>-<login>.patch` for harvested PRs. Combined with hyphenated agent names (`claude-orchard-1`, `DESIGN.md:107`), naive hyphen splitting misparses the poster and breaks agent matching.
+2. **Pre-deploy vs CLI-created task ambiguity:** Both pre-deploy tasks and post-deploy CLI-created tasks are absent from `task-links.json`. `DESIGN.md:201–204` expects post-deploy CLI tasks to poke `human` and pre-deploy tasks to produce no poke, but provides no persisted boundary (and `task.json`'s `Created` timestamp uses local `MST` format `2006-01-02 15:04 MST`, `botlink-main.go:318`, not UTC/ISO-8601).
+3. **Multiple diffs per task:** Iterative diff posts or multi-PR `harvest_prs` runs fire repeated completion pokes without coalescing or diff-count context.
+
+**Required design change:**
+- Parse filenames with `^\d{8}-\d{6}-(.+?)\.patch$` (handling optional `-[0-9a-f]{4}` collision suffix carefully, while keeping unauthenticated `?name=` display-only per Finding #3).
+- On first boot, snapshot existing task IDs (or record a UTC deploy-epoch marker) into `mesh-data/` so pre-deploy tasks are unambiguously excluded from the `creator=human` fallback.
+- Include the patch filename and total diff count in completion pokes, with short debounce/coalescing for batch harvests.
+
+---
+
+## 9. [MAJOR] `poke_wait` collides with 60s MCP client timeouts, `poke_inbox` auto-read drops pokes across compaction, and 20×8 KB breaches the 45 KB cap (Axis 5)
+
+**What breaks:** Long-polling via MCP tools, reliable multi-model inbox consumption, and client-safe response sizing.
+
+**Concrete failure scenarios:**
+1. **Timeout race on default parameters:** `@modelcontextprotocol/sdk` defaults to a 60s tool-call timeout—matching `poke_wait`'s 60s default and 4× below its 240s cap (`DESIGN.md:186, 258`). Because `deployed-dist-server.js:819` configures `StreamableHTTPServerTransport` with `enableJsonResponse: true`, no SSE keepalive or `notifications/progress` frames can be sent during the wait. Clients/proxies abort the silent HTTP POST with `-32001 Request timed out`; models treat timeouts as tool breakage and stop polling.
+2. **Destructive read-on-fetch:** `poke_inbox` immediately marks up to 20 pokes read (`DESIGN.md:184`). If a model calls `poke_inbox` while handling a user prompt, defers the pokes, and then hits context compaction or exits, those pokes vanish from `unread_only=true` forever.
+3. **45 KB constraint violation:** `limit=20` × 8 KB/poke = 160 KB, violating `DESIGN.md:75` ("capped ≈45 KB").
+4. **Multi-model convention drift:** Relying on `AGENTS.md`/`CLAUDE.md` snippets for three different models (`DESIGN.md:264–266`) reliably fails under task recency bias and post-compaction amnesia.
+
+**Required design change:**
+- Lower `poke_wait` to default `25s`, max `45s` (safely inside 60s SDK/proxy limits), and make it read-only (return available pokes without marking read).
+- Split `poke_inbox` (non-destructive read) from `poke_ack(poke_ids)` (or default `mark_read=false` with explicit ack after acting).
+- Enforce a hard ~40 KB total response budget in `poke_inbox` with pagination (`has_more`), mirroring `read_snapshot_files`.
+- Rely on `SessionStart` hooks to inject unread counts rather than expecting models to remember boilerplate instructions.
+
+---
+
+## 10. [MAJOR] Node's 5m `requestTimeout` kills SSE, remote hooks hang on network faults/env gaps, and `last_seen < 15m` gives false liveness (Axes 1 & 7)
+
+**What breaks:** Long-lived SSE streams, remote harness hooks over public HTTPS, and accurate roster presence.
+
+**Concrete failure scenarios:**
+1. **SSE disconnects & proxy buffering:** `deployed-dist-server.js:864` uses Node's default `http.Server` (`requestTimeout = 300_000 ms`), terminating `/mesh/events` every 5 minutes. Caddy also buffers SSE chunks unless `res.flushHeaders()` and `X-Accel-Buffering: no` are set and periodic heartbeats are emitted.
+2. **Half-open TCP & missing env vars on remote devices:** A sleeping/roaming laptop leaves `/mesh/poll` half-open; a brief VPS outage hangs synchronous Stop hooks for OS TCP SYN timeout unless strict `--connect-timeout` / `--max-time` bounds are set. Non-login/GUI harness launches often lack shell env vars, and running per-session identities (`claude-orchard-1`, `claude-orchard-2`) conflicts with a single global `~/.claude/settings.json` hook config.
+3. **False positives & false negatives in `last_seen < 15m`:** An open, idle Claude Code session sends no traffic and goes "stale" after 15m; a closed session that stopped 2m ago still shows `active: true`. Meanwhile, `poke_send` tells senders a `kind: "remote", hook: "none"` agent "reads on next poll" (`DESIGN.md:133`) even though it has no poller.
+
+**Required design change:**
+- Disable per-request timeout on `/mesh/events` (`res.setTimeout(0)`), send `: keepalive\n\n` every 20s, set `X-Accel-Buffering: no`, call `res.flushHeaders()`, and cap concurrent SSE clients.
+- Ship remote hook wrappers with `--connect-timeout 3 --max-time $((wait_s + 10))` and a `chmod 600` token-file fallback alongside env vars; document per-project/per-session hook identity binding.
+- Track active `/mesh/poll` connections separately from `last_seen`, report `last_seen_age_ms` computed on the hub, and accurately label `hook: "none"` remote agents as convention-only (`no active poller`).
+
+*(Clock skew note — Axis 7: Hub-recorded `last_seen` holds up against **agent** clock skew, provided the hub computes `last_seen_age_ms` server-side rather than letting the WebUI subtract hub ISO timestamps from browser `Date.now()`.)*
+
+---
+
+## 11. [MINOR] WebUI lacks initial state hydration, `Last-Event-ID` replay, DOM caps, and `BOTLINK_MCP_MESH_PATH` collision guards (Axis 8)
+
+**What breaks:** Dashboard continuity across page reloads/restarts, long-running browser tab memory, and custom dashboard routing.
+
+**Concrete failure scenarios:**
+- Opening `/mesh` or reconnecting after a 1s deploy restart starts with a blank roster, empty feed, and empty collaboration graph because only live SSE deltas are specified (`DESIGN.md:163–175`).
+- Emitting an SSE event for every `/mesh/poll` check-in (`DESIGN.md:164`) and appending DOM nodes without a ring-buffer cap degrades/freezes long-lived tabs.
+- Setting `BOTLINK_MCP_MESH_PATH` to `/`, `/mcp`, `/t`, `/panel`, or `/help` silently shadows existing botlink/MCP routes, and static JS breaks if it hardcodes `/mesh/events`.
+
+**Required design change:**
+- Emit an initial `snapshot` SSE event on connect (or fetch `<mesh_path>/state`) and support `Last-Event-ID` replay from a bounded in-memory ring buffer.
+- Throttle `last_seen` SSE broadcasts (e.g., on state transitions or >=60s intervals) and cap rendered DOM feed entries (e.g., 200 rows).
+- Reject reserved prefixes for `BOTLINK_MCP_MESH_PATH` at startup and inject the configured base path into the served HTML/JS.
+
+---
+
+## 12. [MINOR] `task_create_for` leaks tasks on invalid `to`, `poke_reply` lacks ownership scoping and breaks after 200-entry trim (Axes 2 & 5)
+
+**What breaks:** Clean error handling on task creation and reply routing on busy inboxes.
+
+**Concrete failure scenarios:**
+- If `task_create_for` invokes `botlink create` before validating `to` (exists and `kind !== "system"`), typos create orphaned tasks and public GitHub export repos.
+- If `poke_reply(poke_id, text)` looks up `poke_id` in a global map rather than strictly inside the caller's inbox, an agent can probe or reply to another agent's pokes; if it relies solely on the 200-line trimmed JSONL, replying to older pokes in a busy inbox fails.
+
+**Required design change:**
+- Validate `to` (registered, non-`system`) before calling `botlink create`.
+- Scope `poke_reply` lookup strictly to `(caller_agent, poke_id)` and retain reply-routing metadata beyond the 200-entry display window (naturally solved if backed by SQLite).
