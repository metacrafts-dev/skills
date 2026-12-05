# botlink builds diffs from an exact git archive, not from the repomix snapshot

## Decided
- Web models send whole files or search/replace edits, never hand-written diffs. botlink keeps a draft overlay for each model and generates the `git diff` itself.
- Base content = `base.tar.gz` (a `git archive` of base_sha, written at create time, synced, never served), filtered to the paths in the swept `snapshot.txt`.
- Task lifecycle state lives in `events.jsonl` and `meta.json`, never in `task.json`.

## Tried and ruled out
- Parsing base content from repomix `snapshot.txt`: repomix 1.19 trims leading and trailing whitespace, drops the final CRLF, and makes `x` and `x\n` ambiguous. 0 of 10 files round-tripped, and generated diffs failed `git apply` on the real repo.

## Watch out
- The full archive contains files the secret sweep never saw (ignored files, binaries). Any API reading the base must be limited to snapshot paths, or it leaks them.
- `.git` path segments in draft paths gave RCE (via `core.fsmonitor`), so they are rejected.
- rclone `copy <file> <dst>/<file>` nests the file inside a directory of the same name; use `copyto` for single files.
- Old task.json fields get dropped by older binaries on the other VPS.

In the code: botlink/LIFECYCLE.md, botlink/drafts.go (taskBase, validPath), botlink/main.go (syncUp, cmdCreate).
