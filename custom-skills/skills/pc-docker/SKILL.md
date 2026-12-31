---
name: pc-docker
description: Builds and tests run on Mohamed's PC in scoped, ephemeral Docker containers (Docker Desktop) — shared NuGet/pnpm/pip caches, cold builds, auto-purged scratch. Use when any build, test or gate must run on the PC, when pc-run or pc-run-bos misbehave, or when the PC's Docker Desktop needs care (engine dead, disk cap, compaction). Never run anything bare in WSL.
---

# pc-docker — scoped, ephemeral runs on the PC

The PC (Windows, over Tailscale, `ssh pc`) no longer has a WSL Ubuntu distro; it
was unregistered 2026-12-29 after `~/zooland-build` + `~/bos-build` bloated its
ext4.vhdx to 77+ GB and jammed the machine. Every build or test on the PC runs in
a throwaway container under Docker Desktop. Why and what moved where: read
[`DESIGN.md`](DESIGN.md) once before changing anything here.

## Report missing toolchains to the user — standing order

Before you rely on a run, check that every language/toolchain it needs is actually
installed: in the runner image or in `pctools`/`pctoolsbos`. If one is missing, or
would have to be downloaded during the run, **stop and tell the user in the chat, up
front and prominently** — name what is missing, what it would cost on the PC's metered
link, and what installing it involves. Never work around it silently: no `apt-get`,
`pip install`, `go install`, corepack or `GOTOOLCHAIN` auto-download inside a run, and
never report a run that failed for a missing toolchain as a code failure.

Known gaps (checked 2026-12-31) — report them, don't paper over them:

- **Python packages**: the image has `python3` but no `pip`/`uv`/`poetry`, so a run
  cannot install Python dependencies at all. `pccache-pip` is mounted but empty.
- **Go**: no Go toolchain in the image or the tools volumes. `pccache-go` is mounted at
  `/root/go/pkg/mod` but unused; adding Go also needs `GOTOOLCHAIN=local`, or it
  fetches toolchains on demand.
- **Playwright browsers**: cached nowhere, so every web gate re-downloads Chromium (and
  the `--with-deps` apt packages) into container scratch.
- **apt**: no apt cache volume, so any `apt-get` inside a run re-downloads its lists.

## The commands (same CLI as the old bare-WSL scripts)

```bash
# zooland trees (base origin/main, 45 min):
/root/.cache/tmp/bos-delegate/pc/pc-run <worktree> <log-name> '<command>'
# Business OS trees (base origin/dev, 90 min, PC_ALONE=1 for full runs, PC_LOG=<file> brings the log back):
/root/.cache/tmp/bos-delegate/pc/pc-run-bos <worktree> <log-name> '<command>'
```

Source of truth for both scripts + `migrate.sh` + `Dockerfile`: this folder
(`custom-skills/skills/pc-docker/`). After editing them, copy to
`/root/.cache/tmp/bos-delegate/pc/` (the runtime dir the orchestrators reference)
and keep the two copies identical.

## What a run may touch

A run can only write: its own container scratch (purged at exit — cold builds),
the checkout under `pcwork`/`boswork`, and the logs. Nothing touches C:\ — the
git bundle streams over ssh stdin into the repo volumes. Caches and tools are
shared volumes — the scripts refuse commands that `rm`, `sudo`, or `docker
prune` them, or that touch another tree's checkout (the run's own `/z/<tree>`
is the only carve-out; both scripts now have the guard, a delta from the old
bare pc-run). Testcontainers siblings are reaped after every run once all other
runs have ended (`TESTCONTAINERS_RYUK_DISABLED=true` is set, so the sweep is
the janitor; it also deletes streamed bundles older than 12 h).

Volumes (all inside the Docker Desktop disk image — never bind-mount C:\ for
build IO, its file share is 5–10× slower): `pcwork`/`boswork` sources+logs,
`pcgit`/`bosgit` bare repos + `refs/sent` (incremental bundles), `pccache-nuget`,
`pccache-pnpm` (pnpm store), `pccache-pnpm-meta` (pnpm metadata cache, `/root/.cache/pnpm`),
`pccache-pip`, `pccache-go` (Go module cache, `/root/go/pkg/mod`),
`pctools`/`pctoolsbos` (ro), `pclocks` (6 slots).

## Invariants

- Never bare WSL, never a persistent container: a run is `docker run --rm`, one
  command, container dies with its scratch.
- Metered internet on the PC: Docker Desktop **auto-update is off** — update it
  manually only on an unmetered connection. Images are pulled deliberately;
  the runner image is rebuilt only when its Dockerfile changes.
- **No GUI caps exist on the WSL2 backend** (the "disk image size"/"memory"
  sliders are Hyper-V-backend only). The VM memory cap is in
  `%USERPROFILE%\.wslconfig` (`memory=16GB`, `swap=8GB`, plus
  `autoMemoryReclaim=gradual`): a runaway test storm OOMs containers inside
  the 16 GB VM instead of drowning Windows.
- **Disk growth plateaus, no per-run pruning.** The live data disk is
  `%LOCALAPPDATA%\Docker\wsl\disk\docker_data.vhdx` (the GUI's "disk image
  location" points there). Per-run scratch ratchets it up only until the
  first reuse: freed ext4 blocks serve the next run, so it grows to a
  watermark (~steady + peak concurrent scratch) and hovers (~25 GB).
  Build cache auto-GCs at 20 GB; `--rm` kills scratch; sweeps reap leaks.
  If a freak event bloats it anyway: `docker system df`, prune the specific
  thing, then `wsl --shutdown` + `diskpart compact vdisk` on that file.
  A `vm-data\DockerDesktop.raw` appearing near ~476 GB would be the
  docker-vmm engine's disk (a dead pre-sized sparse ghost from the aborted
  first-run engine) — delete it, the WSL backend does not use it.
- SDK bumps do NOT rebuild the image: update the `pctools` volume the old way
  (`pc-tools-setup.sh` pattern, run inside a `pctools`-mounted container).

## Repair

- Engine dead (`docker.exe --context desktop-linux version` fails): restart via the
  interactive scheduled task — a WMI/Start-Process launch from ssh crashes the backend
  ("Secrets Engine: logon session does not exist"):
  `ssh pc 'schtasks /Run /TN "Start-Docker-Desktop"'` then wait ~1 min.
  Always probe with `docker.exe`, never bare `docker`: the owner's PowerShell profile
  has a `docker` function bridging to the retired WSL daemon, which false-answers.
  The same session rule hit `docker build` over ssh — use the credential-free config
  (see migrate.sh `build` step) for any build from a session.
- Read a full run log: `ssh pc 'docker run --rm -v pcwork:/z pc-runner bash -lc "tail -50 /z/logs/<name>.log"'`
  (use `boswork` for BOS).
- Stuck run: `ssh pc 'docker ps'` then `docker stop <name>`; the wrapper's
  timeout (45/90 min) reclaims the slot itself.
- Testcontainers can't reach postgres from inside the runner: check
  `TESTCONTAINERS_HOST_OVERRIDE=host.docker.internal` is set (it is, by the
  scripts) and the socket is mounted; fallback in DESIGN.md ("riskiest
  integration point").
