// github.go — parcel P3: the GitHub export as the real file tree, and the
// sweep command that cleans up finished export repos. Operator-side only,
// like the rest of the scenario-2 code in main.go: runs from the CLI as the
// gh-authenticated user, never inside serve.
package main

import (
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"log"
	"os"
	"os/exec"
	"path"
	"path/filepath"
	"regexp"
	"strings"
	"time"
)

// secretHit returns the first secret pattern matching b, nil when clean. The
// pre-publish sweep for everything that goes into the public export: the
// snapshot, the prompt and the export README (its title).
func secretHit(b []byte) *regexp.Regexp {
	for _, pat := range secretPats {
		if pat.Match(b) {
			return pat
		}
	}
	return nil
}

// errText appends the command's stderr to its captured stdout: run() uses
// exec.Command.Output(), which takes stdout only, and gh reports errors on
// stderr — without this, ghRepoGone can never see the not-found text.
func errText(out string, err error) string {
	var ee *exec.ExitError
	if errors.As(err, &ee) {
		return out + string(ee.Stderr)
	}
	return out
}

// writeExportTree materialises the export repo content into dst: the swept
// file tree with the exact base bytes. The SET of exported paths is the keys
// of parseSnapshot(snapshot.txt) — only files that went through the secret
// sweep; the CONTENT of each path is its exact bytes from taskBase(t.ID)
// (base.tar.gz, the git archive of the pinned commit) when the base has the
// path, else the snapshot text. Repomix output is lossy (it trims whitespace
// and changes line endings), so a tree built from the snapshot alone differs
// from the real repo and PRs against it do not apply — hence the base bytes.
// A path in the snapshot but missing from the base is exported with its
// snapshot content; paths in the archive but not in the snapshot are never
// exported (they were never swept; taskBase filters them out of the base);
// base.tar.gz itself is never copied into the export. Bad snapshot paths are skipped with a log line, never fatal:
// the export must still go out. The README never carries the task token or
// the task link — the repo is public.
func writeExportTree(dst string, t task, tdir string) error {
	readme := exportReadme(t)
	// the README embeds the task title: sweep it before anything is written
	if pat := secretHit([]byte(readme)); pat != nil {
		return fmt.Errorf("secret pattern %s found in export README; refusing to publish", pat)
	}
	// the exported path set: only files that went through the secret sweep
	files, err := parseSnapshot(mustRead(filepath.Join(tdir, "snapshot.txt")))
	if err != nil {
		return fmt.Errorf("parse snapshot: %v", err)
	}
	if len(files) == 0 {
		return fmt.Errorf("snapshot parsed to zero files; not publishing an empty tree")
	}
	// the exact content: base.tar.gz when the task has one, else the same
	// snapshot parse (old tasks). taskBase is already limited to the
	// snapshot's paths, so every lookup below is a swept path. An unreadable
	// base is not fatal — the export still goes out on the snapshot's swept
	// content.
	base, _, baseErr := taskBase(t.ID)
	if baseErr != nil {
		log.Printf("export %s: exact base unavailable, exporting snapshot content: %v", t.ID, baseErr)
		base = nil
	}
	wrote, exact := 0, 0
	for p, content := range files {
		if p == "base.tar.gz" { // the task's own archive never rides along
			log.Printf("export %s: skipping %q", t.ID, p)
			continue
		}
		if !exportPathOK(p) {
			log.Printf("export %s: skipping bad snapshot path %q", t.ID, p)
			continue
		}
		if b, ok := base[p]; ok {
			content, exact = b, exact+1
		}
		full := filepath.Join(dst, filepath.FromSlash(p))
		if err := os.MkdirAll(filepath.Dir(full), 0o755); err != nil {
			return fmt.Errorf("mkdir for %s: %v", p, err)
		}
		if err := os.WriteFile(full, []byte(content), 0o644); err != nil {
			return fmt.Errorf("write %s: %v", p, err)
		}
		wrote++
	}
	log.Printf("export %s: wrote %d files (path set from the snapshot, %d with exact base bytes)", t.ID, wrote, exact)
	prompt, err := os.ReadFile(filepath.Join(tdir, "prompt.md"))
	if err != nil {
		return fmt.Errorf("read prompt: %v", err)
	}
	if err := os.WriteFile(filepath.Join(dst, "PROMPT.md"), prompt, 0o644); err != nil {
		return fmt.Errorf("write PROMPT.md: %v", err)
	}
	if err := os.WriteFile(filepath.Join(dst, "README.md"), []byte(readme), 0o644); err != nil {
		return fmt.Errorf("write README.md: %v", err)
	}
	return nil
}

// exportPathOK validates one snapshot path for the export tree: relative,
// clean, no "..", not absolute, nothing at or under .git. It mirrors the
// contract's path rules (no backslash, no NUL) so a hostile snapshot path can
// never write outside dst.
func exportPathOK(p string) bool {
	if p == "" || strings.HasPrefix(p, "/") || strings.ContainsAny(p, "\\\x00") {
		return false
	}
	if path.Clean(p) != p { // rejects "a//b", "a/./b", "a/", ".", trailing junk
		return false
	}
	for _, seg := range strings.Split(p, "/") {
		if seg == ".." || seg == ".git" { // never ship anything at or under .git
			return false
		}
	}
	return p != "."
}

// exportReadme is the README.md of the export repo: what this is and how to
// deliver changes. Deliberately no token and no task link (public repo).
func exportReadme(t task) string {
	return "# " + t.Title + "\n\n" +
		"This is a short-lived export of " + t.Title + " at base commit `" + t.BaseSHA + "`.\n" +
		"Read PROMPT.md first: it holds the actual task instructions.\n\n" +
		"To deliver changes, use the botlink MCP tools (task_status, read_snapshot_files,\n" +
		"apply_edits, get_draft_diff, complete_task), or the HTTP API on the task link\n" +
		"(POST edits, POST draft/submit, POST status). Opening a pull request on this repo\n" +
		"also works and gets harvested.\n\n" +
		"Work in rounds of at most 30 tool calls and report progress at the end of each round\n" +
		"(\"Round N: did X; next Y\"), then stop and wait for the next go-ahead.\n"
}

// cmdSweep cleans up the export repos of tasks whose lifecycle is over: the
// harness picked the task up, it finished (completed/failed) more than 24 h
// ago, or it is simply older than -older. One line per action; -dry-run only
// prints. Tasks without a GitHub repo are never touched.
func cmdSweep(args []string) int {
	fs := flag.NewFlagSet("sweep", flag.ExitOnError)
	older := fs.Duration("older", 72*time.Hour, "also clean up tasks created longer ago than this")
	dryRun := fs.Bool("dry-run", false, "print what would be cleaned up, change nothing")
	fs.Parse(args)
	entries, err := os.ReadDir(filepath.Join(dir, "tasks"))
	if err != nil {
		fmt.Fprintf(os.Stderr, "error: read tasks dir: %v\n", err)
		return 2
	}
	now := time.Now()
	failed := 0
	for _, e := range entries {
		if !e.IsDir() {
			continue
		}
		tdir := filepath.Join(dir, "tasks", e.Name())
		raw, err := os.ReadFile(filepath.Join(tdir, "task.json"))
		if err != nil {
			continue
		}
		var t task
		if json.Unmarshal(raw, &t) != nil || t.ID != e.Name() || t.GithubRepo == "" {
			continue
		}
		state, lastTS := sweepState(tdir)
		created, _ := time.Parse("2006-01-02 15:04 MST", t.Created)
		if !sweepDecision(state, lastTS, created, now, *older) {
			continue
		}
		if *dryRun {
			fmt.Printf("would cleanup %s (state %s)\n", t.ID, state)
			continue
		}
		fmt.Printf("cleanup %s (state %s)\n", t.ID, state)
		if code := cmdCleanup(t.ID); code != 0 {
			failed = code
		}
	}
	return failed
}

// sweepState reads events.jsonl directly (format in LIFECYCLE.md) and returns
// the current state and the last event's timestamp. Deliberately named
// sweepState — not readEvents/deriveState — so it cannot collide with the
// server-side parcel. Missing or unparseable events give ("", zero time) and
// the decision falls back to the task's Created age.
func sweepState(tdir string) (string, time.Time) {
	raw, err := os.ReadFile(filepath.Join(tdir, "events.jsonl"))
	if err != nil {
		return "", time.Time{}
	}
	state := ""
	progressed := false // a progress event came after the last real state
	var last time.Time
	for _, line := range strings.Split(string(raw), "\n") {
		if strings.TrimSpace(line) == "" {
			continue
		}
		var ev struct {
			Timestamp time.Time `json:"ts"`
			State     string    `json:"state"`
		}
		if json.Unmarshal([]byte(line), &ev) != nil {
			continue
		}
		if ev.Timestamp.After(last) {
			last = ev.Timestamp
		}
		switch ev.State {
		case "":
			continue
		case "progress":
			progressed = true
		default:
			state, progressed = ev.State, false
		}
	}
	if progressed {
		state = "progress"
	}
	return state, last
}

// sweepDecision is the pure core of cmdSweep (table-tested): a task with a
// GitHub repo gets cleaned up when the harness picked it up, when it finished
// more than 24 h ago, or when it is older than the sweep horizon. Unparseable
// timestamps (zero) make that rule a no-op, so a corrupt events.jsonl never
// destroys a young task.
func sweepDecision(state string, lastTS, created, now time.Time, older time.Duration) bool {
	if state == "picked_up" {
		return true
	}
	if (state == "completed" || state == "failed") && !lastTS.IsZero() && now.Sub(lastTS) > 24*time.Hour {
		return true
	}
	return !created.IsZero() && now.Sub(created) > older
}

// ghRepoGone reports whether a failed `gh repo delete` actually means the
// repo is already absent (manual deletion, a cleanup that crashed after the
// delete but before task.json was saved, a double sweep). Cleanup and sweep
// stay idempotent; anything else (auth, network) stays a hard error.
func ghRepoGone(out string) bool {
	s := strings.ToLower(out)
	return strings.Contains(s, "not found") ||
		strings.Contains(s, "could not resolve to a repository") ||
		strings.Contains(s, "http 404")
}
