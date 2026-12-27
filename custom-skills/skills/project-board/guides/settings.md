# Settings of a project

They are kept in `board.json` on the `board` branch. Change one with `board set board <field>:=<json>`, for example:

    board set board readRefs:='["origin/dev", {"ref": "docs/plans", "paths": ["docs/design/*"]}]'

| Field | Meaning |
|---|---|
| `name` | the name on the pages and in the messages |
| `mainRef` | the branch that counts as "merged" |
| `readRefs` | where documents are read, first match wins. An entry with `paths` gives only those |
| `denyPaths` | documents that never appear, as patterns. Secrets and `.env` files are always left out |
| `lanes` | `[{"id", "name", "serial"}]`; the first one is the line the map follows |
| `architecture` | `[{"id", "name", "components": [{"id", "name", "what", "parts": [part ids], "inUse", "docs": ["<ref>:<path>"]}]}]`; `inUse` is false without it; `[]` clears it |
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
| `decisions` | `files`: list of `{ref, path, all, at}`. Without `files`, ADR folders and `decisions*.md` tables are read. With `all` true every table row with an id in its first cell counts as decided at `at` ("YYYY-MM-DD"), unless the row has another date or the word "open", "rejected" or "waiting"; `words` come only from quoted text |
| `git`, `github`, `agents`, `runbook`, `lessons`, `reports` | only `on` |

Done when `board sync` runs without a source error and the page shows what you added.
