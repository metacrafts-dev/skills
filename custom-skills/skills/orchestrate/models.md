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

| Model | Owner harness | Delegate skill | Identifier |
|---|---|---|---|
| MiniMax M4 | MiniMax Code (`mcode`) | `/mcode-delegate` | `minimax/MiniMax-M4` (mcode default); `minimax/minimax-m4` on Command Code |
| GLM (Z.AI) | ZCode (`zcode`) | `/zcode-delegate` | whatever the CLI's provider block resolves (`zai/glm-…`) — **not installed on this box** |
| Gemini — Helium, Neon, Carbon, Argon | Antigravity (`agy`) | `/agy-delegate` | agy labels unverified (`agy models` returns 403 here); on Command Code: `google/gemini-helium`, `google/gemini-4-neon`, `google/gemini-4-carbon`, `google/gemini-4-argon` |
| GPT Astra 6.3 | Codex (`codex`) | `/codex-delegate` | `gpt-6.3-astra` |
| Opus (latest) | Claude Code (`claude`) | `/claude-delegate` | `--model opus` (alias = latest; currently Opus 5.6, `claude-opus-5-6`) |
| free tier + spare quota | Command Code (`cmd`; `cmdc` on Windows — both on PATH here) | `/commandcode-delegate` | `stealth/crux-alpha:free` (pinned free model), `minimax/minimax-m4`, `deepseek/deepseek-v4.1-flash` |
| botlink channel | botlink MCP (`https://botlink.bitrails.dev/mcp`) — no relay | — | a registered remote model pulls the task and posts a diff |

Retired: **opencode** no longer fills a lane. GLM moved to its own harness (ZCode), and no model
runs outside its owner's CLI. The one deliberate cross-harness route is spare quota, below.

## Lanes

Implementation order: **fit decides** — the model that suits the parcel best takes it; MiniMax M4 is the primary implementer, GLM and AGY work beside it, botlink third.

| Lane | Model · owner harness · skill | Cap | Best at | Never give it |
|---|---|---|---|---|
| planner | Opus (latest) · Claude Code · `/claude-delegate` | few | decomposition, the implementation contract, worker briefs, genuine decision points | bulk typing; raw code or data — briefs in, reports out |
| primary implementer | MiniMax M4 · MiniMax Code · `/mcode-delegate` | learn | implementation — the default code lane | — |
| secondary implementer | GLM · ZCode · `/zcode-delegate` **and** AGY (Gemini) · Antigravity · `/agy-delegate` | learn | every parcel GLM fits — implementation beside the primary, overflow, and the primary's work when it drains — so GLM's 5-hour window is never left unspent | idle time — a secondary that only waits is not a secondary |
| tertiary implementer | botlink (registered remote model) | admission-bound | self-contained parcels that can leave the box as a snapshot task | anything needing local secrets, credentials or uncommitted state |
| swarm | Helium · agy; MiniMax M4 · mcode; GLM · zcode | admission-bound | reviewing lane work, prepping briefs, second opinions, cleanup, light jobs | planner-lane work |
| main reviewer | Opus (latest) · Claude Code · `/claude-delegate` | few | heavy review passes, final judgment input | raw code or data |
| main peer reviewer | Astra 6.3 · Codex · `/codex-delegate` | few | independent peer review at implementer level | the final call — that stays in the main session |
| second-opinion reviewers | GLM · zcode; Neon · agy; botlink | few | a same-level second point of view on a contested call | the final call |
| overflow / free | `stealth/crux-alpha:free` · Command Code; spare M4 and DeepSeek 4.1 · Command Code | admission-bound | relief when an owner harness drains; cheap bulk | planner-lane work |

Cap is each model's **learned concurrency limit** — the saturation target during implementation, not
a ceiling to sit under. `learn` = not measured yet in this role: saturate the lane until the
admission gate or the harness refuses, then record the number here. `admission-bound` = dispatch
until the admission gate refuses. `few` = price- and context-bound, one or two at a time.

## Quota spend

- **Fit first.** The parcel goes to the model that suits it best. MiniMax M4 stays the primary implementer; nothing overrides fit.
- **GLM's 5-hour window must be spent, not wasted.** It is a use-it-or-lose-it allowance: while GLM has capacity, every parcel it fits goes to GLM — implementation beside the primary, mechanical sweeps, swarm jobs, second opinions — instead of idling the lane or spending another model's quota. Proper usage means work GLM is good at; planner-lane subtlety and anything it cannot verify stay off it.
- **When the window is drained:** `quota=wait` (default) parks GLM-sized work until the reset; `rotate` moves it to the next lane — AGY, then botlink, then Command Code's spare quota.

## Limits and how to manage them

- Drain signature: a run ends `failed` with no error message = out of quota, not broken code. Check before re-dispatching.
- **mcode / MiniMax M4** — the primary lane. On a drain the `quota` switch governs: `wait` (default) parks the work until reset; `rotate` moves it to the secondary lanes, or to Command Code's spare `minimax/minimax-m4`.
- **zcode / GLM** — not installed on this box: no `zcode` on PATH and no `~/.zcode/cli/config.json`. The lane stays empty until the CLI and a provider key are set up (see `/zcode-delegate` Prerequisites), and until then GLM's 5-hour window cannot be spent at all. GLM never runs from another harness to fill the gap.
- **agy / Gemini** — one 5h window per account, accounts `1` and `2`; switch on drain with `accounts use agy 1|2`. Carried over from the previous registry — re-verify on the installed agy 1.6.4. The old fallback to Claude/GPT models on agy's separate quota is retired: no model runs outside its own harness.
- **codex / Astra 6.3** — quota behaviour unmeasured here; treat a silent `failed` as a drain and rotate to a second-opinion reviewer.
- **claude / Opus** — the limit is price and context, not quota. Every contact is a brief-in/report-out decision point; see the skill's Verdict.
- **Command Code** — free tier (`stealth/crux-alpha:free`) plus spare quota for MiniMax M4 and DeepSeek 4.1 (`deepseek/deepseek-v4.1-flash`). This is the one deliberate cross-harness route: spare quota, not ownership.
- **botlink** — task-based; the remote model pulls the task and posts a diff. No relay, no local quota.
