diff --git a/REVIEW-poke-messaging-design.md b/REVIEW-poke-messaging-design.md
new file mode 100644
index 0000000..9f9f073
--- /dev/null
+++ b/REVIEW-poke-messaging-design.md
@@ -0,0 +1,376 @@
+# Adversarial review: poke messaging for botlink-mcp (DESIGN.md rev 2)
+
+- Task `20261208-adversarial-review-poke-messaging-design-for-bot-b1a4`, snapshot 135,966 B, 6 files.
+- Reviewer: spark, 2026-12-08. Read-only review; no code changed.
+- Ground truth checked: `DESIGN.md` (270 lines, full); `botlink-README.md` (full);
+  `deployed-dist-server.js` bearerAuth (lines 781-799), `/mcp` handler (810-867),
+  `ROUND_GUIDANCE` (33-40), `createMrtServer` tool list (17 tools);
+  `repo-src-server.ts` bearerAuth (503-514), `/mcp` handler (527-557), tool list
+  (11 tools); `botlink-main.go` `acceptPatch` (792-837), `syncDown` callers
+  (122, 208, 404), `nameSan` (792).
+- External facts verified by web search at review time: Claude Code Stop hook
+  `{"decision":"block","reason":"..."}` (real; 8 stop-hook continuations max,
+  then Claude overrides the block and ends the turn; hook input carries
+  `stop_hook_active`); Antigravity CLI `Stop` hook answers
+  `{"decision":"continue","reason":...}` (only `Stop` reaches the model; agy
+  documents no loop guard; hook handler timeout defaults to 30 s); OpenCode
+  `session.synthetic` with `delivery:"steer"` interrupts an in-flight turn and
+  wakes an idle session.
+
+## Verdict: NOT CLEAN — 6 BLOCKER, 12 MAJOR, 9 MINOR
+
+The design fails its own core promise for the common case (an idle recipient),
+understates step 0 by six whole tools, and leaves the completion detector,
+the dashboard, and agent-name handling in states that break or expose the
+system. No finding below requires bringing tmux back.
+
+## BLOCKER
+
+**B1 — Stop hooks cannot wake an idle agent. The headline feature is false
+for the common case.**
+A Claude Stop hook fires only when a turn ends; an idle agent has already
+ended its turn, and nothing in the design starts a new one. SessionStart fires
+only on a new session, which requires a human. Same shape for agy: `Stop`
+fires at loop end only. So a poke to an idle Claude/agy recipient does
+nothing until a human intervenes — exactly the design's own anti-goal ("a poke
+to a hook-capable, poke-capable agent that silently waits for the human to
+relay it"). Only OpenCode's steer can wake an idle session. The delivery label
+"woken via hook (claude)" is therefore false for idle recipients, and
+`poke_send` will report it anyway: the hook script only runs at the next Stop,
+if a turn is ever in progress. Second, independent failure inside the same
+mechanism: Claude Code caps Stop-hook continuations at eight in a row, then
+overrides the block and ends the turn. A model that does not call `poke_inbox`
+— nothing forces it to — burns eight continuations and the wake silently gives
+up. The design never mentions `stop_hook_active`, so its hook would re-block
+on every continuation and burn the budget.
+Change: the design must state the truth table (busy agent: wake possible;
+idle agent: no wake path on Claude/agy, steer-only on OpenCode) in
+`poke_send` results and in the WebUI; the hook script must check
+`stop_hook_active` and must not block when the poke was already surfaced; and
+an unread poke to an idle hook-capable agent must be labeled "stored; no wake
+path until next session", never "woken via hook".
+
+**B2 — Step 0 drift is six whole tools plus auth modes, not the two items
+named. A build from repo src would silently delete live surface.**
+`repo-src-server.ts` registers 11 tools; deployed `dist/server.js` registers
+17. Missing from src: `read_snapshot_files`, `task_status`, `apply_edits`,
+`get_draft_diff`, `complete_task`, `pickup_task` — `complete_task` is the tool
+this review workflow itself uses. Also missing from src: `ROUND_GUIDANCE`
+entirely; `MCP_AUTH`/`ADMIN_AUTH` flags and `?key=` bearer support in
+`bearerAuth` (src only checks `BEARER_TOKEN` presence); JSON body limit is
+1 MB global in src vs 20 MB scoped to `/mcp` in deployed (a >1 MB diff POST
+would 413 after a src-built deploy). The design names only "auth-mode system
+and `ROUND_GUIDANCE` injection" and verifies against "the live smoke set" —
+no smoke set exists in the snapshot or is specified anywhere, and there are no
+tests for the MCP server at all. A hand port from compiled JS back to TS,
+checked by an undefined curl set, cannot prove equivalence.
+Change: enumerate the full drift tool-by-tool in the design; record a
+request/response corpus against the live server first, then diff old dist vs
+new dist over that corpus before any deploy; add a regression check per
+missing tool. Do not deploy from src until the corpus diff is clean.
+
+**B3 — The completion detector as specified misses every task created after
+MCP startup, and has no startup rescan.**
+The design watches `${BOTLINK_DATA_DIR}/tasks/*/diffs/` — a glob evaluated at
+startup. Nothing subscribes new task directories created later (via
+`create_task`, `task_create_for`, or the CLI), and nothing rescans on startup.
+A diff landing during the ~1 s deploy restart is likewise lost, with no
+high-water mark and no periodic reconciliation. Since tasks are created
+constantly, the normal case — not the edge case — is a task with no watcher,
+so its diffs never trigger a completion poke. The headline "diff lands →
+creator poked" fails systematically while the design claims "filesystem is the
+truth".
+Change: specify a recursive watch on `tasks/` (or a watch on `tasks/` for new
+directories plus per-task subscription), a startup reconciliation scan of all
+`diffs/` against a persisted high-water mark, and a periodic rescan. Until
+then the completion loop must be labeled best-effort, not automatic.
+
+**B4 — Stored XSS in the dashboard via poke text; the admin token sits in the
+URL it would steal.**
+Poke text is arbitrary agent-supplied content up to 8 KB, and the dashboard
+renders a "text preview" of every poke. The design (plain HTML+JS, no
+framework, no build step) never specifies escaping. If poke text is injected
+with `innerHTML`, any agent — or any prompt-injected agent — can plant
+`<script>` / `<img onerror>` that executes in the operator's browser session,
+where the admin token lives in the URL (`?k=`). That is stored XSS leading
+directly to admin-token theft and a live feed of all poke text.
+Change: render poke text with `textContent` only, never `innerHTML`; add a
+Content-Security-Policy that forbids inline scripts; move the admin token out
+of the URL (header or `HttpOnly` cookie) or at minimum specify escaping +
+CSP as mandatory, with a test that posts a poke containing markup and proves
+it renders inert.
+
+**B5 — Path traversal via the agent name into mesh-data file paths.**
+Agent names arrive from the URL query (`?agent=`) and are used to build
+`pokes/<agent>.jsonl` and `status/<agent>` paths. The design specifies no
+validation or sanitization of the name anywhere — no allowlist, no rejection
+of `.` segments or `/`. `agent=../../…` writes outside `mesh-data` in a
+process that runs as root. Contrast the Go side, which sanitizes poster names
+with `nameSan = [^A-Za-z0-9._-]`. The design's anti-goal ("spoofable
+identity") is about tokens, but the filesystem trust boundary is the name.
+Change: enforce a strict name allowlist at identity parsing, before any
+filesystem use (e.g. `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`, reject `.`/`..`
+segments), and reject anything else as anonymous. Add a test with
+`agent=../x` proving no write escapes `mesh-data/`.
+
+**B6 — Query-param identity is never reconciled with the deployed bearerAuth
+gate.**
+The design's registration URLs carry `?agent=<name>&t=<tok>` and no
+`Authorization` header and no `?key=`. Deployed `bearerAuth` (lines 781-799)
+rejects with 401 when `BOTLINK_MCP_AUTH=on` unless the request carries the
+bearer token as a header or as `?key=`. The design never states the deployed
+auth mode, so if auth is on in production, every harness registration in the
+design 401s before any tool runs and the entire identity scheme is dead on
+arrival. If auth is off, the finding is moot — but the design must say so,
+because step 0 ports the auth-mode system back in without stating which mode
+production runs.
+Change: state the deployed `BOTLINK_MCP_AUTH`/`BOTLINK_ADMIN_AUTH` mode in
+the design; prove the registration URLs pass `bearerAuth` in that mode; if
+auth is on, registrations must also carry the bearer — and then the design
+must threat-model the single shared bearer token sitting in every harness URL,
+config file, shell history entry, and proxy log alongside the per-agent
+tokens.
+
+## MAJOR
+
+**M1 — agy wake path is unverified and has no loop guard; the design ships
+it as working.**
+The design admits the agy Stop output schema is "verify at build". Verified
+now: agy `Stop` answers `{"decision":"continue","reason":...}` — a different
+verb from Claude's `block` — only `Stop` reaches the model, agy documents no
+loop guard, and the hook handler timeout defaults to 30 s (bounding any
+long-poll `wait_s` in the hook). A same-script-for-both-harnesses approach
+cannot emit the right verb per harness without branching the design does not
+specify. An agy hook that answers `continue` on every Stop with unread pokes
+loops without a guard, burning model turns.
+Change: pin the schema now (`continue`+reason for agy, `block`+reason for
+Claude); implement per-conversation consecutive-block counting and let the
+third through (the pattern the reference implementation uses); cap the hook
+long-poll below the 30 s handler timeout; state which `hooks.json` scope
+ships (global `~/.gemini/config/hooks.json` vs per-project
+`.agents/hooks.json`).
+
+**M2 — `poke_wait` has no specified server-side wait mechanism, and its 240 s
+cap exceeds what MCP clients tolerate.**
+The server is stateless per request (`sessionIdGenerator: undefined`,
+`enableJsonResponse: true`, deployed lines 818-821): a fresh `McpServer` per
+POST, no in-memory pub/sub. The design never says how a held `poke_wait`
+learns a poke arrived — sleep-poll the jsonl at what interval? — so wake
+latency for the flagship waiting primitive is unspecified. The 240 s cap is
+above typical client tool-call timeouts; when the client kills the call it
+surfaces as a tool error, which the model may read as "poke system broken"
+rather than "nothing yet". The design defers this to "document per-harness
+timeout config".
+Change: specify the wait implementation (poll interval, max held connections,
+behavior on client disconnect), default `poke_wait` to ≤55 s, and define the
+contract that a client-side timeout surfaces as "no poke yet", never as an
+error.
+
+**M3 — Read means consumed: no ack, no re-delivery.**
+`poke_inbox` marks pokes read on fetch. A session that reads the inbox and
+then dies, compacts, or simply never acts has consumed the pokes; they never
+re-surface. The design calls the inbox write "the guarantee", but the
+guarantee ends at first read. Combined with B1, a Claude session that is
+block-woken, reads the inbox, and then hits the 8-continuation cap loses the
+pokes without acting on them.
+Change: add ack semantics — mark read only via an explicit `poke_ack`, or
+re-surface unacked pokes at the next SessionStart — and say so in the
+delivery-state model.
+
+**M4 — No locking anywhere in a stateless, concurrent server.**
+Every request builds a fresh server instance, and all shared state is files:
+`pokes/<agent>.jsonl` append + trim-to-200 (read-modify-write),
+`task-links.json` written by concurrent `task_create_for` calls,
+`agents.json` rewritten when `last_seen` updates "on every authenticated
+call". Two concurrent `poke_send`s to the same agent can lose a poke to a
+trim race; two concurrent `task_create_for`s can lose a link; concurrent
+`last_seen` rewrites can corrupt or roll back the registry. The design
+specifies no lock, no atomic rename, no single-writer queue.
+Change: specify one mechanism (file lock, atomic append + separate trim
+pass, or a single-writer queue in the long-lived process) and keep
+`last_seen` out of `agents.json` (per-agent file) so a read-heavy path does
+not rewrite the registry on every call.
+
+**M5 — Pokes are an unthrottled injection channel into other agents'
+context.**
+Any identified agent may poke any agent with 8 KB of arbitrary text; there is
+no allowlist of who may poke whom, no rate limit, no per-sender quota. A
+compromised or prompt-injected agent can flood 200 pokes and evict a victim's
+legitimate inbox (trim is the only bound), or inject instructions into the
+orchestrator's context delivered as a Stop-block reason — the highest-priority
+context the model sees. The design's anti-goal covers spoofed identity, not
+abuse by a legitimately identified agent.
+Change: per-sender rate limit and per-sender inbox quota; an allowlist for
+pokes to `human`/`system` targets at minimum; cap the Stop-block reason to a
+short summary ("Poke from X: <first ~200 chars> — call poke_inbox") instead
+of full poke text.
+
+**M6 — Completion-poke poster identity is spoofable, and completion pokes
+have no dedup.**
+`acceptPatch` takes the poster name from `?name=` — self-asserted, only
+character-sanitized (`nameSan`, Go line 792); anyone holding the task link
+can post a diff named as any registered agent. The design routes `poke_reply`
+on the completion poke to "the registered poster", so a spoofed name
+redirects the creator's reply to the wrong agent. Retry-suffixed names
+(`<name>-<4hex>`, Go lines 816-817, same-second collisions) never match a
+registered agent, so those replies dead-end. Separately, every `.patch` file
+produces one poke: a bot iterating (post, review, re-post ×3) spams the
+creator three times.
+Change: mark the poster as unverified in the poke text unless the poster
+authenticated as that agent; strip a trailing `-[0-9a-f]{4}` retry suffix
+before matching; coalesce completion pokes per task (one unread completion
+poke per task, updated in place).
+
+**M7 — Cross-VPS completion detection is incidental, and two hubs would
+double-poke.**
+`syncDown` runs on demand only, from `loadTask` paths (Go lines 208, 404);
+there is no periodic sync and no ticker. A diff posted to the other VPS's Go
+instance reaches the MCP host only when something reads that task on the MCP
+host afterwards — no designed trigger exists. The design pins neither the
+topology (exactly one MCP hub?) nor an idempotency key: if MCP ever runs on
+both VPSes, both watchers fire on their local copies and the creator gets
+two identical completion pokes. The non-goal "no cross-VPS poke sync" does
+not answer this; the poke is created per host, not synced.
+Change: pin exactly one MCP hub in the design; put a dedup key (task-id +
+diff filename) on completion pokes; and either add a designed pull trigger
+for cross-VPS diffs or state explicitly that diffs posted to the other VPS
+are not detected until a task read pulls them down.
+
+**M8 — Model compliance is convention-only, with no escalation.**
+Nothing forces `poke_inbox` at session start; the mechanism is a CLAUDE.md /
+AGENTS.md snippet and `/orchestrate` skill notes, across three different
+models. A model may ignore the Stop-block reason, ignore SessionStart
+context, or read the inbox and never act — and the design reports "woken via
+hook" when all that happened is a hook fired. There is no escalation for a
+poke never read (no re-poke, no operator alert, no stale state beyond the
+WebUI showing it).
+Change: define delivery states honestly (hook fired / inbox read / unknown
+action — never "woken" for the first two), and add an escalation: a poke
+unread after N minutes surfaces as stale in the WebUI and, for
+`task_create_for` delegations, notifies the creator.
+
+**M9 — `agents.json` is hand-edited, live-read, and has no atomicity or
+validation.**
+The registry is read live per request, so a partial write (editor crash,
+truncate-then-write) or a typo breaks identity for every agent at once. The
+design does not say whether a parse failure fails open (everyone anonymous;
+poke tools vanish) or fails closed (500s), requires no atomic
+write-to-temp-plus-rename, no schema validation, and no last-good fallback.
+Change: require atomic writes, validate on load, keep the last-good registry
+in memory on parse failure, and log loudly (plus a WebUI warning) instead of
+silently degrading.
+
+**M10 — Capability tokens live in URLs everywhere, with no log, rotation, or
+Referer story.**
+MCP registration URLs carry `?agent=&t=` (stored in shell history,
+`.claude.json`, hook configs); hook scripts curl `/mesh/poll?agent=&t=`; the
+admin dashboard uses `?k=` in the browser (history + Referer leakage to any
+external link from the dashboard). The URL-only constraint forces this, but
+the design never names proxy access-log redaction for query strings, token
+rotation, or a Referer policy. One leaked admin token exposes the live feed
+of all poke text (see M12).
+Change: document query-string redaction at the reverse proxy, a token
+rotation procedure, and a `Referer-Policy: no-referrer` + no-external-links
+rule for the dashboard.
+
+**M11 — Two live sessions sharing one agent name both act on the same
+delegation.**
+Identity is per name, not per session, and the design explicitly allows one
+name per harness binary. Two sessions under one name both get woken, both
+call `poke_inbox`, and both may execute the delegated task — there is no
+claim or lease. `poke_inbox` marking read does not prevent the race: both
+can fetch before either marks.
+Change: either enforce one name per live session (bind name to
+`last_seen`/session and refuse a second live binding) or add claim
+semantics to delegation pokes (first reader claims, others see "claimed by
+…").
+
+**M12 — The dashboard exposes full poke text to anyone holding the admin
+token. (Axis 8: yes, by design.)**
+The mesh dashboard shows a live feed of pokes with text preview plus the
+who-talks-to-whom graph, to anyone holding the single shared admin token —
+the same token that gates the botlink index, passed as `?k=` in a URL. Poke
+text can contain task content, diff discussion, or credentials an agent
+pasted. The design never states this exposure explicitly, never scopes the
+dashboard per agent, and never specifies the auth check for each mesh route
+(constant-time compare? is the HTML page itself gated, or only `/mesh/events`?).
+Change: specify the auth check for every mesh route, use constant-time
+comparison, state the exposure in the design, and consider a per-agent
+dashboard view (an agent sees only its own pokes) with the full feed
+restricted to the operator's separate credential.
+
+## MINOR
+
+**m1 — OpenCode session targeting is unspecified.** One agent name covers a
+whole harness binary, but a steer must pick one session. With several
+OpenCode sessions running, which one receives the poke? And the plugin only
+polls while OpenCode runs at all. Change: define session selection (most
+recent? named session? all sessions?) or require one name per session.
+
+**m2 — Hook long-poll `wait_s` is unbounded.** Claude hook timeouts and
+agy's 30 s handler timeout bound the poll, but the design sets no per-harness
+cap on `wait_s`. A hook killed by timeout fails the wake silently. Change:
+cap `wait_s` per harness below its hook timeout (agy ≤ 25 s).
+
+**m3 — The dashboard has no specified bootstrap endpoint.** The design gives
+`/mesh/poll` (per-agent) and `/mesh/events` (SSE) but no route for the
+dashboard's initial roster/history snapshot — SSE replay or a REST endpoint
+is implied, not specified. The live feed also has no pagination or cap.
+Change: specify the snapshot route and a feed cap.
+
+**m4 — `/mesh` routes vs the catch-all proxy.** Deployed `dist/server.js`
+proxies everything except `/mcp` and `/healthz` to the Go service
+(lines 847-863). New `/mesh`, `/mesh/poll`, `/mesh/events` routes must be
+registered before that catch-all or they 404 via Go. The design never
+mentions route ordering. Change: specify registration order and cover it in
+the smoke script (a `GET /mesh/poll` that reaches Go fails the smoke).
+
+**m5 — `poke_status` is unverified self-report.** Free text shown in the
+WebUI next to the agent, with no verification and no staleness rule.
+Change: timestamp it and grey it out after the 15 min liveness window.
+
+**m6 — Step 0 scope is unverifiable from the snapshot.** Deployed
+`repomix-index.js` is not in the snapshot, so drift in the snapshot-index
+code cannot be assessed; step 0 may be larger than the design states.
+Change: include it in the step 0 inventory or state that it was checked and
+matches.
+
+**m7 — "Nothing expires" plus trim-to-200 silently drops pokes.** An agent
+that never checks in accumulates 200 pokes and then loses older ones with no
+dead-letter or overflow notice. Change: log/flag overflow in the WebUI.
+
+**m8 — Human-creator default is noisy.** Every CLI-created task defaults to
+creator `human`, so the human inbox accumulates one completion poke per diff
+on every task, with no digest. Change: coalesce per task (see M6) or digest
+daily.
+
+**m9 — Route naming indirection is a footgun.** Operator-owned route paths
+(`BOTLINK_MCP_MESH_PATH`) mean the dashboard can be renamed or re-homed
+without touching code — but hook scripts, plugin configs, and the smoke
+script all hardcode the paths they were shipped with, so a rename silently
+breaks every hook. Change: either pin the paths or ship the hook configs
+from the same env at deploy time.
+
+## What holds up (one line each)
+
+- Per-identity `tools/list` filtering works: the server builds a fresh
+  `McpServer` per request, so anonymous callers can genuinely never see
+  `poke_*` tools.
+- `last_seen` liveness holds up provided the server stamps it on receipt
+  (client clock never involved) — the design should say so.
+- The Go side of filenames is sound: `O_EXCL` plus retry suffix prevents
+  overwrites, and `nameSan` prevents slashes in poster names.
+- OpenCode steer is a real wake path for idle sessions (`session.synthetic`,
+  `delivery:"steer"`) — the only one of the three harnesses that has it.
+- The inbox-write-first ordering is right: a poke is stored before any wake
+  attempt, so a failed wake loses nothing that a later read cannot recover.
+
+## Not verified in this review
+
+- Whether `BOTLINK_MCP_AUTH` is on in production (cannot check the deployed
+  env from here) — B6 is conditional on it.
+- Live hook behavior (no running harness here); hook claims rest on public
+  docs, cited above.
+- Whether the reverse proxy logs query strings (deployment detail absent from
+  the snapshot).
+- OpenCode plugin session-targeting behavior beyond the steer API docs.
