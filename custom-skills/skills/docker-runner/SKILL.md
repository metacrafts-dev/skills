---
name: docker-runner
description: Builds and tests run in scoped, ephemeral Docker containers on the owner's PC (Docker Desktop over ssh) or on the VPS — shared NuGet/pnpm/pip/Go caches, cold builds, auto-purged scratch, plus a store tool to point at, measure and clear that storage. Use when any build, test or gate must run off this machine, when run or run-bos misbehave, or when a host's Docker needs care (engine dead, disk cap, compaction). Never run anything bare in WSL.
---

# docker-runner — scoped, ephemeral runs on the PC or the VPS

Every build or test that must not run on this machine's own toolchain goes into a throwaway
container: `docker run --rm`, one command, on the owner's PC (Docker Desktop, over Tailscale,
`ssh pc`) or on the VPS's own docker (`--host vps`). Why and what moved where: read
[`DESIGN.md`](DESIGN.md) once before changing anything here. The skill was `pc-docker` and the
scripts `pc-run` / `pc-run-bos` until 2026-12-31; on 2026-12-31 it also became lane-generic
(one runner, `--lane <name>`) and its names lost the `pc`/`bos` host prefixes (see **Names**).

## Report missing toolchains to the user — standing order

Before you rely on a run, check that every language/toolchain it needs is actually
installed: in the runner image or in the lane's tools volume (`dr-<lane>-tools`, legacy
`pctools` / `pctoolsbos`). If one is missing, or
would have to be downloaded during the run, **stop and tell the user in the chat, up
front and prominently** — name what is missing, what it would cost on the host's
metered link, and what installing it involves. Never work around it silently: no `apt-get`,
`pip install`, `go install`, corepack or `GOTOOLCHAIN` auto-download inside a run, and
never report a run that failed for a missing toolchain as a code failure.

Known gaps (checked 2026-12-31) — report them, don't paper over them:

- **Python packages**: the image has `python3` but no `pip`/`uv`/`poetry`, so a run
  cannot install Python dependencies at all. `dr-cache-pip` is mounted but empty.
- **Go**: no Go toolchain in the image or the tools volumes. `dr-cache-go` is mounted at
  `/root/go/pkg/mod` but unused; adding Go also needs `GOTOOLCHAIN=local`, or it
  fetches toolchains on demand.
- **Playwright system packages**: browsers are cached (`dr-cache-playwright`), but
  `--with-deps` / `install-deps` still re-downloads the apt packages on every run.
- **apt**: no apt cache volume, so any `apt-get` inside a run re-downloads its lists.
- **VPS gate tools**: both toolchain volumes are provisioned on the VPS (2026-12-31,
  `tools-setup`), but `/bos/tools` (`dotnet-ef`, `heavy`, `squawk`) are project artifacts copied
  from the PC volume, not downloads — re-copy them if the PC's change.

## The commands

```bash
# one runner, lanes are names: zooland (default; base origin/main, 45 min), bos (base origin/dev, 90 min)
D=/root/.cache/tmp/bos-delegate/docker-runner
$D/run [--host pc|vps] [--lane zooland|bos|<name>] <worktree> <log-name> '<command>'
# run-bos is only the old name for `run --lane bos` — it adds nothing
$D/run-bos [--host pc|vps] <worktree> <log-name> '<command>'
# storage on demand — only docker objects on the chosen host, never C: on the PC:
$D/store [--host pc|vps] where | measure | clear <targets> [--dry-run] [--yes] | migrate [--dry-run] [--yes] [--drop-legacy]
# toolchain volumes on a host that lacks them — idempotent, ~0.9 GB once for both known lanes:
$D/tools-setup [--host pc|vps] [--lane <name>] [--dry-run]
```

`--host` defaults to `pc`; `DR_HOST=vps` does the same. `--lane` defaults to `zooland`;
`DR_LANE` does the same. An unknown lane name is accepted: it gets its own checkout, bare repo
and tools volume with the generic defaults (base `origin/main`, 45 min, tools at `/tools`) and
says so on stderr. `DR_ALONE=1` (`PC_ALONE=1`) holds back other runs of a lane that has the
alone lock (bos); `DR_LOG=<file>` (`PC_LOG=<file>`) brings the whole log back. On the VPS the
runner uses the local daemon and `--network host` (see VPS notes). `store clear` and
`store migrate` refuse while a run is active.

Two guards run before anything is bundled. **Bundle size**: a tree whose untracked,
non-ignored files exceed 1 GB is refused (`DR_MAX_UNTRACKED_MB` raises it) — an unignored stray
worktree copy would otherwise be streamed whole (business-os carried a 13.7 GB one on 2026-12-31).
**Sweep**: the Testcontainers sibling sweep is on for the PC and **off for the VPS** (`DR_SWEEP=1`
forces it): the VPS is a shared live host, and a label-wide sweep there deletes another party's
running `org.testcontainers` container.

Source of truth for `run`, `run-bos`, `store`, `tools-setup`, `migrate.sh` and `Dockerfile`: this folder
(`custom-skills/skills/docker-runner/`). After editing them, copy to
`/root/.cache/tmp/bos-delegate/docker-runner/` (the runtime dir the orchestrators reference)
and keep the two copies identical. The old paths `.../pc/pc-run` and `.../pc/pc-run-bos` are
symlinks into it, so in-flight briefs keep working.

## Names

Generic everywhere, legacy as a fallback — nothing was copied and nothing breaks:

- **Volumes**: `dr-<lane>-work`, `dr-<lane>-git`, `dr-<lane>-tools`, plus the shared
  `dr-cache-nuget`, `dr-cache-pnpm`, `dr-cache-pnpm-meta`, `dr-cache-pip`, `dr-cache-go`,
  `dr-cache-playwright`, `dr-locks`. A host that has the old `pc*`/`bos*` volume and not the new name keeps using the
  old one; `store where` prints which name is in use, and `store migrate` copies old → new
  (needs free space and no active run; `--drop-legacy` removes the old volume afterwards).
- **Image**: `docker-runner:latest`, falling back to `pc-runner` where that tag is missing. Both
  hosts were retagged on 2026-12-31 (same image id, no download).
- **Summary line**: `run exit <code>`, followed by the legacy `pc exit <code>` so in-flight
  briefs keep working (`DR_LEGACY=0` prints only the new line).
- **Env vars**: `DR_ALONE` / `DR_LOG` / `DR_HOST` / `DR_LANE` / `DR_SWEEP` /
  `DR_MAX_UNTRACKED_MB`; the old `PC_ALONE` and `PC_LOG` still work.
- **Paths**: `run-bos` and the symlinks `pc-run`, `pc-run-bos`, `pc-run-win` and
  `.../bos-delegate/pc` stay, so old briefs keep resolving.

## What a run may touch

A run can only write: its own container scratch (purged at exit — cold builds),
the checkout under the lane's work volume, and the logs. Nothing touches C: on the PC — the
git bundle streams over ssh stdin into the repo volumes. Caches and tools are
shared volumes — the scripts refuse commands that `rm`, `sudo`, or `docker
prune` them, or that touch another tree's checkout (the run's own `/z/<tree>`
is the only carve-out). Testcontainers siblings are reaped after every run once all other
runs have ended (`TESTCONTAINERS_RYUK_DISABLED=true` is set, so the sweep is
the janitor; it also deletes streamed bundles older than 12 h).

Volumes (all inside the host's docker data disk — never bind-mount C: for
build IO, its file share is 5–10× slower): `dr-<lane>-work` sources+logs,
`dr-<lane>-git` bare repos + `refs/sent` (incremental bundles), `dr-cache-nuget`,
`dr-cache-pnpm` (pnpm store), `dr-cache-pnpm-meta` (pnpm metadata cache, `/root/.cache/pnpm`),
`dr-cache-pip`, `dr-cache-go` (Go module cache, `/root/go/pkg/mod`),
`dr-cache-playwright` (browsers, `PLAYWRIGHT_BROWSERS_PATH=/ms-playwright`, browser GC off so one
run never deletes another's version),
`dr-<lane>-tools` (ro), `dr-locks` (6 slots). `store where` prints the same table with the
legacy name, the name actually in use, mount paths and presence; `store measure` adds sizes
and free space.

## Invariants

- Never bare WSL, never a persistent container: a run is `docker run --rm`, one
  command, container dies with its scratch.
- Metered internet on the PC: Docker Desktop **auto-update is off** — update it
  manually only on an unmetered connection. Images are pulled deliberately;
  the runner image is rebuilt only when its Dockerfile changes.
- **No GUI caps exist on the WSL2 backend** (the "disk image size"/"memory"
  sliders are Hyper-V-backend only): the VM memory cap is in
  `%USERPROFILE%\.wslconfig` (`memory=16GB`, `swap=8GB`, plus
  `autoMemoryReclaim=gradual`): a runaway test storm OOMs containers inside
  the 16 GB VM instead of drowning Windows.
- **Disk growth plateaus, no per-run pruning.** On the PC the live data disk is
  `%LOCALAPPDATA%\Docker\wsl\disk\docker_data.vhdx` (the GUI's "disk image
  location" points there). Per-run scratch ratchets it up only until the
  first reuse: freed ext4 blocks serve the next run, so it grows to a
  watermark (~steady + peak concurrent scratch) and hovers (~25 GB).
  Build cache auto-GCs at 20 GB; `--rm` kills scratch; sweeps reap leaks.
  If a freak event bloats it anyway: `store measure`, clear the specific thing, then
  `wsl --shutdown` + `diskpart compact vdisk` on that file.
  A `vm-data\DockerDesktop.raw` appearing near ~476 GB would be the
  docker-vmm engine's disk (a dead pre-sized sparse ghost from the aborted
  first-run engine) — delete it, the WSL backend does not use it.
- SDK bumps do NOT rebuild the image: update the lane's tools volume with `tools-setup`
  (or the old `pc-tools-setup.sh` pattern inside a tools-mounted container).

## VPS notes

- The VPS host resolver is Tailscale's (`100.100.100.100`), which the docker bridge cannot
  reach, so bridge containers have **no DNS** there. Runs therefore use `--network host`
  (plus `--add-host host.docker.internal:127.0.0.1` for Testcontainers siblings). Build the
  image the same way: `docker build --network host -t docker-runner - < Dockerfile`.
- The runner image is built on the VPS; the toolchain volumes are provisioned there with
  `tools-setup --host vps` (one download, the second lane is a copy of the first).
  `/bos/tools` was copied from the PC volume (24 MB over Tailscale) because it is not downloadable.
- Verified on the VPS on 2026-12-31: a zooland scoped web gate (`pnpm install --frozen-lockfile` +
  `node scripts/test-affected.mjs --base origin/main`, 52 tests, exit 0) and the Business OS gate stages
  (`dotnet build BusinessOS.slnx -warnaserror` + schema fixtures with no drift, exit 0).

## Repair

- Engine dead on the PC (`docker.exe --context desktop-linux version` fails): restart via the
  interactive scheduled task — a WMI/Start-Process launch from ssh crashes the backend
  ("Secrets Engine: logon session does not exist"):
  `ssh pc 'schtasks /Run /TN "Start-Docker-Desktop"'` then wait ~1 min.
  Always probe with `docker.exe`, never bare `docker`: the owner's PowerShell profile
  has a `docker` function bridging to the retired WSL daemon, which false-answers.
  The same session rule hit `docker build` over ssh — use the credential-free config
  (see migrate.sh `build` step) for any build from a session.
- Read a full run log: `ssh pc 'docker.exe --context desktop-linux run --rm -v pcwork:/z docker-runner bash -lc "tail -50 /z/logs/<name>.log"'`
  (the legacy volume and image names still resolve; use `boswork` for the bos lane; on the VPS drop
  the `ssh pc` and the `.exe`).
- Stuck run: `ssh pc 'docker ps'` then `docker stop <name>`; the wrapper's
  timeout (45/90 min) reclaims the slot itself.
- Testcontainers can't reach postgres from inside the runner: check
  `TESTCONTAINERS_HOST_OVERRIDE=host.docker.internal` is set (it is, by the
  scripts) and the socket is mounted; fallback in DESIGN.md ("riskiest
  integration point").
- Storage questions: `store where` (layout + which name is in use), `store measure` (sizes + free
  space), `store clear <targets> --dry-run` (plan), then `--yes`; `store migrate` moves a legacy
  volume to its `dr-*` name. Both refuse while a run is active.
