# pc-docker — scoped, ephemeral test runs on the PC

> Renamed on 2026-12-31: the skill is `docker-runner`, the scripts are `run` / `run-bos`
> (runtime dir `/root/.cache/tmp/bos-delegate/docker-runner/`) and runs can target the VPS
> with `--host vps`. This document describes the original PC-only design and keeps its old
> names; SKILL.md is the current contract.

Design doc, 2026-12-29. Approved in conversation: approach A, cold builds,
Ubuntu distro removed, Docker Desktop owns the PC side.

## Why

The PC's WSL Ubuntu distro grew to 77 GB (user saw 150–160 GB before an earlier
cleanup) and jammed the PC; C: had 115 GB free. Causes, measured 2026-12-29:

| inside Ubuntu ext4.vhdx (77 GB) | |
|---|---|
| `~/bos-build` (Business OS tree + toolchain) | 37 GB |
| `~/zooland-build` (worktrees + bare repo) | 6.4 GB |
| `~/.nuget/packages` | 3.5 GB |
| `~/.local/share/pnpm` (store) | 3.4 GB |
| `~/mw` | 2.9 GB |
| `/var/lib/docker` (images, docker-ce in Ubuntu) | ~7 GB |
| `~/zooland-tools` | 0.9 GB |

ext4.vhdx is a ratchet: it grows on write and never shrinks by itself, so every
per-run scratch byte accumulated forever. Runs also had full access to the distro
(a worker deleted shared tools on 2026-12-27; `pc-run-bos` carries an `rm` guard
since). Metered internet on the PC: package re-downloads are expensive.

## What exists after this change

- Docker Desktop (WSL2 backend) on the PC, auto-update **off**. No GUI caps
  exist on this backend (those sliders are Hyper-V-only): the VM memory cap is
  `%USERPROFILE%\.wslconfig` (`memory=16GB` — a runaway storm OOMs containers,
  not Windows), and the data disk (`vm-data\DockerDesktop.raw`) is sparse by
  construction — apparent ~476 GB is cosmetic, only used bytes consume C:.
  The Ubuntu distro is **unregistered** — its 77 GB returns to C: instantly.
- Every build/test on the PC is `docker run --rm` from `pc-run` / `pc-run-bos`
  (same CLI and behavior as today; only the backend changed). The git bundle
  streams over ssh stdin into the `pcgit`/`bosgit` volumes — **nothing touches
  C:\ at all**. Per-run scratch (bin/obj/node_modules) dies with the container:
  **cold builds**, by decision. Both scripts now carry the rm/sudo/prune guard
  (a behavior delta: zooland commands that the old bare pc-run allowed may now
  exit 3), with the run's own checkout `/z/<tree>` carved out.
- Persistent state lives only in named volumes (same ext4 inside the Desktop
  disk image, so pnpm hardlinks from store to worktree still cost ~0):

| volume | content |
|---|---|
| `pcwork` / `boswork` | per-tree source checkouts + logs |
| `pcgit` / `bosgit` | bare repo + `refs/sent` (incremental bundles) |
| `pccache-nuget` | `NUGET_PACKAGES` — shared by both projects |
| `pccache-pnpm` | pnpm store — `store-dir` baked into the runner image |
| `pccache-pip` | `PIP_CACHE_DIR` |
| `dr-cache-playwright` | Playwright browsers, `PLAYWRIGHT_BROWSERS_PATH` |
| `pctools` / `pctoolsbos` | dotnet/node/pnpm (zooland) / BOS toolchain + gate tools |
| `pclocks` | 6 run slots, per-tree locks, BOS `alone` lock — shared |

- Runner image `pc-runner`: debian slim + git, flock, python3, ca-certs, procps,
  static docker CLI (for the sibling sweep), pnpm store config, `safe.directory *`.
  Small (~200 MB), rebuilt deliberately only.
- Testcontainers: socket mounted into the runner, `TESTCONTAINERS_RYUK_DISABLED=1`
  (as today), `TESTCONTAINERS_HOST_OVERRIDE=host.docker.internal`; the runner
  sweeps `org.testcontainers`-labeled containers + volumes after every run —
  the PC finally gets the janitor the VPS has.
- The `rm`/`sudo`/`docker prune` guard from `pc-run-bos` stays in both scripts.

## Migration order (metered-aware — unregister LAST)

1. Probe (done, table above). 2. Install Docker Desktop (~1.5 GB one-time
metered, approved), integration into Ubuntu on. 3. Disable auto-update + telemetry;
cap memory and disk image. 4. While Ubuntu still exists: tar-stream NuGet, pnpm
store, tools, BOS toolchain + gate tools, both bare repos, logs out of Ubuntu
straight into volumes through the new daemon's CLI (`docker run -i … tar xf -`);
`docker save | docker load` the images (postgres:18 etc.) — zero metered bytes.
5. Build `pc-runner`. 6. One zooland + one BOS lane green through the new path.
7. `wsl --unregister Ubuntu`. 8. Deploy scripts to
`/root/.cache/tmp/bos-delegate/pc/`, update CLAUDE.md standing order + this skill.

`~/mw` (2.9 GB, unknown) is NOT exported by default — say so before step 7 if it
matters. Worktree checkouts are not exported either: they re-checkout from the
bare repos on first run.

## Limits (accepted)

- **Hygiene, not a security boundary**: the mounted socket makes the runner
  root-equivalent on the daemon; the `rm` guard is a tripwire, not a wall.
- The Desktop data disk also ratchets (it is sparse, so "size on disk" only
  grows with real use); estimated steady state **~12–16 GB** (caches 8 + images
  2.5 + repos/checkouts/logs 4), watched via C: free space, compacted via
  Desktop UI / `diskpart` only after big purges.
- First run after migration sends a full bundle (~100–300 MB over Tailscale)
  if a bare repo was not exported.
- Never bind-mount C:\ for build IO (the Windows→VM file share is 5–10× slower);
  the bundle arrives by stdin stream, so no C:\ path is used at all. The
  four payload scripts that embedded `~/zooland-build` / `~/bos-build` paths
  (`full-run`, `cms-full.sh`, `cms-parts.sh`, `web-full.sh`) are re-pointed by
  migrate.sh's `deploy` step (`/z/logs`, `/bos/tools`).
- Docker Desktop updates are GB-scale on metered internet: auto-update stays
  off; update manually when on an unmetered connection.
- Riskiest integration point: Testcontainers' host/port rewrite inside the
  runner on Desktop. If `TESTCONTAINERS_HOST_OVERRIDE` is not enough, fallback:
  `--network host` (Desktop 4.34+) or a shared bridge network with container-name
  DNS. Settled by the step-6 test run, not by more reading.
