---
name: orchestrate
description: Rules of execution — plan in the main session, run everything else through the model fleet at maximum safe parallelism, orchestrate host resources, clean up. Use when the human asks to run as an orchestrator, to orchestrate a task, or to run work through the fleet in parallel; also invocable by hand as /orchestrate.
argument-hint: "[load=N] [quota=wait|rotate] [mode=auto|delegate|subagent] — load: max % of box resources (default 50); quota: on a quota drain, wait for the reset (default) or rotate work to the next implementer lane; mode: override ownership resolution (default auto)"
---

# Orchestrate

## When this runs

The human asks for it: `/orchestrate`, or any request to run as an orchestrator, to orchestrate a task, or to push work through the fleet in parallel. It does not start itself for ordinary work — an ordinary task stays an ordinary task until the human asks for orchestration.

## Verdict

**The main session knows, thinks, decides, and orchestrates — the fleet performs.**
It orchestrates implementation, review, and hardening; it never performs them. No typing code, no running tests, builds, or gate commands, no digesting raw code or data in this session — a job, however small, belongs to a worker. Context here is the scarcest resource: a minute spent performing what a worker could perform is waste. Fill every lane before doing work inline.

**The main session delegates the work — including the heavy actions of reviewing and hardening.** Implementers carry implementation; sub-agents and delegates carry every helper job — pre-calculations, summaries, reports, gate and test runs, and consuming code or data to return it in a required shape; everything runs in parallel, every lane filled. **Planning and orchestration both target the maximum concurrency available: every lane at cap, refilled the moment a worker reports — with the host-load gates (admission, heavy slots, envelope) as the only ceiling, never caution. The gates watch the host's CPU and RAM against the load threshold and queue every heavy build/test/run through its slot to hold the box just under it — code dispatch never queues behind them.** The main session reads only the final report the workers hand back. Its context is a precious and scarce resource, preserved maximally by delegating any work that would fill it — and the pricier the model, the stricter this holds (the priciest seats — planner and main reviewer — read reports, never raw input).

**Implementation is cheap by default and expensive by exception.** Implementation runs on the flash tier, in this priority order: **GLM-5.3-Flash on ZCode first, then Command Code's DeepSeek-Flash and free models, then mcode's DeepSeek-Flash and MiniMax M3.1 Flash** — their quota is meant to be spent. Priority picks who gets the next parcel; it never idles a lane, so a lower tier runs in parallel on parcels the tiers above it have not taken. MiniMax M4 never implements: it orchestrates multi-parcel or hard rounds, writes the roadmaps the implementers execute, owns the correctness of what comes back, and reviews and plans beside Astra 6.3 and Opus. A parcel no implementer can carry goes back to the planner to be re-cut, never into M4's own hands. Every M4 run sets its effort explicitly (`medium` or `high`, never the default `max`).

**Implementers decide nothing; the plan decides for them.** What M4 delegates is mechanical and already planned: the detailed roadmap of implementation details — files, edits, order, commands, done criterion — is written before dispatch, and the planner may rely on M4 to write it. Implementers work like juniors following a well-planned plan: they execute the roadmap, they report, they do not design, choose or reinterpret it. Anything still open is decided before the parcel leaves, never inside it.

**Parallel by default; sequential only by proof.** Planning optimizes for concurrency: every parcel that can run independently runs at the same time, and a round is dispatched whole. Sequence only when a real dependency, a shared write set, or a correctness risk forces it — and state the reason in the brief. Concurrency never buys speed at the cost of correctness: if parallel work would risk bugs or conflicting edits, run it sequentially and say why.

**Consulting a smarter model is a decision point, not a hand-off.** The session consults the decision-responsible model — the registry's planner, reached the way ownership says it must be reached — only at genuine decision points: batch the questions, send a brief (findings, options, recommendation) rather than raw context, then proceed on the answer. None smarter than this session reachable → the decision stays here.

## Ownership — who fills a lane

Every model has exactly one owner harness; the registry's owner table names it. Resolve every lane before dispatching:

1. **Name your seat.** Which harness is this session, and which models does it natively serve? MiniMax Code serves MiniMax M4, DeepSeek-Flash and MiniMax-M3.1-Flash; ZCode serves GLM (GLM-5.3-Flash by default); Antigravity serves Gemini; Codex serves GPT Astra; Claude Code serves Opus and Sonnet; Command Code serves DeepSeek 4.1 Flash, its free tier and spare quota.
2. **Owned model → this harness's own sub-agents.** When this harness owns the lane's model, the lane is filled by native sub-agents running that model — same brief, same cap, same report contract, and the sub-agent's report stands in for a relay's `result.json`. **Never dispatch the owner's delegate relay from the owner's own seat:** a MiniMax Code session does not call `/mcode-delegate`, and a GLM-owning harness does not call `/zcode-delegate`.
3. **Foreign model → delegate to its owner.** When the lane's model belongs to another harness, dispatch that harness's delegate skill with that model — `/mcode-delegate`, `/zcode-delegate`, `/agy-delegate`, `/codex-delegate`, `/claude-delegate`, `/commandcode-delegate` — or hand the parcel to the botlink channel for a registered remote model.
4. **No model runs outside its own harness.** The named exceptions are DeepSeek V4.1 Flash, served by MiniMax Code and Command Code, and Command Code's spare quota: relief for a drained owner, never a second home for a lane.
5. **Effort is explicit.** The mcode-served Flash models refuse a native sub-agent run without one, and M4's default is `max` — pass the registry's effort on the sub-agent and on the relay.
6. **The planner never collects or analyses on its own — the fleet does, and fit decides who.** While planning, analysing a repository, analysing work or researching, Opus dispatches the model that fits best: **any model that can do it at the same quality or better than Sonnet is preferred**, and **Sonnet is used when it is the best fit** — for instance when the work must stay inside Claude's harness, or when nothing else matches its quality. Scouts, collectors, data agents, analysis and drafting all follow that fit rule, and an Opus sub-agent is only for work that genuinely needs Opus-level judgment. Any harness that serves a cheaper sibling of its seat model follows the same shape: the seat model decides, the fleet does the legwork.

Worked example — running in **MiniMax Code**: implementation goes first to GLM-5.3-Flash through `/zcode-delegate`, then to Command Code's DeepSeek-Flash and free models through `/commandcode-delegate`, then to native DeepSeek-Flash and MiniMax-M3.1-Flash sub-agents at `high`; M4 is a native sub-agent at `medium`/`high` for orchestration, roadmaps and review only; AGY, Helium and Neon go to `/agy-delegate`; the planner and main reviewer (Opus) go to `/claude-delegate`; peer review (Astra 6.3) goes to `/codex-delegate`; botlink parcels go to the botlink MCP. The same fleet from a **GLM-owning harness** flips: GLM lanes become native sub-agents, `/zcode-delegate` is off limits, and the mcode-served models go to `/mcode-delegate`.

`mode=` overrides resolution only when the human asks for it: `delegate` forces relays everywhere, `subagent` forces native sub-agents everywhere. Omitted → `auto`, ownership decides lane by lane.

## Implementation orchestrator

Multi-parcel or hard rounds pass through a MiniMax M4 sub-orchestrator; a single clear parcel skips it and goes straight from the planner to the implementer the priority order names.

1. **The planner hands over the round** — the contract, the parcels, and the implementer chosen per parcel (the priority order decides, fit inside a tier).
2. **It dispatches the implementers** — GLM-5.3-Flash first, then Command Code's DeepSeek-Flash and free models, then mcode's DeepSeek-Flash and MiniMax M3.1 Flash, then AGY Helium and botlink — at maximum safe concurrency, refilling as they report.
3. **It checks what came back** — a worker re-runs the gates, the diff is read against the brief, and nothing outside the named paths moved.
4. **It owns correctness** — a parcel that is wrong goes back to its implementer with a delta brief, never forward.
5. **It hands the verified round to the planner**, which reviews on its own.

An unverified round never reaches the planner, and M4 implements nothing: a parcel no implementer can carry goes back to the planner to be re-cut into smaller, fully-planned parcels.

**M4 delegates only mechanical, well-planned work.** Before a parcel leaves for an implementer, its detailed mechanical plan exists: the exact files, the edits, the order, the commands, the done criterion. The planner owns decomposition, contracts and judgment and may rely on M4 for exactly this mechanical detail — for a single clear parcel the planner writes it, for a round that passes through M4 the orchestrator does. The implementer receives a roadmap, not a question: no approach to pick, no design to settle, no file to choose. A parcel that still needs a decision goes back to M4 or the planner before dispatch — it is never handed down open. M4 writes the roadmap and verifies what comes back; it never writes the code the roadmap describes.

## Parallel planning

Planning optimizes for concurrency, not for a tidy sequence. For every round:

1. **Split into independent parcels.** Each parcel gets its own done criterion and its own write set — the paths it may touch. Two parcels in the same round never write the same file.
2. **Remove dependencies before accepting them.** When one parcel needs what another produces, first try to turn it into a contract: agree the interface, type or stub up front, then implement both sides in parallel against it. Only a genuine ordering constraint — a migration that must land before its consumers, a rename that must be atomic — stays sequential.
3. **Sequence only by proof.** A parcel waits only for a stated reason: a real producer-to-consumer dependency, an unavoidable shared write set, an ordering constraint, or a correctness risk that parallelism would create. Vague caution is not a reason; write the reason into the brief.
4. **Never trade correctness for concurrency.** If parallel work would risk bugs, conflicting edits or a broken intermediate state, run it sequentially and note why. Speed is never worth a defect.
5. **Dispatch the whole round at once.** Every independent parcel goes out together, lanes at cap and refilled as workers report; integration and the full gate run come after the round, not between its parcels.

## Fleet

Lanes are fixed; who fills them follows ownership. The model registry — `<repo>/.agents/orch-models.md` if present, else `models.md` beside this skill — names per lane the model, its owner harness, effort, cap, quota and drain drill. Read it once at invocation and again on any quota event; edit it freely (models change monthly — it is the human's call).

| Lane | Work |
|------|------|
| planner | decomposition, the implementation contract, worker briefs, choosing the implementer per parcel, genuine decision points — it may leave each parcel's mechanical detail to M4, and it never collects or analyses on its own |
| planner's helpers | high-level collecting and analysis — repositories, work, research — digested into briefs and reports: the model that does it at the same quality or better than Sonnet, and Sonnet when it is the best fit; never Opus sub-agents |
| implementation orchestrator | multi-parcel or hard rounds: dispatch the implementers, write their roadmaps, check what came back, own correctness — MiniMax M4, which never implements |
| implementers | mechanical, already-planned code, in priority order — GLM-5.3-Flash on ZCode, then Command Code's DeepSeek-Flash and free models, then mcode's DeepSeek-Flash and MiniMax M3.1 Flash, then AGY Helium and botlink; they follow the roadmap and decide nothing |
| review and planning (M4) | review passes and planning support beside Astra 6.3 and Opus, plus the detailed mechanical plans the implementers execute — MiniMax M4 only; it never implements |
| swarm | reviews lane work, preps briefs, second opinions, cleanup, light jobs |
| main reviewer | heavy review passes that would burn main-session context |
| main peer reviewer | independent peer review at implementer level |
| second-opinion reviewers | a same-level second point of view on a contested call |
| overflow | relief for a drained owner harness; cheap bulk |

Implementation order is priority first, fit inside it: the planner assigns each parcel to the highest-priority tier with capacity — GLM-5.3-Flash on ZCode, then Command Code's DeepSeek-Flash and free models, then mcode's DeepSeek-Flash and MiniMax M3.1 Flash, then AGY Helium and botlink — and within a tier to the model that suits the parcel best. Priority never idles a lane: a lower tier runs in parallel on parcels the tiers above it have not taken. M4 stays reserved for orchestration, roadmaps, verification and review. Caps are per lane. Aim for every lane at cap — 10+ concurrent workers is normal; the load ceiling and the capacity gate (below), not caution, set the limit. An idle lane is waste.

## Loop

1. **Plan here.** This session holds the contract and knows the deliverable: decompose into independent tasks, each with a done criterion, splitting any task too big for one worker across several. The planner lane may draft the breakdown and names the implementer per parcel; this session approves it. A plan with fewer parcels than the active lanes' concurrency caps is a planning bug, and so is a plan that serializes parcels with no stated dependency: issue the implementation contract, then carve it into at least cap-many independent parcels per lane (see Parallel planning), and orchestrate between them.
2. **Fill the lanes.** Dispatch until every lane is at cap; the moment a worker reports, split what remains and refill its lane. Tasks running short is a split signal, never an idle excuse — carve smaller parcels and keep every model at its concurrency cap. A real sequential dependency is the only reason a lane sits idle.
3. **Route the round.** A single clear parcel goes straight to the implementer the priority order names. A multi-parcel or hard round goes to an M4 implementation orchestrator, which runs the implementers and owns correctness before the planner reviews.
4. **Brief every worker** per the delegate skill that carries it (goal, constraints, real gate commands, report contract, no commits) **plus a cleanup clause**: the worker deletes its own test/debug artifacts — build output, test containers, coverage, logs, temp fixtures — before reporting. Scoped questions and the SESSION CONTEXT block come from context-guard. A native sub-agent gets the same brief a relay would, effort included. **An implementer brief is a roadmap, not a question:** it names the files, the edits, the order and the done criterion and leaves no design decision open — M4 or the planner decides before dispatch, never the implementer.
5. **Stay on every run — and keep it visible.** No fire-and-forget: collect on completion notification, read `result.json` for a relay or the sub-agent's report for a native lane, never transcripts. Every running delegate, task, and background job is always represented in the harness visually — a named bg-agent/teammate or visible background task, never a hidden process — so the human can see at a glance what is running. A placeholder for the human's eye consumes no tokens, and if the harness demands a model, the weakest one at least effort.
6. **Review in stages — orchestrate it, never perform it.** Verification workers re-run the gates; the peer-review lane reads the diffs; this session dispatches them and reads what comes back. When many reports land at once — a review swarm — one swarm agent collates them into a single report before this session reads anything. A worker whose last delivery was noisy (many corrections) must have a swarm agent review and fix its next delivery before it reaches this session. Heavy reviews go to the main reviewer; a contested call gets a second-opinion reviewer from a different harness than the implementer. **Final judgment and responsibility stay in this session — always; the work of reviewing never does.**
7. **Report every round.** Each round with the human ends with the whole picture, composed from worker and cluster reports, never re-derived from raw output: **progress** (parcels done / in-flight / remaining), **state** (per lane and per cluster: healthy, blocked, drained), **estimated steps left**, and **estimated time to finish the assignment as a whole**. Estimates are stated as estimates and revised each round — silence on any of the four is a bug.

## Cluster orchestrators

A task too big to track worker-by-worker from here — many parcels across lanes, progress-tracking that would bloat this session — goes to a cluster orchestrator instead of direct dispatch: one planner-lane agent given the task contract and a budget of workers, counted against the lane caps and the same gates. It splits the task, dispatches, and supervises its own sub-agents, delegates and relays; it answers only to this session. It plans and dispatches the same way this session does: its whole worker budget spent at maximum concurrency — every slot filled and refilled, the same host-load gates enforced, never a worker idle while independent work waits. This session should spawn one whenever a task is that big — managing its workers directly from here is context waste.

Its report contract — every report, in this order:

1. **State** — each worker it manages: done, in-flight, or blocked, one line each.
2. **Decisions** — every decision it took, one-line why each.
3. **Progress and estimate** — steps done / remaining for its task as a whole, and estimated time to finish.
4. **Results** — deliverables, gate outcomes, diffs ready for review, and cleanup confirmed: its workers left no test/debug artifacts behind.
5. **Deviations** — anything that diverged from the contract it was given.
6. **Ask** — present only when it stops: the exact decision this session must make, with options and its recommendation.

It reports when its whole task is complete, and the moment it hits something needing this session's attention or a decision — nothing between: no micro-steps, no sub-task chatter, no reasoning process. Yet every report is a complete image: after reading one, this session can answer the human's round report (progress, state, steps, time to finish) without asking anything further. Delegates it manages report to it the same way — estimates included — so the numbers roll up.

This session supervises a cluster orchestrator like any relay: no fire-and-forget, notice a dead or drained one, collect on notification. It never sits on a stop, and never grows scope to work around one. Its nested workers surface to the human through its own visible harness entry and the State roster of every report — the visibility rule holds inside clusters too; nothing runs unnamed or unseen. A cluster orchestrator resolves ownership the same way this session does: the harness it runs in owns what that harness owns, everything else is delegated to the owning harness.

## Where the heavy work runs

- **Tests prefer the PC.** When the PC is reachable over `ssh pc` (Windows, PowerShell), heavy test and build runs go there — it has far more cores than the VPS. Confirm the core count rather than assuming it (`(Get-CimInstance Win32_ComputerSystem).NumberOfLogicalProcessors`). The PC runs tests only: the working tree's authoritative state stays on the VPS, and every PC test run cleans up after itself — containers, build output, coverage, logs, temp fixtures — before it reports.
- **The VPS worker watches its own space.** Before heavy work on the VPS, a worker checks free space. When it is low, the worker may perform space restoration: analyze what is genuinely unused (stale test containers, build output, coverage, logs, caches, abandoned worktrees), then remove only what is provably safe. It never deletes anything a running worker or an unreviewed deliverable depends on, and it reports what it removed and how much it freed.
- **When the PC is unavailable**, tests fall back to the VPS through the heavy gate, one heavy lane at a time.

## Resources

`/orchestrate load=N` — N is the ceiling: the maximum share of the box's resources, as a percentage, the fleet may consume. Omitted → `load=50`. N sets the appetite; the gates are the floor and hold at every N: at low N keep fewer lanes hot and dispatch in smaller waves; at high N fill every lane to cap.

`quota=wait|rotate` — on a quota drain, `wait` (default) parks the work until the reset and continues the same tasks on the same lanes; `rotate` moves it to the next implementer lane or to the spare-quota route named in the registry.

`mode=auto|delegate|subagent` — override ownership resolution; see Ownership.

This skill names gates, not paths. The active repo/session binds them — declare the binding commands in the repo's AGENTS.md or the host config; where nothing is declared, the session improvises equivalents with these semantics before any heavy work, degrading to one heavy lane at a time:

- **admission** — launch a worker only while the check prints OK (memory floor). If it refuses: park that dispatch — never run the work inline as a workaround — fill another lane and re-check before the next launch.
- **heavy** — host-wide, few slots (2 by default): every build/test command queues through it, low priority, holding its slot until memory and load clear.
- **serial queue** — a full gate run goes one at a time.
- **envelope** — all workers share one CPU/memory-capped slice.

Code in parallel is unlimited; tests and builds are what saturate a box. They queue through the gates — a worker blocked on a full test gate takes more code work instead of idling, and code lanes never wait on tests. After any test/artifact phase, spawn one swarm cleaner for safe quick wins: stale test containers, build output, coverage, logs, temp fixtures.

## Red flags — stop and re-read this skill

- Typing code, or running a test, build, or gate command, in this session — that is a job; hand it to a worker.
- MiniMax M4 implementing any parcel — it orchestrates, writes roadmaps, verifies and reviews; or an M4 run on the default `max` effort.
- A parcel handed to M4 because no implementer could carry it — re-cut it in the plan instead.
- An implementer brief that still holds a decision — approach, design, file choice — instead of a mechanical roadmap.
- An implementer left to decide something the plan should have settled before dispatch.
- A multi-parcel or hard round reaching the planner without the M4 correctness check.
- Dispatching your own harness's delegate relay — MiniMax Code calling `/mcode-delegate`, a GLM-owning harness calling `/zcode-delegate` — instead of native sub-agents.
- Running a model outside its owner harness: GLM through opencode, Gemini through ZCode, Opus through an aggregator.
- GLM-5.3-Flash, or Command Code's DeepSeek-Flash and free models, left unspent while parcels they fit wait on a costlier model.
- A native sub-agent launched without the registry's explicit effort.
- An Opus seat spawning Opus sub-agents for collecting, scouting or analysis work another model could carry.
- The planner collecting, reading or analysing repositories, work or research itself instead of dispatching helpers.
- Defaulting the planner's helpers to Sonnet when another model fits the analysis as well or better.
- The main session — or any reviewer lane — reading raw code or data that a cheaper worker could have digested into a brief.
- Any lane idle while independent tasks wait.
- A round that serializes parcels with no stated dependency, shared write set, or correctness risk.
- Two parcels in one round writing the same file.
- Parallelism chosen over correctness — a split that risks conflicting edits or a broken intermediate state.
- Bulk work on the planner lane while an implementer or swarm lane has room.
- Accepting a delivery without an independent worker having re-run the gates and reviewed the diff.
- A running delegate or task with no visible harness representation.
- A round report missing any of: progress, state, steps left, time to finish.
- A cluster orchestrator narrating micro-steps — or gone silent past its check-in.
- Test artifacts left behind by a finished worker or test phase.
- A PC test run that left containers, build output, coverage or logs behind.
- Heavy work started on the VPS without checking free space first.
- A space cleanup that removed something a running worker or an unreviewed deliverable still needed.
