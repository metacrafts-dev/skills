# Model registry

Who fills the orchestrate lanes — as of 2026-12. Volatile by design — models, caps, quotas and
drain drills change; edit this file, never the skill. Loaded once at `/orchestrate`
invocation and re-read on any quota event. A repo-local `orch-models.md` at the repo root
replaces this file wholesale for that repo.

## The one rule: every model runs in its own harness

Each model has exactly one **owner harness** — the CLI that natively serves it. Work for a model
goes to that harness and to nothing else:

- **This harness owns the lane's model** → the lane is filled by *this harness's own sub-agents*
  running that model. Never dispatch the owner's delegate relay from the owner's own seat.
- **Another harness owns it** → delegate to that harness (`/…-delegate`) and run the model there.
- **The planner never collects or analyses on its own — the fleet does, and fit decides who.** While
  planning, analysing a repository, analysing work or researching, Opus dispatches the model that
  fits best: **any model that can do it at the same quality or better than Sonnet is preferred**,
  and **Sonnet is used when it is the best fit** — for instance when the work must stay inside
  Claude's harness, or when nothing else matches its quality. An Opus sub-agent is only for genuine
  Opus-level judgment.

One exception, because the model has no harness of its own: **DeepSeek V4.1 Flash is served by two
harnesses** — MiniMax Code (`minimax/DeepSeek-Flash`) and Command Code
(`deepseek/deepseek-v4.1-flash`). Run it as a native sub-agent wherever the running harness serves
it; from any other seat use `/mcode-delegate` or `/commandcode-delegate`.

| Model | Owner harness | Delegate skill | Identifier |
|---|---|---|---|
| MiniMax M4 | MiniMax Code (`mcode`) | `/mcode-delegate` | `minimax/MiniMax-M4` (mcode default); `minimax/minimax-m4` on Command Code |
| DeepSeek V4.1 Flash | served by MiniMax Code **and** Command Code | `/mcode-delegate`, `/commandcode-delegate` | `minimax/DeepSeek-Flash` (mcode, name DeepSeek-Flash-1214); `deepseek/deepseek-v4.1-flash` (Command Code default) |
| MiniMax M3.1 Flash | MiniMax Code (`mcode`) | `/mcode-delegate` | `minimax/MiniMax-M3.1-Flash` |
| GLM (Z.AI) | ZCode (`zcode`) | `/zcode-delegate` | default `account:zai-individual-coding-plan/GLM-5.3-Flash`; main model `…/GLM-5.3`; both at reasoning `high`, tuned per task — installed, signed in, verified |
| Gemini — Helium, Neon, Carbon, Hydrogen (agy) · Argon (Command Code) | Antigravity (`agy`) | `/agy-delegate` | agy: `gemini-helium-{low,medium,high,xhigh}`, `gemini-4-neon-*`, `gemini-4-carbon-*`, `gemini-4-hydrogen-*` — verified 2026-12-31, and every `agy` call needs `proxy_to_pc` first; on Command Code: `google/gemini-helium`, `google/gemini-4-neon`, `google/gemini-4-carbon`, `google/gemini-4-argon` |
| GPT Astra 6.3 | Codex (`codex`) | `/codex-delegate` | `gpt-6.3-astra` |
| Opus (latest) | Claude Code (`claude`) | `/claude-delegate` | `--model opus` (alias = latest; currently Opus 5.6, `claude-opus-5-6`) |
| Sonnet (latest) | Claude Code (`claude`) | `/claude-delegate` | `--model sonnet` (alias = latest) — the Claude seat's own model for gathering and analysis, used when it is the best fit |
| free tier + spare quota | Command Code (`cmd`; `cmdc` on Windows — both on PATH here) | `/commandcode-delegate` | `stealth/crux-alpha:free` (pinned free implementer), `stealth/glyph-cluster:free`, `recursive/flint-v1.1:free`, `reflection/beam-contributor:free`, `minimax/minimax-m4`, `deepseek/deepseek-v4.1-flash` |
| botlink channel | botlink MCP (`https://botlink.bitrails.dev/mcp`) — no relay | — | a registered remote model pulls the task and posts a diff |

Retired: **opencode** no longer fills a lane. GLM moved to its own harness (ZCode), and no model
runs outside its owner's CLI. The deliberate cross-harness routes are DeepSeek (served by two
harnesses) and Command Code's spare quota.

### Effort is set explicitly, never left on the default

- **DeepSeek V4.1 Flash — `high`.** Both mcode-served Flash models refuse a native sub-agent run
  without an explicit effort, so pass it on the sub-agent and on the relay (`--effort high`).
- **MiniMax M3.1 Flash — `high`**, same reason.
- **GLM — `high`, then tuned to the task.** `GLM-5.3-Flash` (the default model) and `GLM-5.3` both run
  at `high`; raise or lower it per parcel by complexity, and never leave it unset.
- **MiniMax M4 — lowered on purpose.** mcode's default for M4 is `max`; everyday M4 work sets
  `medium` or `high` explicitly, hard work `high`, and no run leaves the default max.

## Lanes

**Priority first, fit inside it, per parcel.** Rounds are planned for parallel execution: independent parcels with disjoint write sets go out together, and only a stated dependency or correctness risk sequences them. The planner assigns each parcel to the highest-priority implementer tier with capacity and, inside a tier, to the model that suits it best — that instruction is part of the planner's brief. Implementation order:
**GLM-5.3-Flash on ZCode first, then Command Code's DeepSeek-Flash and free models, then mcode's DeepSeek-Flash and MiniMax M3.1 Flash**, with AGY Helium and botlink behind them. Priority never idles a lane: a lower tier runs in parallel on parcels the tiers above it have not taken. MiniMax M4 never implements — it orchestrates, writes the roadmaps, verifies, and reviews beside Astra 6.3 and Opus.

| Lane | Model · owner harness · skill | Cap | Best at | Never give it |
|---|---|---|---|---|
| planner | Opus (latest) · Claude Code · `/claude-delegate` | few | decomposition into independent parcels, the implementation contract, worker briefs, choosing the implementer per parcel, genuine decision points; it may leave each parcel's mechanical detail to MiniMax M4, and it never collects or analyses on its own | bulk typing; raw code or data — briefs in, reports out; doing its own collecting or analysis |
| planner's helpers | fit decides: whichever model does the analysis at the same quality or better than Sonnet — Helium · agy, DeepSeek V4.1 Flash, GLM · zcode, MiniMax M3.1 Flash, the free model — and Sonnet (latest) · Claude Code · `/claude-delegate` with `--model sonnet` when it is the best fit | learn | high-level collecting and analysis for the planner and the main reviewer — repositories, work, research — digested into briefs and reports, so Opus never touches raw input | Opus-level judgment; the final call |
| implementation orchestrator | MiniMax M4 · MiniMax Code · `/mcode-delegate` · effort `medium`/`high`, never `max` | few | multi-parcel or hard rounds: dispatch the implementers, write each parcel's mechanical roadmap so implementers decide nothing, check what came back, own correctness before the planner sees it | implementation of any parcel — M4 orchestrates, plans, verifies and reviews; it never writes the code |
| implementer tier 1 (GLM) | GLM-5.3-Flash · ZCode · `/zcode-delegate` · effort `high` | learn | the first choice for every parcel it fits — mechanical code from a finished roadmap, plus overflow, swarm jobs and second opinions — so its 5-hour window is never left unspent | idle time — a primary that only waits is not a primary |
| implementer tier 2 (Command Code) | DeepSeek-Flash `deepseek/deepseek-v4.1-flash` and the free models — `stealth/crux-alpha:free` pinned, plus `stealth/glyph-cluster:free`, `recursive/flint-v1.1:free`, `reflection/beam-contributor:free` · Command Code · `/commandcode-delegate` | learn / admission-bound | the next parcels after GLM: mechanical, fully-planned work — repetitive edits, bug fixes, tests, multi-file loops; they decide nothing | long-horizon agentic work, tricky debugging loops where they get stuck, or any parcel still holding an open decision |
| implementer tier 3 (mcode) | DeepSeek-Flash `minimax/DeepSeek-Flash` and MiniMax M3.1 Flash `minimax/MiniMax-M3.1-Flash` · MiniMax Code · native sub-agent, else `/mcode-delegate` · effort `high` | learn | the same mechanical, fully-planned work once the tiers above are saturated or drained | subtle decomposition or open decisions |
| implementer (AGY) | Helium · Antigravity · `/agy-delegate` | learn | fast high-volume implementation and parallel sub-agent work behind the three tiers | planner-lane subtlety |
| implementer (botlink) | a registered remote model over the botlink MCP | admission-bound | self-contained parcels that can leave the box as a snapshot task | anything needing local secrets, credentials or uncommitted state |
| review and planning (M4) | MiniMax M4 · MiniMax Code · `/mcode-delegate` · effort `medium`/`high`, never `max` | few | review passes and planning support beside Astra 6.3 and Opus — the capacity M4 no longer spends on implementation — plus writing the detailed mechanical plan the implementers execute | implementation parcels; raw code or data dumps |
| swarm | Helium · agy; DeepSeek V4.1 Flash · native/cmd; GLM · zcode | admission-bound | reviewing lane work, prepping briefs, second opinions, cleanup, light jobs | planner-lane work |
| main reviewer | Opus (latest) · Claude Code · `/claude-delegate` | few | heavy review passes, final judgment input | raw code or data |
| main peer reviewer | Astra 6.3 · Codex · `/codex-delegate` | few | independent peer review at implementer level | the final call — that stays in the main session |
| second-opinion reviewers | GLM · zcode; Neon · agy; MiniMax M4 · mcode; botlink | few | a same-level second point of view on a contested call | the final call |
| overflow | spare M4 and DeepSeek 4.1 quota · Command Code | admission-bound | relief when an owner harness drains — spare M4 quota for orchestration and review only, never implementation | planner-lane work |

Cap is each model's **learned concurrency limit** — the saturation target during implementation, not
a ceiling to sit under. `learn` = not measured yet in this role: saturate the lane until the
admission gate or the harness refuses, then record the number here. `admission-bound` = dispatch
until the admission gate refuses. `few` = price- and context-bound, one or two at a time.

### Mechanical plans — implementers decide nothing

What M4 hands an implementer is mechanical and already planned. The planner may rely on **MiniMax M4** to write each parcel's detailed mechanical plan — the roadmap of implementation details: files, edits, order, commands, done criterion — so the implementer models never have to decide. They work like juniors following a well-planned plan: they execute it, they report, they do not design, choose or reinterpret it. A parcel that still holds an open decision goes back to M4, or to the planner, before dispatch. M4 writes the roadmap and verifies what comes back; it never executes the roadmap itself — a parcel no implementer can carry goes back to the planner to be re-cut.

## Hosts

- **PC (Windows over Tailscale, `ssh pc`, PowerShell)** — the preferred host for heavy test and build runs; it has far more cores than the VPS (verify with `(Get-CimInstance Win32_ComputerSystem).NumberOfLogicalProcessors`; the human's figure is 48 threads). Tests only: the authoritative working tree stays on the VPS, and every PC run cleans its containers, build output, coverage, logs and temp fixtures before reporting.
- **VPS** — code dispatch and the gates. A worker checks free space before heavy work and, when it is low, may run space restoration: analyze what is unused, then remove only what is provably safe, reporting what it freed. It never deletes what a running worker or an unreviewed deliverable depends on.

## Quota spend

- **Priority first, fit inside it.** The planner assigns each parcel to the highest-priority tier with capacity and, inside a tier, to the implementer that suits it best.
- **The flash tier carries implementation, and its quota is meant to be spent — GLM-5.3-Flash first, then Command Code's DeepSeek-Flash and free models, then mcode's DeepSeek-Flash and MiniMax M3.1 Flash.** GLM's 5-hour window is a use-it-or-lose-it allowance: while it has capacity, every parcel it fits goes to GLM instead of idling the lane or spending another model's quota. DeepSeek runs roughly 220 tok/s against M4's ~80 and cuts token consumption by about 50–70% when paired with a stronger planner (the human's measurement — a rule of thumb, not a benchmark); the Command Code route carries DeepSeek and the free models before mcode's own DeepSeek-Flash and M3.1 Flash lanes are touched.
- **MiniMax M4 is reserved for review and planning.** It orchestrates multi-parcel or hard rounds, writes the mechanical roadmaps the implementers execute, owns the correctness of what comes back, and reviews beside Astra 6.3 and Opus. It implements nothing: a parcel no implementer can carry goes back to the planner to be re-cut. Every M4 run sets effort explicitly — `medium` or `high`, never the default `max`.
- **When a window is drained:** `quota=wait` (default) parks that lane's work until the reset; `rotate` moves it to the next implementer, then botlink, then Command Code's spare quota.

## Limits and how to manage them

- Drain signature: a run ends `failed` with no error message = out of quota, not broken code. Check before re-dispatching.
- **mcode / MiniMax M4** — reserved for orchestration, mechanical planning and review; never an implementer. On a drain, `rotate` sends orchestration and review work to Command Code's spare `minimax/minimax-m4`, and implementation work to the next implementer tier.
- **mcode / DeepSeek-Flash and MiniMax-M3.1-Flash** — both refuse a native sub-agent run without an explicit effort; `high` is pinned. `mcode exec --model minimax/DeepSeek-Flash` and a native sub-agent on the same model were both verified on this box. Whether mcode's DeepSeek-Flash-1214 is the same weights as Command Code's `deepseek-v4.1-flash` is unverified.
- **zcode / GLM** — installed and verified on this box: the official Node CLI (built from `zai-org/ZCode` source, v4.2.0, agent CLI 0.18.4 on Node 24.14.0) is on PATH at `/usr/local/bin/zcode`, signed in to the Z.AI individual coding plan. **Model policy: the default is `account:zai-individual-coding-plan/GLM-5.3-Flash`; `…/GLM-5.3` is the main model for heavier reasoning; both run at reasoning `high`, and the effort is raised or lowered per parcel by task complexity.** The selection lives in `defaultModelSelection` in `~/.zcode/v2/provider_config.json` (TUI: `/model <provider/model>`, then `/effort <level>`), and a per-parcel effort change is made there before dispatch. An unsupported model/level pair silently resolves to the account default, so after any selection change confirm the resolved model in the startup log (`bootstrap.app.startup.runtime_config.completed` → `context.model`) before dispatching, and check the run's rollout under `~/.zcode/cli/rollout/` when in doubt. A headless prompt and a `/zcode-delegate` relay run both completed here; the relay resolves the CLI from PATH, so no `--zcode-path` is needed. Re-verified 2026-12-31: a headless run resolved to `account:zai-individual-coding-plan` / `GLM-5.3-Flash`. GLM still never runs from another harness.
- **agy / Gemini** — **every `agy` command needs the PC proxy first:** in the same shell run `source ~/.bashrc.d/02-dev-utils.sh && proxy_to_pc` (it exports SOCKS5 `127.0.0.1:1088`; non-interactive shells do not load `.bashrc.d`). Without it `agy models` fails with `403 Eligibility check failed` — an egress block, not a broken CLI. The `/agy-delegate` relay spawns `agy` with `process.env`, so export the proxy before dispatching. Verified 2026-12-31: `gemini-helium-{low,medium,high,xhigh}`, `gemini-4-neon-*`, `gemini-4-carbon-*`, `gemini-4-hydrogen-*`, `gemini-pro-orchestrator{,-neon}`. One 5h window per account, accounts `1` and `2`; switch on drain with `accounts use agy 1|2`. The old fallback to Claude/GPT models on agy's separate quota is retired — agy lists `claude-opus-5-5` and `claude-sonnet-5-5`, but no model runs outside its own harness.
- **codex / Astra 6.3** — quota behaviour unmeasured here; treat a silent `failed` as a drain and rotate to a second-opinion reviewer.
- **claude / Opus** — the limit is price and context, not quota. Every contact is a brief-in/report-out decision point; see the skill's Verdict. **Sonnet is the same harness's workhorse:** whenever Opus needs work done — collecting, reading, analysing, drafting — it dispatches Sonnet sub-agents, and reserves an Opus sub-agent for genuine Opus-level judgment.
- **Command Code** — free implementer `stealth/crux-alpha:free`, DeepSeek 4.1 (the CLI's default model), and spare MiniMax M4 quota. The one deliberate cross-harness route for quota, alongside DeepSeek's two-harness route. Verified live 2026-12-31: `cmd --list-models` returns 119 models including `deepseek/deepseek-v4.1-flash` (default), `minimax/minimax-m4`, `minimax/minimax-m3.1-flash`, the four `:free` models and the `google/gemini-*` labels.
- **botlink** — task-based; the remote model pulls the task and posts a diff. No relay, no local quota.
