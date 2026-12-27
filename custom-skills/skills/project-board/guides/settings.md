# Settings of a project

They live in `board.json` on the `board` branch. Change one with `board set board <field>:=<json>`, for example:

    board set board readRefs:='["origin/dev", {"ref": "docs/plans", "paths": ["docs/design/*"]}]'

| Field | Meaning |
|---|---|
| `mainRef` | the branch that counts as "merged" |
| `readRefs` | where documents are read, first match wins. An entry with `paths` gives only those |
| `denyPaths` | documents that never appear, as patterns. Secrets and `.env` files are always left out |
| `lanes` | `[{"id", "name", "serial"}]`; the first one is the core |
| `limits` | `recordBehindMinutes`, `questionHours`, `silentMinutes` |
| `push` | false keeps the board on this computer. Public projects are never pushed |

`board allow <folder pattern>` allows files outside the repository for this project on this computer; `board allow --push` allows pushing when visibility is unknown. Both are kept in `~/.config/project-board/allow.json`, not in `board.json`.

Sources are under `adapters`, each with `on` (true or false; without it the source is used when it is found):

| Source | Settings |
|---|---|
| `docs` | `purposes`: `{"docs/ops/*": "runbook"}` |
| `testlogs` | `glob`, and patterns `pass`, `fail`, `commit` for the text and `name` for the path |
| `lists` | list of `{name, ref, path, kind: "checklist" or "table" or "json", key, value}`. For `json`, entries with `key` = `value` count as open |
| `guesses` | list of `{file, pattern, title}`: lines that look like a question to the owner; group 1 is the question |
| `git`, `github`, `agents`, `runbook`, `decisions`, `lessons`, `reports` | only `on` |

Done when `board sync` runs without a source error and the page shows what you added.
