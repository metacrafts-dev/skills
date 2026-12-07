# Model registry

Who fills the orchestrate lanes — as of 2026-12. Volatile by design — models, caps, quotas and
drain drills change; edit this file, never the skill. Loaded once at `/orchestrate`
invocation and re-read on any quota event. A repo-local `orch-models.md` at the repo root
replaces this file wholesale for that repo.

## What models, what role

| Lane | Model | Cap | Best at | Never give it |
|---|---|---|---|---|
| smart | `zai/glm-5.3` · `/opencode-delegate` | 4 | decomposition, research, subtle logic, hard detail, worker briefs | bulk typing |
| flash | `zai/glm-5.3-flash` · `/opencode-delegate` | 7 | implementation where reliability matters, mechanical sweeps, bulk work — the default code lane | subtle decomposition |
| swarm | Gemini 4 Hydrogen (`gemini-4-hydrogen-medium`) · `/agy-delegate` | admission-bound — dispatch until the admission gate refuses | reviewing lane work, prepping briefs, second opinions, cleanup, light jobs | smart-lane work — the weakest model |
| web | Gemini Neon (MCP) · Meta Spark (HTTP link) — only via botlink-mcp `create_task`; the human relays the link | human-relay: about 1 to 2 at a time, bounded by the human's attention | hard reasoning and second implementations on a snapshot; work that needs a smarter model than the fleet | anything needing the live repo, secrets, tests or builds |
| reviewer and decision maker | `opus` · harness-dependent channel: bg-agent or delegate relay | few | heavy review passes, genuine decision points | raw code or data — briefs in, reports out |

Cap is each model's **learned concurrency limit** — the saturation target during implementation, not a ceiling to sit under. These are stress-tested values: re-test from time to time and edit here as quotas, accounts and the box change.

## Limits and how to manage them

- Drain signature: a run ends `failed` with no error message = out of quota, not broken code. Check before re-dispatching.
- zai account — shared by smart + flash, one 5h window; four concurrent lanes can drain it by halfway, so spend it on hard work. On a drain the `quota` switch governs. `wait` (default) parks the work till reset, then continues the same tasks on the same lanes — partial work survives in worktrees. `rotate` re-routes only Flash-sized remainders to the swarm lane; smart-lane work holds for the reset.
- agy — one 5h window per account; accounts are named `1` and `2`. Switch on drain: `accounts use agy 1` (or `2`). Both drained → the swarm lane waits for the first reset. Model ids from `agy models`: gemini-4-hydrogen-low|medium|high|xhigh; the swarm default is medium, use high for second-opinion reviews.
- agy headless: always dispatch with `--dangerously-skip-permissions` (user-approved 2026-12-05); without it headless agy auto-denies every shell command and file write. Run it only inside a worktree or scratch dir. agy must run through the PC proxy: call `proxy_to_pc` (defined in `~/.bashrc.d/02-dev-utils.sh`; it exports HTTP(S)_PROXY/ALL_PROXY=socks5://127.0.0.1:1088) in the same shell first, e.g. `bash -c 'source ~/.bashrc.d/02-dev-utils.sh && proxy_to_pc && <relay command>'`. Headless shells do not load bashrc, so a relay without it skips the proxy. The proxy also catches localhost: briefs that curl 127.0.0.1 need `NO_PROXY=127.0.0.1,localhost`.
- opus — the limit is price and context, not quota. Every contact is a brief-in/report-out decision point; see the skill's Verdict.
- 2026-11-28: zai returned 429 code 1302 "Rate limit reached for requests" at relay start with 6 relays (4 smart + 2 flash) running; the relay exits at once without retrying. Relaunch after a minute; treat about 6 concurrent zai relays as the practical ceiling until re-tested.

## Web lane (botlink)

- Dispatch: call the botlink-mcp `create_task` with source_session (this session's name), root_dir, description, model_hint (neon or spark). GitHub export is on by default: Neon reads the public repo tree through its GitHub import, and Spark uses the link and HTTP API.
- Tell the human the link (and the GitHub repo for Neon) to paste into the model's web chat.
- Supervise: run the wait command the tool returns as ONE visible background job (one curl long-poll, up to 4 h; re-issue only on a 408). Never a short re-poll loop — a 90 s curl loop is the anti-pattern; the background job notifies the session when it exits. Progress shows on https://botlink.bitrails.dev/panel.
- Neon's limit: about 40 MCP calls per chat turn. It works in rounds and the human replies "continue" between rounds. A task is stalled only when no progress event has arrived for over 1 hour.
- On completion: get_diffs → review like any untrusted delegate diff (apply in a worktree, run the gates through the heavy wrapper) → pickup_task, which also deletes the GitHub repo.
- Give the human the full task link (`/t/<id>/<token>/`), never a `/panel/t/` address. Running Neon and Spark together: one task per model. Both keys are off by default; toggle on vpslw with `botlink-keys` (if the access key is on, the MCP registration needs it). Full playbook: https://botlink.bitrails.dev/help.
- Models send edits, never hand-written diffs. botlink builds the git diff from the draft overlay. See botlink/LIFECYCLE.md in the skills repo.
