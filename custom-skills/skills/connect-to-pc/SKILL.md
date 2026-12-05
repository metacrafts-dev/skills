---
name: connect-to-pc
description: Use when asked to connect to the PC, run commands on Mohamed's Windows PC, control Chrome there, or when the Browser MCP `browser` tool fails (daemon, tunnel, port 9010, 403, "No browser is connected"). Covers SSH access and the Browser MCP relay chain.
---

# Connect to the PC (Windows) and Browser MCP

The PC is a Windows machine over Tailscale. From this VPS: `ssh pc` (key auth; the
`pc` bashrc alias is sshpass-based and does NOT load in agent shells — always `ssh pc`).

## Running commands on the PC

The remote shell is **PowerShell**. `uname`, `grep`, `>>` behave differently or fail.
Use PowerShell syntax, single-quoted for the local bash shell:

```bash
ssh pc 'Get-Process chrome | Select-Object -First 3'
ssh pc 'netstat -ano | findstr LISTENING'
```

## Browser MCP chain (the `browser` tool)

`mcp__browsermcp__browser` drives the PC's Chrome. The chain is:
Claude → npx @browsermcp/mcp → `127.0.0.1:9010` (VPS) → **SSH tunnel** → daemon on the
PC → Chrome extension. Invariants:

1. Only the tunnel listens on VPS `127.0.0.1:9010`. A daemon spawned on the VPS has no
   browser AND **overwrites `/root/.browsermcp/daemon.json` with its own port+token**,
   breaking every later client. Any thin client that can't reach 9010 spawns one — this
   is the failure that keeps recurring.
2. `/root/.browsermcp/daemon.json` must be an exact copy of the PC's
   `C:\Users\mrt\.browsermcp\daemon.json`. Never hand-write either file.

## Repair (when the tool errors or tabs don't answer)

```bash
# 1. Kill every local daemon by exact PID (a stray one holds 9010 or hijacks daemon.json)
ps aux | grep 'browsermcp/mcp/dist/daemon' | grep -v grep
# 2. Open the tunnel (check `ss -tln | grep 9010` first)
ssh -f -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -L 127.0.0.1:9010:127.0.0.1:9010 pc
# 3. Refresh daemon.json from the PC (must say "port": 9010)
ssh pc 'Get-Content $HOME\.browsermcp\daemon.json' > /root/.browsermcp/daemon.json
# 4. Verify: 404 = the PC daemon answered through the tunnel
curl -s -m 5 -o /dev/null -w '%{http_code}\n' http://127.0.0.1:9010/
```

Then confirm with the `browser` tool: `tab list`.

### If the PC's daemon.json is corrupt (wrong port/pid) or 403 persists

The PC daemon's token is wedged or a second daemon raced. Restart it on the PC — this
regenerates daemon.json with a fresh pid+token, and the extension reconnects by itself:

```powershell
Stop-Process -Id <pid-from-daemon.json> -Force
Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine=
  'C:\Users\mrt\AppData\Local\nvm\v22.22.2\node.exe C:\Users\mrt\AppData\Local\npm-cache\_npx\6ddf87659f2ad8a4\node_modules\@browsermcp\mcp\dist\daemon.js'}
```

Then redo repair step 3. Notes: `Start-Process` over ssh does NOT survive the session
exit — use the WMI Create above. The nvm4w symlink path (`C:\nvm4w\nodejs\node.exe`)
fails over ssh; use the real versioned node path.

## Common mistakes

- Running `pc …` as a command — the alias doesn't exist in agent shells.
- Letting a thin client "start the daemon" on the VPS to fix a dead tool — it hijacks
  daemon.json. Kill it and repair the chain instead.
- Speaking MCP JSON-RPC to `ws://…/client` — custom hello/welcome protocol; use the MCP
  tool, or the npx binary over stdio to test.
