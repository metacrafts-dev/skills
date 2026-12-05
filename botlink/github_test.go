// github_test.go — parcel P3 tests for the export tree and the sweep.
// These tests never run gh and never create GitHub repos: writeExportTree and
// cmdSweep -dry-run are pure local filesystem work.
package main

import (
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// p3FixtureSnapshot includes the two hostile paths the export must skip:
// a "../evil" escape and a ".git/config" entry.
const p3FixtureSnapshot = `================
File: cmd/app/main.go
================
package main

func main() {}

================
File: internal/util/util.go
================
package util

================
File: .git/config
================
[core]
	repositoryformatversion = 0

================
File: ../evil
================
should not land anywhere

================
File: .git
================
tricky bare .git entry

================
File: docs/notes.md
================
plain notes
`

func TestWriteExportTree(t *testing.T) {
	// writeExportTree now reads the base through taskBase(t.ID), which
	// resolves the task dir from the global dir: testEnv pins it (and
	// isolates the base cache). The fixture has no base.tar.gz, so
	// taskBase takes the old-task path and parses the snapshot itself —
	// the export carries the snapshot text.
	root := testEnv(t)
	id := "20260101-demo-abcd"
	tdir := filepath.Join(root, "tasks", id)
	if err := os.MkdirAll(tdir, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(tdir, "snapshot.txt"), []byte(p3FixtureSnapshot), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(tdir, "prompt.md"), []byte("do the thing\n"), 0o644); err != nil {
		t.Fatal(err)
	}

	dst := filepath.Join(root, "export")
	tk := task{ID: id, Title: "Demo Task", Token: "0123456789abcdef0123456789abcdef", BaseSHA: "abc1234"}
	if err := writeExportTree(dst, tk, tdir); err != nil {
		t.Fatalf("writeExportTree: %v", err)
	}

	// good files written as the real tree
	b, err := os.ReadFile(filepath.Join(dst, "cmd", "app", "main.go"))
	if err != nil || !strings.Contains(string(b), "package main") {
		t.Errorf("cmd/app/main.go wrong (err %v, body %q)", err, string(b))
	}
	if b, err = os.ReadFile(filepath.Join(dst, "docs", "notes.md")); err != nil || !strings.Contains(string(b), "plain notes") {
		t.Errorf("docs/notes.md wrong (err %v)", err)
	}

	// hostile paths skipped
	if _, err := os.Stat(filepath.Join(dst, ".git")); err == nil {
		t.Error(".git must not exist in the export tree")
	}
	if _, err := os.Stat(filepath.Join(root, "evil")); err == nil {
		t.Error("../evil escaped the export directory")
	}

	// PROMPT.md carries the prompt
	if b, err = os.ReadFile(filepath.Join(dst, "PROMPT.md")); err != nil || string(b) != "do the thing\n" {
		t.Errorf("PROMPT.md wrong (err %v, body %q)", err, string(b))
	}

	// README explains the work and never carries the token or the link
	rb, err := os.ReadFile(filepath.Join(dst, "README.md"))
	if err != nil {
		t.Fatalf("read README.md: %v", err)
	}
	for _, want := range []string{"Demo Task", "abc1234", "PROMPT.md", "apply_edits", "pull request", "30 tool calls"} {
		if !strings.Contains(string(rb), want) {
			t.Errorf("README missing %q", want)
		}
	}
	if strings.Contains(string(rb), tk.Token) {
		t.Error("README leaks the task token")
	}
	if strings.Contains(string(rb), "/t/") || strings.Contains(string(rb), "http") {
		t.Error("README seems to contain a task link")
	}

	// B1: a title carrying a secret aborts the export before anything is written
	dst2 := filepath.Join(root, "export-secret")
	leak := task{ID: "20260101-leak-abcd", Title: "rotate key ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234 now", BaseSHA: "abc1234"}
	err = writeExportTree(dst2, leak, tdir)
	if err == nil {
		t.Fatal("writeExportTree accepted a secret-bearing title")
	}
	if !strings.Contains(err.Error(), "secret pattern") {
		t.Errorf("wrong abort reason: %v", err)
	}
	if _, err := os.Stat(filepath.Join(dst2, "README.md")); !os.IsNotExist(err) {
		t.Error("README.md must not exist after a secret abort")
	}
	if _, err := os.Stat(filepath.Join(dst2, "PROMPT.md")); !os.IsNotExist(err) {
		t.Error("nothing must be written after a secret abort")
	}
}

// TestWriteExportTreeExactBytes pins the exact-byte export: the exported
// path SET comes from parseSnapshot (only swept files), the CONTENT of each
// path from base.tar.gz when the base has it, else the snapshot text. The
// base here has an extra file the snapshot never swept (must not be
// exported) and a keep.txt whose bytes differ from the snapshot text (and
// lack the trailing newline repomix-style content always carries) — the
// export must carry the base bytes, byte for byte.
func TestWriteExportTreeExactBytes(t *testing.T) {
	root := testEnv(t)
	id := "20260103-exact-abcd"
	tdir := filepath.Join(root, "tasks", id)
	if err := os.MkdirAll(tdir, 0o755); err != nil {
		t.Fatal(err)
	}

	// the base repo: keep.txt differs from the snapshot text and has no
	// trailing newline; extra.txt is not in the snapshot at all
	repo := filepath.Join(root, "repo")
	if err := os.MkdirAll(repo, 0o755); err != nil {
		t.Fatal(err)
	}
	if out, err := gitRun(repo, "init", "-q"); err != nil {
		t.Fatalf("git init: %v: %s", err, out)
	}
	gitRun(repo, "config", "user.email", "t@t")
	gitRun(repo, "config", "user.name", "t")
	if err := os.WriteFile(filepath.Join(repo, "keep.txt"), []byte("base body"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(repo, "extra.txt"), []byte("never swept\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if out, err := gitRun(repo, "add", "-A"); err != nil {
		t.Fatalf("git add: %v: %s", err, out)
	}
	if out, err := gitRun(repo, "commit", "-q", "-m", "base"); err != nil {
		t.Fatalf("git commit: %v: %s", err, out)
	}
	sha, err := gitRun(repo, "rev-parse", "HEAD")
	if err != nil {
		t.Fatalf("git rev-parse: %v: %s", err, sha)
	}
	commit := strings.TrimSpace(sha)
	if err := writeGitArchive(repo, commit, filepath.Join(tdir, "base.tar.gz")); err != nil {
		t.Fatalf("writeGitArchive: %v", err)
	}

	// the snapshot: keep.txt with different (lossy repomix) text and
	// fromsnap.txt, which the base lacks — only these two may be exported
	snapshot := `================
File: keep.txt
================
snap body
================
File: fromsnap.txt
================
snap only
`
	if err := os.WriteFile(filepath.Join(tdir, "snapshot.txt"), []byte(snapshot), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(tdir, "prompt.md"), []byte("do it\n"), 0o644); err != nil {
		t.Fatal(err)
	}

	dst := filepath.Join(root, "export")
	tk := task{ID: id, Title: "Exact Bytes", Token: "0123456789abcdef0123456789abcdef", BaseSHA: commit}
	if err := writeExportTree(dst, tk, tdir); err != nil {
		t.Fatalf("writeExportTree: %v", err)
	}

	// the base bytes win over the snapshot text, byte for byte
	b, err := os.ReadFile(filepath.Join(dst, "keep.txt"))
	if err != nil || string(b) != "base body" {
		t.Errorf("keep.txt = %q (err %v), want the exact base bytes %q", string(b), err, "base body")
	}
	// a snapshot path missing from the base exports its snapshot content
	if b, err = os.ReadFile(filepath.Join(dst, "fromsnap.txt")); err != nil || string(b) != "snap only\n" {
		t.Errorf("fromsnap.txt = %q (err %v), want the snapshot content %q", string(b), err, "snap only\n")
	}
	// the base's extra file was never swept: never exported
	if _, err := os.Stat(filepath.Join(dst, "extra.txt")); !os.IsNotExist(err) {
		t.Error("extra.txt (in base, not in snapshot) must not be exported")
	}
	// the task's own archive never rides along
	if _, err := os.Stat(filepath.Join(dst, "base.tar.gz")); !os.IsNotExist(err) {
		t.Error("base.tar.gz must not be copied into the export")
	}
	// the swept-only README and prompt still go out
	if _, err := os.Stat(filepath.Join(dst, "README.md")); err != nil {
		t.Errorf("README.md missing: %v", err)
	}
	if b, err = os.ReadFile(filepath.Join(dst, "PROMPT.md")); err != nil || string(b) != "do it\n" {
		t.Errorf("PROMPT.md wrong (err %v, body %q)", err, string(b))
	}
}

func TestSecretHit(t *testing.T) {
	for _, s := range []string{
		"ghp_abcdefghijklmnopqrstuvwx1234",
		"github_pat_ABCDEFGHIJKLMNOPQRSTUV_1234567890",
		"AKIAIOSFODNN7EXAMPLE",
		"xoxb-123456789-abcdefghij",
		"-----BEGIN RSA PRIVATE KEY-----",
	} {
		if secretHit([]byte("prefix "+s+" suffix")) == nil {
			t.Errorf("secretHit missed %q", s)
		}
	}
	if secretHit([]byte("perfectly innocent prompt text\nno keys here\n")) != nil {
		t.Error("secretHit false positive on clean text")
	}
}

// TestErrText pins the S1 fix: gh reports errors on stderr while run()'s
// Output() captures stdout only — errText must rejoin the two streams. Uses a
// plain failing shell command shaped like a gh call; never runs gh itself.
func TestErrText(t *testing.T) {
	out, err := exec.Command("sh", "-c", "echo stdout-line; echo stderr-line >&2; exit 1").Output()
	if err == nil || len(out) == 0 {
		t.Fatalf("fixture broken: out=%q err=%v", out, err)
	}
	got := errText(string(out), err)
	if !strings.Contains(got, "stdout-line") || !strings.Contains(got, "stderr-line") {
		t.Errorf("errText lost a stream: %q", got)
	}
	if got := errText("stdout-line\n", nil); got != "stdout-line\n" {
		t.Errorf("errText with nil error = %q, want passthrough", got)
	}
}

func TestExportPathOK(t *testing.T) {
	bad := []string{"", "/abs", "../evil", "a/../b", "..", ".", ".git", ".git/config",
		"foo/.git/config", "sub/.git/HEAD",
		"a//b", "a/./b", "a/", `win\path`, "null\x00byte"}
	for _, p := range bad {
		if exportPathOK(p) {
			t.Errorf("exportPathOK(%q) = true, want false", p)
		}
	}
	good := []string{"main.go", "cmd/app/main.go", "docs/read me.md", "a/b/c/d.txt"}
	for _, p := range good {
		if !exportPathOK(p) {
			t.Errorf("exportPathOK(%q) = false, want true", p)
		}
	}
}

func TestSweepDecision(t *testing.T) {
	now := time.Date(2026, 12, 5, 12, 0, 0, 0, time.UTC)
	ago := func(h int) time.Time { return now.Add(-time.Duration(h) * time.Hour) }
	older := 72 * time.Hour
	cases := []struct {
		name    string
		state   string
		lastTS  time.Time
		created time.Time
		want    bool
	}{
		{"picked_up cleans regardless of age", "picked_up", ago(0), ago(1), true},
		{"fresh created stays", "created", ago(0), ago(1), false},
		{"delivered stays", "delivered", ago(0), ago(1), false},
		{"progress stays", "progress", ago(0), ago(1), false},
		{"completed recent stays", "completed", ago(2), ago(3), false},
		{"completed >24h cleans", "completed", ago(25), ago(30), true},
		{"failed >24h cleans", "failed", ago(25), ago(30), true},
		{"completed without ts falls back to age", "completed", time.Time{}, ago(1), false},
		{"older than horizon cleans", "", ago(0), ago(73), true},
		{"just under horizon stays", "", ago(0), ago(71), false},
		{"exactly at horizon stays", "", ago(0), ago(72), false},
		{"zero created never age-cleans", "", ago(0), time.Time{}, false},
		{"picked_up beats zero timestamps", "picked_up", time.Time{}, time.Time{}, true},
	}
	for _, c := range cases {
		if got := sweepDecision(c.state, c.lastTS, c.created, now, older); got != c.want {
			t.Errorf("%s: sweepDecision(%q, ...) = %v, want %v", c.name, c.state, got, c.want)
		}
	}
}

func TestSweepState(t *testing.T) {
	dir := t.TempDir()
	if st, ts := sweepState(dir); st != "" || !ts.IsZero() {
		t.Errorf("missing events.jsonl: got (%q, %v), want empty", st, ts)
	}

	lines := `{"ts":"2026-12-04T10:00:00Z","state":"created","who":"h","note":"","pct":-1}
{"ts":"2026-12-04T11:00:00Z","state":"completed","who":"neon","note":"done","pct":100}
{"ts":"2026-12-04T11:01:00Z","state":"progress","who":"neon","note":"lost","pct":99}
`
	if err := os.WriteFile(filepath.Join(dir, "events.jsonl"), []byte(lines), 0o644); err != nil {
		t.Fatal(err)
	}
	st, ts := sweepState(dir)
	if st != "progress" { // a progress event came after completed
		t.Errorf("state = %q, want progress", st)
	}
	if want := time.Date(2026, 12, 4, 11, 1, 0, 0, time.UTC); !ts.Equal(want) {
		t.Errorf("lastTS = %v, want %v", ts, want)
	}

	dir2 := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir2, "events.jsonl"),
		[]byte(`{"ts":"2026-12-04T11:00:00Z","state":"picked_up","who":"h","note":"","pct":-1}`+"\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if st, _ = sweepState(dir2); st != "picked_up" {
		t.Errorf("state = %q, want picked_up", st)
	}
}

func TestCmdSweepDryRun(t *testing.T) {
	root := t.TempDir()
	tasks := filepath.Join(root, "tasks")
	old := filepath.Join(tasks, "20260101-old-abcd")
	fresh := filepath.Join(tasks, "20260102-fresh-abcd")
	norepo := filepath.Join(tasks, "20260103-norepo-abcd")
	for _, d := range []string{old, fresh, norepo} {
		if err := os.MkdirAll(d, 0o755); err != nil {
			t.Fatal(err)
		}
	}
	write := func(dir, body string) {
		t.Helper()
		if err := os.WriteFile(filepath.Join(dir, "task.json"), []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	write(old, `{"id":"20260101-old-abcd","title":"old","token":"x","created":"2026-01-01 10:00 UTC","repo":"r","github_repo":"metacrafts-dev/old-aaaa"}`)
	// fresh = created an hour ago, so only its state keeps it alive
	freshCreated := time.Now().Add(-time.Hour).Format("2006-01-02 15:04 MST")
	write(fresh, `{"id":"20260102-fresh-abcd","title":"fresh","token":"x","created":"`+freshCreated+`","repo":"r","github_repo":"metacrafts-dev/fresh-bbbb"}`)
	write(norepo, `{"id":"20260103-norepo-abcd","title":"norepo","token":"x","created":"`+freshCreated+`","repo":"r"}`)
	if err := os.WriteFile(filepath.Join(old, "events.jsonl"),
		[]byte(`{"ts":"2026-12-04T11:00:00Z","state":"picked_up","who":"h","note":"","pct":-1}`+"\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(fresh, "events.jsonl"),
		[]byte(`{"ts":"2026-12-04T11:00:00Z","state":"started","who":"neon","note":"","pct":10}`+"\n"), 0o644); err != nil {
		t.Fatal(err)
	}

	saved := dir
	dir = root
	defer func() { dir = saved }()

	out := p3CaptureStdout(t, func() {
		if code := cmdSweep([]string{"-dry-run"}); code != 0 {
			t.Errorf("cmdSweep -dry-run exit = %d, want 0", code)
		}
	})
	if !strings.Contains(out, "would cleanup 20260101-old-abcd (state picked_up)") {
		t.Errorf("output missing picked_up task: %q", out)
	}
	if strings.Contains(out, "fresh") || strings.Contains(out, "norepo") {
		t.Errorf("sweep touched a task it must not: %q", out)
	}
	// dry run changed nothing: the picked_up task still has its repo
	b, err := os.ReadFile(filepath.Join(old, "task.json"))
	if err != nil || !strings.Contains(string(b), "github_repo") {
		t.Errorf("dry run modified task.json (err %v, body %q)", err, string(b))
	}
}

// p3CaptureStdout runs f and returns what it printed to stdout.
func p3CaptureStdout(t *testing.T, f func()) string {
	t.Helper()
	old := os.Stdout
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatalf("pipe: %v", err)
	}
	os.Stdout = w
	done := make(chan string, 1)
	go func() {
		var b strings.Builder
		io.Copy(&b, r)
		done <- b.String()
	}()
	f()
	w.Close()
	os.Stdout = old
	return <-done
}
