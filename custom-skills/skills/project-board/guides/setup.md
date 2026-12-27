# Fill the roadmap

For the first setup of a project, and when its plan has changed as a whole.

1. **Find the current plan.** Look for the newest document or ticket that gives the order of work, on every branch: the open folder may be old. When two plans disagree, use the newer one and `board ask` the owner which one counts.
2. **Name the parts**: 5 to 25 modules or features, in words the owner uses. Codes go into the links, not into names.
3. **Choose the lanes.** The first lane is the core: its parts go one after another. Parts that can run beside it go into lanes of their own.
4. **Save each part** with `board part` (prints the form):
   - `after`: what must be finished first, and only that. Everything else counts as "can run side by side".
   - `tickets`, `branches`: the script then finds the state itself: building, in review, tested, merged, completed, released.
   - `state`: only what no script can see: idea, researched, planned, approved.
   - `steps`: 2 to 7, each with its ticket when it has one.
   - `plan`: `<branch>:<path>`. The command adds the fingerprint, so a changed plan shows.
5. **Describe the architecture** with `board set board architecture:=...`: 3 to 5 layers from what people use down to what it runs on, 5 to 20 components in words the owner uses, each with its parts. `inUse` for what runs today. A step counts when it is merged; mark a step that only plans with `"plan": true`. Leave later wishes out: the page names them as not counted.
6. **Collect the open questions** for the owner: chat, tickets, plans, handoff files. Before you save one, search for its answer in later entries. An answered question on the board costs the owner's trust.
7. **Offer the note.** `setup` printed a short text and the file that lacks it. Bring it in the way this project accepts changes, usually a small pull request.

Done when `board check` says nothing is due and the page shows the plan in the order the plan gives.
