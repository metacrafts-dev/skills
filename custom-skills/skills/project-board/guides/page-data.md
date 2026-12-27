# Data contract of the pages

Every file in `data/` is a classic script that fills one key of `window.BOARD`. First line of each file: `window.BOARD = window.BOARD || {};`
Times are ISO 8601 with offset. All text is plain text, never HTML, in short simple English (some items may be Arabic).
Missing knowledge is `null` and must be shown as missing, never as fine.

| File | Key | Shape |
|---|---|---|
| meta.js | `meta` | `{project, slug, snapshot:bool, generated, recordAt, recordBehind:{since, what}\|null, sources:[{name, at, ok, note, missing:bool}], days:["YYYY-MM-DD"], deniedDocs:int}`; `snapshot` is true in day copies and samples; `deniedDocs` is the number of documents left out on purpose |
| waiting.js | `waiting` | `[{id, kind:"decision"\|"action", ask, explain, terms:{word:meaning}, options:[{id,do,gain,cost}], steps:["..."], pick, because, adviceFrom:{label,url}\|null, undo:"easy"\|"hard"\|"never"\|null, blocks:["..."], about:[{label,url}], asked, source:{label,url}, full:true\|false, missing:[".."], old:bool, maybeAnswered:"why"\|null, later:bool, urgent:bool}]` options for a decision, steps for an action. Order = most important first; items with `urgent` true come first, the rest as today, items with `later` true come after all others |
| guesses.js | `guesses` | `[{title, why, label, url}]` script guesses that may wait for the owner |
| carrying.js | `carrying` | `[{ask, words, at, state}]` answered, not carried out yet |
| decided.js | `decided` | `[{id, ask, words, at, home:{label,url}}]` newest first; `words` = the owner's exact words or null |
| lanes.js | `lanes` | `[{id, name, serial:true\|false}]` first one is the core lane |
| parts.js | `parts` | `[{id, name, lane, after:["partId"], goal, state, stateNote, steps:[{name, state:"done"\|"now"\|"next", counted:true\|false\|null}], bug:{what,since,label,url}\|null, conflict:"..."\|null, evidence, stateNote\|null, tests:"passed"\|"failed"\|"unknown"\|null, moved, links:[{label,url}]}]` in order within a lane; a step with `counted` null only plans and does not count as progress, and a done step whose ticket is not completed (open, or closed as not planned or duplicate) has `counted` false |
| architecture.js | `architecture` | `[{id, name, components:[{id, name, what, inUse:true\|false, done:int, total:int, percent:int\|null, parts:["partId"], docs:[{label, url}]}]}]`; `percent` is null when no step counts; `parts` names only parts that exist in `parts` |
| now.js | `now` | `[{part, what, who, branch, moved, state:"working"\|"waiting for a test run"\|"silent"\|"paused"}]`; a finished part with nobody at work is left out |
| changes.js | `changes`, `smaller` | `[{at, kind:"started"\|"step"\|"completed"\|"bug"\|"fixed"\|"released"\|"decided", part, text, label, url}]` newest first; `smaller = {count, since, text}` |
| risks.js | `risks` | `[{what, why, label, url}]` |
| lists.js | `lists` | `[{name, total, done, next, url}]` checklists and "only on paper" lists |
| tests.js | `tests` | `[{name, at, ok:true\|false\|null, commit, part}]` newest first, at most 10 |
| notes.js | `notes` | `[{kind:"note"\|"task", text, at, done}]` |
| docs.js | `docs` | `[{id, title, purpose:"runbook"\|"plan"\|"decision"\|"architecture"\|"research"\|"guide", line, path, ref, updated, risky:true\|false, url}]`; `url` is the file on GitHub, or `documents.html#<id>` without GitHub |
| docs/<id>.js | `doc[id]` | `window.BOARD.doc = window.BOARD.doc \|\| {}; window.BOARD.doc["<id>"] = "<markdown source>";` loaded only when opened |

Part `state`: idea, researched, planned, approved, building, in review, tested, merged, completed, released.
`stateNote` is optional: short text shown in place of the state word, for example "in version 0.3.0, not live yet". A part field `live` ("on" or "off") gives `stateNote` "live" or "live, switched off", and with a version "in version 1.2, live"; it never changes the state itself.
`url` may be null. A part id used in `now`, `changes` or `after` exists in `parts`, or `part` is null.
