#!/usr/bin/env bash
# Historical: this one-time migration ran before the 2026-12-31 rename to docker-runner; its paths
# (.../bos-delegate/pc, pc-run, pc-run-bos) are the old names and are kept as written.
# pc-migrate <step>: one-time move of the PC from bare WSL-Ubuntu runs to scoped Docker Desktop runs.
# Read DESIGN.md first. Run from the VPS. Steps are idempotent; run them IN THIS ORDER:
#   precheck | install | save-images | configure | volumes | build | export | deploy | smoke | unregister
# save-images MUST run before configure: once Desktop starts, /var/run/docker.sock in Ubuntu is Desktop's
# proxy and the old docker-ce images become unreachable by path (consult finding 4).
# Ubuntu is unregistered ONLY by the separate final step, after exports are verified and smoke is green.
#   ./migrate.sh unregister        # deletes the 77 GB ext4.vhdx; ~/mw and all build outputs die with it
set -euo pipefail
D=$(dirname "$(realpath "$0")")
B=/root/.cache/tmp/bos-delegate/pc
R="ssh -o BatchMode=yes -o ServerAliveInterval=20 -o ServerAliveCountMax=6 pc"
# W runs a script inside Ubuntu (heredoc feeds this function — same pattern as pc-run); U runs docker.exe on Windows.
W() { $R "wsl -d Ubuntu -- bash -lc 'echo $(base64 -w0) | base64 -d | bash'"; }
U() { $R "docker.exe $1"; }
WAIT_ENGINE='timeout 420 bash -c "until $R \"docker.exe version --format ok\" 2>/dev/null | grep -q ok; do sleep 10; done" && echo "engine up"'

vols="pcwork boswork pcgit bosgit pccache-nuget pccache-pnpm pccache-pip pctools pctoolsbos pclocks mw-saved"

case "${1:-status}" in
status)
  $R 'wsl --list --verbose' 2>&1 | tr -d '\0'
  $R 'Test-Path "C:\Program Files\Docker\Docker\resources\bin\docker.exe"; Test-Path "$env:APPDATA\Docker\settings-store.json"'
  $R 'Get-PSDrive C | Select-Object @{n="UsedGB";e={[math]::Round($_.Used/1GB)}},@{n="FreeGB";e={[math]::Round($_.Free/1GB)}} | Format-List'
  U "volume ls --format '{{.Name}}'" | sort
  ;;
precheck)
  W <<'EOF'
du -sh ~/zooland-tools ~/bos-build/toolchain ~/bos-build/tools ~/.local/share/pnpm ~/.cache/pip ~/.cache/ms-playwright ~/.npm 2>/dev/null
ls ~/.local/share/pnpm 2>/dev/null
EOF
  $R 'Get-CimInstance Win32_ComputerSystem | Select-Object @{n="RAM_GB";e={[math]::Round($_.TotalPhysicalMemory/1GB)}},NumberOfLogicalProcessors | Format-List'
  ;;
install)   # ~600 MB download + install on the PC's metered line (approved). Engine starts at 'configure', not here.
  $R '$ProgressPreference="SilentlyContinue"; Invoke-WebRequest -Uri "https://desktop.docker.com/win/main/amd64/Docker%20Desktop%20Installer.exe" -OutFile "C:\Users\mrt\dd.exe"'
  $R 'Start-Process -Wait -FilePath "C:\Users\mrt\dd.exe" -ArgumentList "install","--quiet","--accept-license"'
  $R 'Test-Path "C:\Program Files\Docker\Docker\resources\bin\docker.exe"'
  ;;
save-images)   # Old docker-ce is still the only daemon: snapshot ALL images now, load them into Desktop in 'export'.
  W <<'EOF'
set -e; cd ~; rm -f ~/docker-images.tar ~/img-*.tar ~/img-skipped.txt
imgs=$(docker images --format '{{.Repository}}:{{.Tag}}' | grep -v '<none>' || true)
[ -n "$imgs" ] || { echo "no images to save"; exit 0; }
n=0
for i in $imgs; do
  f=~/img-$(printf %s "$i" | tr '/:' '__').tar
  if ! docker save -o "$f" "$i" 2>/dev/null; then
    id=$(docker inspect --format '{{.Id}}' "$i" 2>/dev/null || true)
    if [ -n "$id" ] && docker save -o "$f" "$id" 2>/dev/null; then echo "$i saved by id" >> ~/img-skipped.txt
    else echo "$i FAILED (will re-pull on first use, metered)" >> ~/img-skipped.txt; rm -f "$f"; continue; fi
  fi
  n=$((n+1))
done
echo "saved $n of $(echo "$imgs" | wc -l) images, $(du -ch ~/img-*.tar | tail -1)"; cat ~/img-skipped.txt 2>/dev/null || true
EOF
  ;;
configure) # Settings only exist after a first launch; Desktop 4.103 defaults to the docker-vmm engine (we force wsl);
  # and it MUST be started from the interactive session — a WMI/Start-Process launch from ssh dies with
  # "Secrets Engine: logon session does not exist or there is no credential set". Hence the scheduled task.
  # On the WSL backend there are NO GUI caps (no "disk image size" / "memory" sliders — those are Hyper-V backend
  # only): the disk (vm-data\DockerDesktop.raw) is sparse by construction (apparent ~476 GB, only used bytes on
  # C:, watch C: free), and the VM memory cap lives in .wslconfig, written below.
  $R 'Set-Content C:\Users\mrt\start-dd.cmd "\"C:\Program Files\Docker\Docker\Docker Desktop.exe\""'
  $R 'schtasks /Create /F /TN "Start-Docker-Desktop" /TR C:\Users\mrt\start-dd.cmd /SC ONCE /ST 00:00 /RU mrt /IT' > /dev/null
  $R 'schtasks /Run /TN "Start-Docker-Desktop"' > /dev/null
  $R '$n=0; while (-not (Test-Path "$env:APPDATA\Docker\settings-store.json") -and $n -lt 30) { Start-Sleep 10; $n++ }; Test-Path "$env:APPDATA\Docker\settings-store.json"'
  $R 'Get-Process | Where-Object {$_.Name -like "*docker*"} | Stop-Process -Force -ErrorAction SilentlyContinue; "stopped"'
  $R '$s = Get-Content "$env:APPDATA\Docker\settings-store.json" -Raw | ConvertFrom-Json;
      $s | Add-Member -Force NoteProperty EngineTypeWindows "wsl";
      $s | Add-Member -Force NoteProperty EnableIntegrationWithDefaultWslDistro $true;
      $s | Add-Member -Force NoteProperty IntegratedWslDistros @("Ubuntu");
      $s | Add-Member -Force NoteProperty AutoUpdate $false;
      $s | Add-Member -Force NoteProperty CheckForUpdates $false;
      $s | ConvertTo-Json -Depth 10 | Set-Content "$env:APPDATA\Docker\settings-store.json";
      "settings written"'
  $R 'Set-Content "$env:USERPROFILE\.wslconfig" "[wsl2]`nmemory=16GB`nswap=8GB`n`n[experimental]`nautoMemoryReclaim=gradual"; .wslconfig written'
  $R 'wsl --shutdown'
  $R 'schtasks /Run /TN "Start-Docker-Desktop"' > /dev/null
  # NOTE: always probe the engine as "docker.exe" — the owner's PowerShell profile defines a docker function that
  # bridges bare "docker" to the OLD WSL daemon (tcp://<wsl-ip>:2375), which silently answers engine checks.
  eval "$WAIT_ENGINE"
  U "info --format 'engine sees {{.MemTotal}} bytes / {{.NCPU}} cpus'   # expect ~16 GB"
  ;;
volumes)
  for v in $vols; do U "volume create $v" > /dev/null; done; echo "volumes: $vols"
  ;;
build)    # Rebuilds ride through the in-container docker CLI over the mounted socket: the container has no
  # credential config, so pulls are anonymous and the Windows credsStore "desktop" helper (which fails from
  # ssh sessions) is never consulted. Any rebuild = this same command.
  scp -q -o BatchMode=yes "$D/Dockerfile" "pc:pc-docker.Dockerfile"
  $R "docker.exe run --rm -i -v /var/run/docker.sock:/var/run/docker.sock pc-runner bash -lc 'cat > /dfile && docker build -q -t pc-runner - < /dfile'" < "$D/Dockerfile"
  U "image ls pc-runner --format '{{.Size}}'"
  ;;
export)   # Zero metered bytes: tar streams go Ubuntu -> Desktop volumes through the integration CLI's stdin.
  W <<'EOF'
set -e
docker info --format '{{.OperatingSystem}}' | grep -qi 'Docker Desktop' || { echo "integration off: enable Ubuntu in Desktop GUI, rerun"; exit 3; }
dc() { docker run --rm -i -v "$1:/t" pc-runner tar xf - -C /t; }
tar -C ~/.nuget -c packages | dc pccache-nuget
tar -C ~/.local/share/pnpm/store -c . | dc pccache-pnpm
tar -C ~/.cache -c pip 2>/dev/null | dc pccache-pip || true
tar -C ~/zooland-tools -c . | dc pctools
tar -C ~/bos-build -c toolchain tools | dc pctoolsbos
tar -C ~/zooland-build -c repo.git | dc pcgit
tar -C ~/bos-build -c repo.git | dc bosgit
tar -C ~/zooland-build -c logs | dc pcwork
tar -C ~/bos-build -c logs | dc boswork
tar -C ~ -c mw 2>/dev/null | dc mw-saved || true   # insurance for the mw app + its crash-looped mw-pg postgres; rm the volume if mw never mattered
docker load < ~/docker-images.tar 2>/dev/null || true
for t in ~/img-*.tar; do [ -e "$t" ] && docker load < "$t"; done; echo "images loaded"
# Stale worktree registrations point at paths that no longer exist; without this the first checkout of every
# pre-existing tree name fails ("already registered, directory missing").
docker run --rm -v pcgit:/git pc-runner git -C /git/repo.git worktree prune
docker run --rm -v bosgit:/git pc-runner git -C /git/repo.git worktree prune
du -sh ~/.cache/ms-playwright ~/.npm 2>/dev/null || true
echo "export done"
EOF
  for v in $vols; do U "volume inspect --format '{{.Name}}' $v" > /dev/null && echo "ok $v"; done
  ;;
deploy)   # Swap in the new scripts and re-point every payload that embeds old in-distro paths. WSL pipeline is dead from here.
  cp "$B/pc-run" "$B/pc-run.before-docker"; cp "$B/pc-run-bos" "$B/pc-run-bos.before-docker"
  cp "$D/pc-run" "$D/pc-run-bos" "$B/"
  for f in full-run cms-full.sh cms-parts.sh web-full.sh; do
    sed -i.bak-docker -e 's#BOS_HEAVY=\\\$HOME/bos-build/tools/heavy#BOS_HEAVY=/bos/tools/heavy#' -e 's#L=~/zooland-build/logs/#L=/z/logs/#' "$B/$f"
  done
  grep -n 'zooland-build\|bos-build\|/mnt/c\|~/zooland\|~/bos' "$B"/*.sh "$B"/full-run "$B"/pc-run "$B"/pc-run-bos 2>/dev/null || echo "no stale paths left"
  ;;
smoke)    # Three lanes, in this order; all must be green before 'unregister':
  #  1. store:      pc-run <existing-zooland-wt> migrate-smoke 'cd web && pnpm install --frozen-lockfile --prefer-offline && pnpm exec tsc --noEmit'
  #  2. testcontainers: pc-run <existing-zooland-wt> migrate-tc 'cd cms && dotnet test Zooland.Cms.slnx --filter "<one small CMS test>"'
  #     (must start a postgres sibling: proves the socket + host.docker.internal rewrite; if unreachable, see DESIGN.md fallback)
  #  3. bos:        PC_ALONE=0 pc-run-bos <bos-wt> migrate-bos 'dotnet --version && ls /bos/tools'
  #  Use a tree name that already existed in Ubuntu for lane 1 or 2: it regression-tests the worktree-prune fix.
  echo "run the three smoke lanes from the DESIGN.md step 6 by hand, then 'unregister'"
  ;;
unregister)   # The point of no return: 77 GB back to C:, Ubuntu dies; ~/mw survives only in the mw-saved volume.
  $R 'wsl --shutdown'
  $R 'wsl --unregister Ubuntu'
  $R 'wsl --list --verbose' 2>&1 | tr -d '\0'
  $R 'Get-PSDrive C | Select-Object @{n="FreeGB";e={[math]::Round($_.Free/1GB)}} | Format-List'
  ;;
*) echo "usage: $0 precheck|install|save-images|configure|volumes|build|export|deploy|smoke|status|unregister" >&2; exit 2 ;;
esac
