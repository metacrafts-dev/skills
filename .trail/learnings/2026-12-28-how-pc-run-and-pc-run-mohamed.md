---
title: "How pc-run and pc-run-bos ship their payload: the base64-over-ssh pattern (see custom-skills/skills/pc-docker/DESIGN.md)"
author: Mohamed
date: 2026-12-28
branch: main
cost: { minutes: 2, tokens: 31493 }
id: l-cc177c55
scope: repo
status: active
src: agent
touches:
  - custom-skills/skills/connect-to-pc/SKILL.md
---

## Decided
The PC-side scripts in custom-skills/skills/pc-docker/ (pc-run, pc-run-bos, the
RP/RPB block) send their remote payload as base64 in the ssh ARGV:
`ssh pc "docker run ... bash -lc 'echo <b64> | base64 -d | bash'"`. Never pipe
the payload via a stdin heredoc attached directly to the ssh command — that
stalls forever (see Tried and ruled out).

## Tried and ruled out
`ssh pc "... $(base64 -w0) ..." <<'EOF'` — hangs: the heredoc redirection only
applies to the ssh COMMAND, not to the command-substitution subshell, so base64
reads the harness's never-EOF stdin. Two probes sat 15+ minutes producing empty
output this way and never reached the PC. The old pc-run `w() { ssh ...; }` +
heredoc pattern works only because the heredoc feeds the FUNCTION, whose body
expansion inherits it.

## Watch out
- Build the payload in a variable first: `RP=$(cat <<'E2' ... E2)` then
  `RPB=$(printf %s "$RP" | base64 -w0)` and pass $RPB in argv.
- Remote shell is PowerShell: a raw token containing `(` `)` (e.g.
  `--format=%(objectname)`) is split into commands and fails. Anything with
  parens or pipes must ride inside the base64 blob; only `[A-Za-z0-9+/=]`,
  `-v pcwork:/z` volume tokens and `C:\Users\mrt\<file>:/path` tokens are safe
  raw. ssh sessions on the PC run with a High Mandatory Level token, so silent
  installers work without UAC.
- Facts measured 2026-12-29: Ubuntu ext4.vhdx 77 GB (bos-build 37, zooland-build
  6.4, .nuget 3.5, pnpm store 3.4, docker ~7, mw 2.9); docker was docker-ce in
  Ubuntu (server 29.9.0); PC: 48 GB RAM, 28 cores, C: 115 GB free.
