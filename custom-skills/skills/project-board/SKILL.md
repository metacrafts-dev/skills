---
name: project-board
description: Live project board for the owner - open decisions, roadmap, progress, documents, runbook. Use when asked to set up or open a project board, dashboard or roadmap page, and in any project with a `board` branch when the owner must decide something, has decided, or a named part moved.
---

# Project board

The board is the page where the owner sees what needs them, what is happening and what comes next. Scripts read the **facts**: branches, tickets, tests, documents. You write only **judgement**: questions, answers, order, meaning. All of it goes through the command `board`; when it is not on the PATH, run the file `board` in this folder.

## Set up a project

Any tool can do this, at any time, also twice.

1. Run `board setup` in the project. Done when every line says "made" or "already there", and each "needs you" line has reached the owner.
2. Fill the roadmap with [guides/setup.md](guides/setup.md). Done when every named part of the current plan is on the board and `board check` says nothing is due.
3. Run `board where` and give the owner the address.

## Keep it current

`board help` prints the checkpoints and their commands. Run it once per session, then follow it. Done at the end of each round when `board check` says nothing is due.

Named parts are modules, features and their steps. Commits stay off the board: the script counts them.

## Unfold every decision

This is the reason the board exists. A question is **unfolded** when the owner can answer it without asking "why?". Write it for somebody who has not seen your session:

- `ask`: one question, one thing to decide. Two decisions are two questions.
- `explain`: what is going on, why now, what happens if nothing is done.
- `terms`: the meaning of every name, code and technical word in the card. Known words are filled in for you.
- `options`: two or three real ones, each with its gain and its honest cost.
- `pick` and `because`: your advice, with a reason from this project.
- Something only the owner can do (create a token, call a company): `board ask --action`, with steps they can follow.

When the command answers "not fully explained yet", add what it names. When the owner asks "why?", improve `explain` with `board set`, then answer in the chat.

A decision that also stands in a ticket or document gets `--home <place>`: the board then links there.

## When you need more

- The project keeps test logs, checklists, plans on another branch, or owner questions in an unusual place: [guides/settings.md](guides/settings.md).
- The owner wants the page on a phone or another computer: ask first, then [guides/share.md](guides/share.md): a permanent address behind a sign-in.
- You change the engine itself: [guides/design.md](guides/design.md).
