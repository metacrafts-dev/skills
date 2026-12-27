## Project board
The owner reads a live board. Save to it with `board`. Never edit its files or its page.
- You need the owner to decide or do something: `board ask` (prints the form). One question each.
- The owner decided, in any chat: `board answer <id> <option> --words "<exact words>"`, before you act on it.
- A plan was approved or the order changed: `board set <id> state=approved`. Carried out: `board done <id>`.
- A step of a named part is merged (built is not enough), or a part breaks or is fixed: `board done <part> <step>`, `board bug <part> "..."`, `board fix <part>`. Never single commits.
- The owner says "note:" or "task:": `board note "..."` or `board note --task "..."`.
- Every round, about every hour, and before you stop: `board check`, then do what it lists.
- Working on a brief from another agent? Do not use the board. Put questions in your report.
`board` commits and pushes only its own branch `board`; that is allowed. It rings the owner, so do not ping twice.
