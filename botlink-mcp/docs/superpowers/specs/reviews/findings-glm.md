# Adversarial review 1 — GLM-5.3 fork (2026-12-08)

Verdict: 2 blockers, 5 majors. All accepted as real; folded into design rev 3.

## Blockers

**B1 — Completion loop loses pokes across every restart.** fs.watch only fires
while alive; every deploy restarts the service; diffs also arrive by rclone sync
(renamed into place). No startup reconciliation; per-file watch storms → duplicate
pokes; Linux fs.watch non-recursive (per-task-dir watches mandatory).
→ Fix: persist seen-patch set in task-links.json; on startup reconcile diffs/
against it and emit pokes for unseen; emit exactly once per filename.

**B2 — Pokes are a cross-agent prompt-injection channel; web chats get sender
identity.** Design allows web chats to register ?agent=&t=; kind web is then an
identified caller, and poke_send is identified-only → a web chat (or compromised
agent) can inject arbitrary text into Claude/agy/opencode contexts that hooks
instruct the model to act on. Delivery table restricted web *recipients*, not
*senders*.
→ Fix: kind web may not poke_send (at most toward human); completion pokes
delivered in an explicit untrusted-data wrapper; hook reason strings carry
sender+summary only — full text fetched via poke_inbox (tool-result framing).

## Majors

**M1 — Claude Stop-hook semantics overpromised.** Stop fires at turn boundaries,
not mid-turn; a long-poll in the hook adds wait_s to every idle turn; unread pokes
+ block → stop/block/burn-tokens loop; settings-level hooks are machine-global →
two idle sessions share one inbox and can both block on the same poke.
→ Fix: hook does instant cache check (resident poller, wait_s≈0 in hook path);
cap consecutive blocks (escalate to non-blocking context); claim-on-read so a poke
is consumed by exactly one session; delivery wording: "surfaces at the next turn
boundary".

**M2 — Inbox JSONL read-flag rewrites race appends (stateless per-request
handlers).** Concurrent poke_inbox (rewrite) and poke_send (append) → appended
poke silently destroyed; two inbox calls destroy each other's flags; trim race.
→ Fix: per-agent serialized write queue (promise chain) or append-only reads
file so appends are never rewritten; trim never drops unread items.

**M3 — Poster name is unauthenticated attacker-controlled data, and the design
routes replies to it.** Anyone with the task URL can POST diffs?name=<anything>;
storePatch truncates to 40 chars and appends -<4hex> on collision (breaks
<timestamp>-<name> parsing); harvest_prs writes pr<N>-<author> patches (harvest
spam fires completion pokes).
→ Fix: poster name is opaque untrusted data, never auto-routed; parse collision
suffix; pr* patches labeled as harvest, not completion.

**M4 — Step 0 has no regression proof.** No tests in repo; smoke set only in
README history; dist features (auth modes, admin-token-as-arg, ROUND_GUIDANCE)
are what web chats depend on.
→ Fix: record golden request/response transcripts per tool against the live
dist; replay against the reconciled build on a scratch port; require identical
tool outputs before any poke code lands.

**M5 — Two multi-device promises quietly false.** (a) OpenCode idle wake: context
hook fires only before model dispatch; steer with resume:false waits for next
run — an idle opencode is woken by its next user interaction, not the mesh.
(b) task_create_for(repo=…) resolves the path on the HUB (botlink resolves -repo
locally) — a home-PC agent's local path cannot be snapshotted.
→ Fix: state both limits in tool descriptions and delivery reports; remote local
code delegation out of scope for rev 3 (say so).

**M6 — Two botlink boxes, no single-hub rule.** botlink runs on old + new VPS,
diffs sync both ways; mesh on both → double pokes + divergent task-links.
→ Fix: one sentence — the mesh runs on exactly one box; remote hook configs name
their hub explicitly.

**M7 — Mark-read-on-read destroys pokes on interrupt.** poke_inbox marks read
before the agent acts; interrupt/crash between read and act = poke consumed
forever.
→ Fix: read only on explicit ack — poke_inbox returns without marking;
poke_ack(ids) marks read. UI delivery states: stored → woken → acked.

## Held up (one line each)
Liveness/clock skew (hub-side timestamps only); SSE scale and /mesh route
ordering (must register routes before the catch-all proxy); token-in-URL matches
botlink's existing posture (document rotation); agents.json read-per-request
(wrap parse failure → degrade to anonymous LOUDLY, not silently).

## Residual risk
M1/M5 hinge on documented-but-unverified hook behaviors; if agy's Stop hook
cannot inject a reason, agy wake-up degrades to session-start convention (UI must
show it).
