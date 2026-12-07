// botlink — private per-task links that expose a prompt, a repomix code snapshot,
// and accept posted git diffs from external coding bots (Neon/Spark).
//
// One static binary, stdlib only. Tasks live in BOTLINK_DIR/tasks/<id>/ and are
// synced to a storage-box path via rclone so two instances (old/new VPS) see the
// same tasks.
//
// Usage:
//
//	botlink create -title "..." [-desc "..."] -prompt FILE -repo PATH [-sha REF]
//	botlink serve
//	botlink sweep [-older 72h] [-dry-run]
package main

import (
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"html"
	"io"
	"log"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

var (
	dir     = env("BOTLINK_DIR", "/opt/botlink/data")
	bind    = env("BOTLINK_BIND", "127.0.0.1")
	port    = env("BOTLINK_PORT", "8791")
	remote  = os.Getenv("BOTLINK_REMOTE") // rclone remote:path; empty = no sync
	npx     = env("BOTLINK_NPX", "npx")
	adminTk = os.Getenv("BOTLINK_ADMIN_TOKEN")
	// the admin key is optional: only BOTLINK_ADMIN_AUTH=on enforces it
	adminAuth = os.Getenv("BOTLINK_ADMIN_AUTH") == "on"
	publicURL = strings.TrimRight(env("BOTLINK_PUBLIC_URL", "https://botlink.bitrails.dev"), "/")
	maxBody   = int64(64) << 20
)

func env(k, def string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return def
}

// Secrets that must never ride inside a published snapshot (short, high-signal).
var secretPats = []*regexp.Regexp{
	regexp.MustCompile(`AKIA[0-9A-Z]{16}`),
	regexp.MustCompile(`gh[pousr]_[A-Za-z0-9]{20,}`),
	regexp.MustCompile(`github_pat_[A-Za-z0-9_]{20,}`),
	regexp.MustCompile(`xox[baprs]-[A-Za-z0-9-]{10,}`),
	regexp.MustCompile(`-----BEGIN [A-Z ]*PRIVATE KEY-----`),
}

type task struct {
	ID           string `json:"id"`
	Title        string `json:"title"`
	Description  string `json:"description"`
	Token        string `json:"token"`
	Created      string `json:"created"`
	Repo         string `json:"repo"`
	BaseSHA      string `json:"base_sha"`
	GithubRepo   string `json:"github_repo,omitempty"`   // scenario 2: short-lived export repo
	HarvestedPRs []int  `json:"harvested_prs,omitempty"` // PRs already pulled into diffs/
}

func run(cmd string, args ...string) (string, error) {
	out, err := exec.Command(cmd, args...).Output()
	return string(out), err
}

func slugify(title string) string {
	s := regexp.MustCompile(`[^a-z0-9]+`).ReplaceAllString(strings.ToLower(title), "-")
	s = strings.Trim(s, "-")
	if len(s) > 48 {
		s = s[:48]
	}
	if s == "" {
		s = "task"
	}
	return s
}

func remoteDir(id string) string {
	if remote == "" {
		return ""
	}
	return remote + "/tasks/" + id
}

// ---- storage-box sync, hardened against a public internet (review B1/m3/m5) ----
//
// Unauthenticated requests can name arbitrary well-formed ids, so syncDown must
// never fork rclone per request: a global semaphore caps concurrent copies, a
// single-flight map collapses same-id concurrent waits, misses are remembered
// only when rclone itself succeeded, and the pull goes to a temp dir that is
// renamed into place only when task.json arrived (no partial tasks, no empty dirs).
// rcFlags bounds every rclone run: a dead storage box must fail fast and be
// logged, never hang the HTTP request waiting on it. Kept after the positional
// args so arg-position-sensitive stubs and scripts keep working.
var rcFlags = []string{"--contimeout", "5s", "--timeout", "20s", "--retries", "1", "--low-level-retries", "2"}

var (
	syncSem  = make(chan struct{}, 2)     // host-wide rclone slots
	syncMu   sync.Mutex                   // guards inflight + missTTL
	inflight = map[string]chan struct{}{} // closed when the copy for that id finished
	missTTL  = map[string]time.Time{}     // ids that truly have nothing remote
	tokPath  = regexp.MustCompile(`^(/t/[^/]+/)[0-9a-f]{32}`)
)

func missCached(id string) bool {
	syncMu.Lock()
	defer syncMu.Unlock()
	t, ok := missTTL[id]
	return ok && time.Since(t) < 5*time.Minute
}

// syncDown pulls a task from the storage box if we do not have it locally.
func syncDown(id string) {
	rd := remoteDir(id)
	if rd == "" {
		return
	}
	if _, err := os.Stat(filepath.Join(dir, "tasks", id, "task.json")); err == nil {
		return
	}
	if missCached(id) {
		return
	}
	syncMu.Lock()
	if done, ok := inflight[id]; ok {
		syncMu.Unlock()
		<-done // another request is already copying; wait, then re-check
		return
	}
	done := make(chan struct{})
	inflight[id] = done
	syncMu.Unlock()
	defer func() {
		syncMu.Lock()
		delete(inflight, id)
		close(done)
		syncMu.Unlock()
	}()

	syncSem <- struct{}{}
	tmp, _ := os.MkdirTemp(filepath.Join(dir), "pull-*")
	err := exec.Command("rclone", append([]string{"copy", rd, tmp}, rcFlags...)...).Run()
	<-syncSem
	_, statErr := os.Stat(filepath.Join(tmp, "task.json"))
	switch {
	case err != nil:
		log.Printf("sync down %s: %v", id, err) // transient: do NOT cache the miss
		os.RemoveAll(tmp)                       // a failed copy must not leave pull-* litter
	case statErr == nil:
		os.Rename(tmp, filepath.Join(dir, "tasks", id))
	default:
		os.RemoveAll(tmp) // nothing remote for this id: remember it
		syncMu.Lock()
		if len(missTTL) > 4096 {
			for k, t := range missTTL { // evict oldest half, keep the cache useful
				if time.Since(t) > time.Minute {
					delete(missTTL, k)
				}
			}
			if len(missTTL) > 4096 {
				missTTL = map[string]time.Time{}
			}
		}
		missTTL[id] = time.Now()
		syncMu.Unlock()
	}
}

// syncArgs builds the rclone argument list that pushes src to dst: copyto for
// a single file (dst is the exact remote path — plain copy would nest the file
// as dst/<basename>/<basename>), copy for a directory (dst is its parent).
func syncArgs(src, dst string, isFile bool) []string {
	if isFile {
		return []string{"copyto", src, dst}
	}
	return []string{"copy", src, dst}
}

func syncUp(id, sub string) {
	rd := remoteDir(id)
	if rd == "" {
		return
	}
	src := filepath.Join(dir, "tasks", id)
	dst := rd
	if sub != "" {
		src = filepath.Join(src, sub)
		dst = rd + "/" + sub
	}
	isFile := false
	if st, err := os.Stat(src); err == nil {
		isFile = st.Mode().IsRegular()
	}
	if err := exec.Command("rclone", append(syncArgs(src, dst, isFile), rcFlags...)...).Run(); err != nil {
		log.Printf("sync up %s/%s: %v", id, sub, err)
	}
}

func tokenHex(plain string) string {
	h := sha256.Sum256([]byte(plain))
	return hex.EncodeToString(h[:])
}

// loadTask validates id+token and returns the task; nil when unknown or wrong token.
// The id in task.json must equal the URL id: that file is synced from other
// boxes and must never steer filesystem access elsewhere (review M1).
func loadTask(id, token string) *task {
	if !regexp.MustCompile(`^[0-9a-z][0-9a-z-]*$`).MatchString(id) {
		return nil
	}
	if !regexp.MustCompile(`^[0-9a-f]{32}$`).MatchString(token) {
		return nil
	}
	syncDown(id)
	raw, err := os.ReadFile(filepath.Join(dir, "tasks", id, "task.json"))
	if err != nil {
		return nil
	}
	var t task
	if json.Unmarshal(raw, &t) != nil {
		return nil
	}
	if t.ID != id {
		return nil
	}
	if subtle.ConstantTimeCompare([]byte(tokenHex(token)), []byte(tokenHex(t.Token))) != 1 {
		return nil
	}
	return &t
}

func newToken() string {
	b := make([]byte, 16)
	rand.Read(b)
	return hex.EncodeToString(b)
}

func cmdCreate(args []string) int {
	fs := flag.NewFlagSet("create", flag.ExitOnError)
	title := fs.String("title", "", "readable task title (required)")
	desc := fs.String("desc", "", "readable description")
	prompt := fs.String("prompt", "", "prompt file path, or - for stdin (required)")
	repo := fs.String("repo", "", "git repository path (required)")
	sha := fs.String("sha", "HEAD", "commit to snapshot")
	source := fs.String("source", "", "source session name (required)")
	root := fs.String("root", "", "root dir recorded in meta.json (default: -repo)")
	model := fs.String("model", "", "model hint recorded in meta.json")
	github := fs.Bool("github", true, "also publish a short-lived GitHub repo (scenario 2; -github=false opts out)")
	fs.Parse(args)
	if *title == "" || *prompt == "" || *repo == "" || *source == "" {
		fs.Usage()
		return 2
	}
	if *root == "" {
		*root = *repo
	}
	// -source lands in the created event's who, so it gets the who rule too.
	src, srcOK := validWho(*source)
	if !srcOK {
		fmt.Fprintf(os.Stderr, "error: bad -source %q: must be [a-z0-9._-]{1,40} after lowercasing\n", *source)
		return 2
	}
	if remote == "" {
		fmt.Fprintln(os.Stderr, "error: BOTLINK_REMOTE is empty; cross-box sync would be off")
		return 2
	}

	resolved, err := run("git", "-C", *repo, "rev-parse", *sha)
	if err != nil {
		fmt.Fprintf(os.Stderr, "error: cannot resolve %s: %v\n", *sha, err)
		return 2
	}
	commit := strings.TrimSpace(resolved)

	// repomix from a clean temp checkout of exactly that SHA: no local dirt, no untracked files.
	tmp, _ := os.MkdirTemp("", "botlink-*")
	defer os.RemoveAll(tmp)
	work := filepath.Join(tmp, "w")
	if err := exec.Command("git", "clone", "--quiet", "--no-hardlinks", *repo, work).Run(); err != nil {
		fmt.Fprintf(os.Stderr, "error: clone failed: %v\n", err)
		return 2
	}
	if err := exec.Command("git", "-C", work, "checkout", "--quiet", commit).Run(); err != nil {
		fmt.Fprintf(os.Stderr, "error: checkout %s failed: %v\n", commit, err)
		return 2
	}
	snapshot, err := run(npx, "-y", "repomix", work, "--stdout", "--style", "plain")
	if err != nil {
		fmt.Fprintf(os.Stderr, "error: repomix failed: %v\n", err)
		return 2
	}
	if pat := secretHit([]byte(snapshot)); pat != nil {
		fmt.Fprintf(os.Stderr, "error: secret pattern %s found in snapshot; refusing to publish\n", pat)
		return 3
	}

	var promptBody []byte
	if *prompt == "-" {
		promptBody, err = io.ReadAll(os.Stdin)
	} else {
		promptBody, err = os.ReadFile(*prompt)
	}
	if err != nil {
		fmt.Fprintf(os.Stderr, "error: read prompt: %v\n", err)
		return 2
	}
	if pat := secretHit(promptBody); pat != nil {
		fmt.Fprintf(os.Stderr, "error: secret pattern %s found in prompt; refusing to publish\n", pat)
		return 3
	}

	// The 4-hex suffix keeps two boxes creating the same title on the same day
	// from colliding cross-box (review m6).
	suf := newToken()[:4]
	id := time.Now().Format("20060102") + "-" + slugify(*title) + "-" + suf
	tdir := filepath.Join(dir, "tasks", id)
	if _, err := os.Stat(tdir); err == nil {
		fmt.Fprintf(os.Stderr, "error: task %s already exists\n", id)
		return 2
	}
	write := func(rel string, data []byte) bool {
		if err := os.WriteFile(filepath.Join(tdir, rel), data, 0o644); err != nil {
			fmt.Fprintf(os.Stderr, "error: write %s: %v\n", rel, err)
			return false
		}
		return true
	}
	os.MkdirAll(filepath.Join(tdir, "diffs"), 0o755)
	// Exact base bytes for the edits/draft machinery: a git archive of the
	// pinned commit from the clean clone (base.tar.gz; never served over
	// HTTP). Written before the chown so the recursive chown covers it.
	if err := writeGitArchive(work, commit, filepath.Join(tdir, "base.tar.gz")); err != nil {
		os.Remove(filepath.Join(tdir, "base.tar.gz"))
		fmt.Fprintf(os.Stderr, "error: write base archive: %v\n", err)
		return 2
	}
	// The CLI usually runs as root but the serving process runs as the
	// unprivileged "botlink" user; without this chown the service cannot
	// write posted diffs into CLI-created tasks.
	if os.Geteuid() == 0 {
		if err := exec.Command("chown", "-R", "botlink:botlink", tdir).Run(); err != nil {
			fmt.Fprintf(os.Stderr, "warning: chown failed (service may not write diffs): %v\n", err)
		}
	}
	t := task{ID: id, Title: *title, Description: *desc, Token: newToken(),
		Created: time.Now().Format("2006-01-02 15:04 MST"),
		Repo:    filepath.Base(*repo), BaseSHA: commit}
	raw, _ := json.MarshalIndent(t, "", " ")
	if !write("prompt.md", promptBody) || !write("snapshot.txt", []byte(snapshot)) || !write("task.json", raw) {
		return 2
	}
	if err := writeMeta(id, map[string]string{
		"source_session": src,
		"root_dir":       *root,
		"model_hint":     *model,
	}); err != nil {
		fmt.Fprintf(os.Stderr, "error: write meta.json: %v\n", err)
		return 2
	}
	if err := appendEvent(id, event{State: "created", Who: src, Pct: -1}); err != nil {
		fmt.Fprintf(os.Stderr, "error: append created event: %v\n", err)
		return 2
	}
	// The serving process (user botlink) appends to events.jsonl later; the
	// CLI usually runs as root, so hand the file over like the task dir above.
	if os.Geteuid() == 0 {
		if err := exec.Command("chown", "botlink:botlink", filepath.Join(tdir, "events.jsonl")).Run(); err != nil {
			fmt.Fprintf(os.Stderr, "warning: chown events.jsonl failed: %v\n", err)
		}
	}
	if *github {
		// publishGithub reads prompt.md/snapshot.txt from tdir, so it must run
		// after the writes above; saveTask then records the repo name.
		gr, err := publishGithub(t, tdir)
		if err != nil {
			if gr != "" { // the repo was created: don't strand an empty public orphan
				if dout, derr := run("gh", "repo", "delete", gr, "--yes"); derr != nil && !ghRepoGone(errText(dout, derr)) {
					fmt.Fprintf(os.Stderr, "warning: delete of half-published repo %s: %v: %s\n", gr, derr, dout)
				}
			}
			fmt.Fprintf(os.Stderr, "error: github publish failed (task kept locally): %v\n", err)
			return 2
		}
		t.GithubRepo = gr
		if err := saveTask(&t); err != nil {
			fmt.Fprintf(os.Stderr, "error: save task.json: %v (github repo %s is live; delete manually)\n", err, gr)
			return 2
		}
	}
	syncUp(id, "")
	fmt.Printf("created %s\n", id)
	fmt.Printf("link: http://HOST:%s/t/%s/%s\n", port, id, t.Token)
	fmt.Printf("wait: curl -s \"http://127.0.0.1:%s/t/%s/%s/wait?timeout=14400\"\n", port, id, t.Token)
	if t.GithubRepo != "" {
		fmt.Printf("github: https://github.com/%s (short-lived; delete with: botlink cleanup %s)\n",
			t.GithubRepo, id)
	}
	return 0
}

// ---- scenario 2: short-lived GitHub export repo for bots with a GitHub
// integration but no usable web fetch (Gemini/Neon). Operator-side only: these
// commands run from the CLI as the gh-authenticated user, never inside serve.

const ghOwner = "metacrafts-dev"

func publishGithub(t task, tdir string) (string, error) {
	name := ghOwner + "/" + t.ID
	// unguessable suffix: the repo is public while it exists
	suffix := newToken()[:4]
	name = name + "-" + suffix
	if out, err := run("gh", "repo", "create", name, "--public",
		"--description", "bot task export (short-lived)"); err != nil {
		return "", fmt.Errorf("gh repo create: %v: %s", err, out)
	}
	tmp, _ := os.MkdirTemp("", "botlink-gh-*")
	defer os.RemoveAll(tmp)
	for _, c := range [][]string{
		{"git", "init", "-q"}, {"git", "config", "user.email", "botlink@localhost"},
		{"git", "config", "user.name", "botlink"},
	} {
		if out, err := run2(tmp, c[0], c[1:]...); err != nil {
			return name, fmt.Errorf("%v: %s", err, out)
		}
	}
	if err := writeExportTree(tmp, t, tdir); err != nil {
		return name, err
	}
	for _, c := range [][]string{{"git", "add", "."}, {"git", "commit", "-qm", "bot task export"},
		{"git", "branch", "-M", "main"}} {
		if out, err := run2(tmp, c[0], c[1:]...); err != nil {
			return name, fmt.Errorf("%v: %s", err, out)
		}
	}
	if out, err := run2(tmp, "git", "remote", "add", "origin", "git@github.com:"+name+".git"); err != nil {
		return name, fmt.Errorf("%v: %s", err, out)
	}
	if out, err := run2(tmp, "git", "push", "-q", "origin", "main"); err != nil {
		return name, fmt.Errorf("push: %v: %s", err, out)
	}
	return name, nil
}

func run2(dir, cmd string, args ...string) (string, error) {
	c := exec.Command(cmd, args...)
	c.Dir = dir
	out, err := c.CombinedOutput()
	return string(out), err
}

func mustRead(p string) []byte {
	b, _ := os.ReadFile(p)
	return b
}

func loadTaskByID(id string) (*task, error) {
	if !regexp.MustCompile(`^[0-9a-z][0-9a-z-]*$`).MatchString(id) {
		return nil, fmt.Errorf("bad id")
	}
	syncDown(id)
	raw, err := os.ReadFile(filepath.Join(dir, "tasks", id, "task.json"))
	if err != nil {
		return nil, err
	}
	var t task
	if json.Unmarshal(raw, &t) != nil || t.ID != id {
		return nil, fmt.Errorf("bad task.json")
	}
	return &t, nil
}

func saveTask(t *task) error {
	raw, err := json.MarshalIndent(t, "", " ")
	if err != nil {
		return err
	}
	return os.WriteFile(filepath.Join(dir, "tasks", t.ID, "task.json"), raw, 0o644)
}

// storePatch is acceptPatch's storage tail without HTTP, for CLI-side writes.
func storePatch(t *task, patch []byte, name string) (string, error) {
	ddir := filepath.Join(dir, "tasks", t.ID, "diffs")
	os.MkdirAll(ddir, 0o755)
	name = nameSan.ReplaceAllString(name, "")
	if len(name) > 40 {
		name = name[:40]
	}
	if name == "" {
		name = "bot"
	}
	for try := 0; ; try++ {
		fname := time.Now().Format("20060102-150405") + "-" + name + ".patch"
		if try > 0 {
			fname = time.Now().Format("20060102-150405") + "-" + name + "-" + newToken()[:4] + ".patch"
		}
		f, err := os.OpenFile(filepath.Join(ddir, fname), os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o644)
		if errors.Is(err, os.ErrExist) {
			continue
		} else if err != nil {
			return "", err
		}
		if _, err := f.Write(patch); err != nil {
			f.Close()
			return "", err
		}
		f.Close()
		return fname, nil
	}
}

// cmdHarvest pulls diffs from the export repo's pull requests into the task.
func cmdHarvest(id string) int {
	t, err := loadTaskByID(id)
	if err != nil {
		fmt.Fprintf(os.Stderr, "error: %v\n", err)
		return 2
	}
	if t.GithubRepo == "" {
		fmt.Fprintln(os.Stderr, "error: task has no github repo (created without --github)")
		return 2
	}
	list, err := run("gh", "pr", "list", "-R", t.GithubRepo, "--json", "number,author,state")
	if err != nil {
		fmt.Fprintf(os.Stderr, "error: gh pr list: %v\n", err)
		return 2
	}
	var prs []struct {
		Number int `json:"number"`
		Author struct {
			Login string `json:"login"`
		} `json:"author"`
		State string `json:"state"`
	}
	if err := json.Unmarshal([]byte(list), &prs); err != nil {
		fmt.Fprintf(os.Stderr, "error: parse pr list: %v\n", err)
		return 2
	}
	done := map[int]bool{}
	for _, n := range t.HarvestedPRs {
		done[n] = true
	}
	pulled := 0
	for _, pr := range prs {
		if done[pr.Number] {
			continue
		}
		diff, err := run("gh", "pr", "diff", fmt.Sprint(pr.Number), "-R", t.GithubRepo)
		if err != nil || diff == "" {
			fmt.Fprintf(os.Stderr, "skip PR %d: %v\n", pr.Number, err)
			continue
		}
		fname, err := storePatch(t, []byte(diff), "pr"+fmt.Sprint(pr.Number)+"-"+pr.Author.Login)
		if err != nil {
			fmt.Fprintf(os.Stderr, "error: store PR %d: %v\n", pr.Number, err)
			return 2
		}
		t.HarvestedPRs = append(t.HarvestedPRs, pr.Number)
		fmt.Printf("harvested PR %d (%s) -> %s\n", pr.Number, pr.Author.Login, fname)
		pulled++
	}
	if pulled > 0 {
		if err := saveTask(t); err != nil {
			fmt.Fprintf(os.Stderr, "error: save task.json: %v\n", err)
			return 2
		}
		syncUp(t.ID, "")
		syncUp(t.ID, "diffs")
	} else {
		fmt.Println("no new PRs")
	}
	return 0
}

// deleteTask removes a task locally and from the storage box. The short-lived
// GitHub repo (if any) is NOT touched: run cleanupTask for that first.
func deleteTask(id string) error {
	if _, err := loadTaskByID(id); err != nil {
		return err
	}
	if err := os.RemoveAll(filepath.Join(dir, "tasks", id)); err != nil {
		return fmt.Errorf("remove local: %w", err)
	}
	if rd := remoteDir(id); rd != "" {
		if err := exec.Command("rclone", append([]string{"purge", rd}, rcFlags...)...).Run(); err != nil {
			fmt.Fprintf(os.Stderr, "warning: remote purge failed: %v\n", err)
		}
	}
	return nil
}

// cmdDelete removes a task locally and from the storage box. The short-lived
// GitHub repo (if any) is NOT touched: run cleanup for that first.
func cmdDelete(id string) int {
	if err := deleteTask(id); err != nil {
		fmt.Fprintf(os.Stderr, "error: %v\n", err)
		return 2
	}
	fmt.Println("deleted", id)
	return 0
}

func firstLine(s string) string {
	for _, line := range strings.Split(s, "\n") {
		line = strings.TrimSpace(line)
		if line != "" {
			if len(line) > 160 {
				return line[:157] + "..."
			}
			return line
		}
	}
	return ""
}

// cleanupTask deletes the short-lived export repo of a task.
func cleanupTask(t *task) error {
	if t.GithubRepo == "" {
		return errors.New("task has no github repo")
	}
	// Idempotent: sweep may race or repeat; a repo that is already gone is fine.
	// gh writes errors to stderr and run() captures stdout only, so match on both.
	if out, err := run("gh", "repo", "delete", t.GithubRepo, "--yes"); err != nil {
		full := errText(out, err)
		if !ghRepoGone(full) {
			msg := firstLine(full)
			if msg == "" {
				msg = err.Error()
			}
			return fmt.Errorf("GitHub repo cleanup failed: %s", msg)
		}
	}
	t.GithubRepo = ""
	if err := saveTask(t); err != nil {
		return fmt.Errorf("save task.json: %w", err)
	}
	syncUp(t.ID, "")
	return nil
}

// cmdCleanup deletes the short-lived export repo of a task.
func cmdCleanup(id string) int {
	t, err := loadTaskByID(id)
	if err != nil {
		fmt.Fprintf(os.Stderr, "error: %v\n", err)
		return 2
	}
	if err := cleanupTask(t); err != nil {
		fmt.Fprintf(os.Stderr, "error: %v\n", err)
		return 2
	}
	fmt.Println("deleted", id)
	return 0
}

const docCSS = `:root{--bg:#f6f8fb;--surface:#fff;--surface-2:#f1f5f9;--text:#0f172a;--text-2:#334155;--muted:#475569;--border:#e2e8f0;--border-strong:#cbd5e1;--accent:#2563eb;--accent-hover:#1d4ed8;--accent-soft:rgba(37,99,235,.08);--accent-border:rgba(37,99,235,.28);--accent-fg:#fff;--code-bg:#f1f5f9;--shadow:0 1px 2px rgba(15,23,42,.04),0 1px 1px rgba(15,23,42,.03);--ring:0 0 0 3px rgba(37,99,235,.25)}
@media (prefers-color-scheme:dark){:root{--bg:#0b0f17;--surface:#131924;--surface-2:#1b2332;--text:#f1f5f9;--text-2:#cbd5e1;--muted:#94a3b8;--border:rgba(148,163,184,.16);--border-strong:rgba(148,163,184,.28);--accent:#60a5fa;--accent-hover:#3b82f6;--accent-soft:rgba(96,165,250,.12);--accent-border:rgba(96,165,250,.34);--accent-fg:#0b0f17;--code-bg:#1b2332;--shadow:0 1px 2px rgba(0,0,0,.35),inset 0 1px 0 rgba(255,255,255,.03);--ring:0 0 0 3px rgba(96,165,250,.3)}}
*,*::before,*::after{box-sizing:border-box}
html,body{margin:0;padding:0;background:var(--bg);color:var(--text);font-family:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;font-size:15px;line-height:1.55;-webkit-font-smoothing:antialiased;-webkit-text-size-adjust:100%}
.svg-sprite{position:absolute;width:0;height:0;overflow:hidden;pointer-events:none}
.ico{width:1.05em;height:1.05em;fill:none;stroke:currentColor;stroke-width:1.85;stroke-linecap:round;stroke-linejoin:round;flex-shrink:0;display:inline-block;vertical-align:-0.15em}
a{color:var(--accent);text-decoration:none}
a:hover{color:var(--accent-hover);text-decoration:underline}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.doc-wrap{max-width:62rem;margin:0 auto;padding:1rem .85rem 3.5rem}
.card{background:var(--surface);border:1px solid var(--border);border-radius:14px;padding:1.15rem;margin-bottom:1rem;box-shadow:var(--shadow)}
h1{font-size:1.4rem;font-weight:700;letter-spacing:-.015em;line-height:1.25;margin:0 0 .5rem;display:flex;align-items:center;gap:.55rem;overflow-wrap:anywhere}
h2{font-size:1.05rem;font-weight:700;letter-spacing:-.01em;margin:1.35rem 0 .5rem;display:flex;align-items:center;gap:.45rem}
.card>h2:first-child{margin-top:0}
h2 .ico,h1 .ico{color:var(--accent)}
p,li{color:var(--text-2);overflow-wrap:anywhere}
ol{padding-left:1.35rem}
li+li{margin-top:.35rem}
code,pre{font-family:ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace}
code{background:var(--code-bg);border:1px solid var(--border);padding:.1em .36em;border-radius:6px;font-size:.85em;color:var(--text);overflow-wrap:anywhere}
pre{background:var(--surface-2);border:1px solid var(--border);border-radius:10px;padding:.85rem 1rem;overflow-x:auto;white-space:pre-wrap;word-break:break-word;font-size:.84rem;line-height:1.55;color:var(--text);margin:.6rem 0}
.callout{display:flex;align-items:flex-start;gap:.6rem;background:var(--accent-soft);border:1px solid var(--accent-border);border-radius:12px;padding:.85rem 1rem;margin-bottom:1rem;color:var(--text)}
.callout .ico{color:var(--accent);margin-top:.15rem}
.meta-line{font-size:.9rem;color:var(--muted);margin:.35rem 0 .75rem}
.diff-form{display:flex;flex-direction:column;gap:.65rem;margin-top:.65rem}
.diff-form textarea{width:100%;max-width:100%;min-height:9rem;padding:.7rem .85rem;border:1px solid var(--border-strong);border-radius:10px;background:var(--bg);color:var(--text);font-family:ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace;font-size:.85rem;line-height:1.5;resize:vertical}
.diff-form input{min-height:44px;padding:.45rem .75rem;border:1px solid var(--border-strong);border-radius:10px;background:var(--bg);color:var(--text);font-size:.92rem;max-width:100%}
.diff-form textarea:focus,.diff-form input:focus{outline:none;border-color:var(--accent);box-shadow:var(--ring)}
.form-row{display:flex;flex-wrap:wrap;align-items:center;gap:.6rem}
.form-row label{display:inline-flex;align-items:center;gap:.45rem;font-size:.9rem;color:var(--text-2);font-weight:600}
.btn,.link-btn{display:inline-flex;align-items:center;justify-content:center;gap:.42rem;min-height:44px;padding:0 .9rem;border-radius:10px;border:1px solid var(--border-strong);background:var(--surface);color:var(--text);font-size:.88rem;font-weight:600;cursor:pointer;text-decoration:none;transition:background-color 140ms ease,border-color 140ms ease,transform 120ms ease}
.btn:hover,.link-btn:hover{background:var(--surface-2);border-color:var(--accent);text-decoration:none}
.btn:active,.link-btn:active{transform:scale(.97)}
.btn-primary{background:var(--accent);border-color:var(--accent);color:var(--accent-fg)}
.btn-primary:hover{background:var(--accent-hover);border-color:var(--accent-hover);color:var(--accent-fg)}
.table-wrap{overflow-x:auto;max-width:100%;margin:.65rem 0}
table{width:100%;border-collapse:collapse;font-size:.88rem}
th{font-size:.76rem;font-weight:700;text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}
td,th{border-bottom:1px solid var(--border);padding:.55rem .65rem;text-align:left;vertical-align:top}
tr:last-child td{border-bottom:0}
@media (min-width:720px){.doc-wrap{padding:1.5rem 1.5rem 4rem}.card{padding:1.4rem}}`

const docIcons = `<svg class="svg-sprite" width="0" height="0" aria-hidden="true">
<symbol id="i-layers" viewBox="0 0 24 24"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/></symbol>
<symbol id="i-link" viewBox="0 0 24 24"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></symbol>
<symbol id="i-prompt" viewBox="0 0 24 24"><path d="M14.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7.5L14.5 2z"/><polyline points="14 2 14 8 20 8"/><line x1="8" y1="13" x2="16" y2="13"/><line x1="8" y1="17" x2="16" y2="17"/></symbol>
<symbol id="i-source" viewBox="0 0 24 24"><polyline points="4 17 10 11 4 5"/><line x1="12" y1="19" x2="20" y2="19"/></symbol>
<symbol id="i-diffs" viewBox="0 0 24 24"><circle cx="18" cy="18" r="3"/><circle cx="6" cy="6" r="3"/><path d="M13 6h3a2 2 0 0 1 2 2v7"/><path d="M11 18H8a2 2 0 0 1-2-2V9"/></symbol>
<symbol id="i-model" viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 1v3"/><path d="M15 1v3"/><path d="M9 20v3"/><path d="M15 20v3"/><path d="M20 9h3"/><path d="M20 14h3"/><path d="M1 9h3"/><path d="M1 14h3"/></symbol>
<symbol id="i-lock" viewBox="0 0 24 24"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></symbol>
<symbol id="i-help" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/><path d="M12 17h.01"/></symbol>
</svg>`

const pageTmpl = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>__TITLE__ — botlink</title>
<style>` + docCSS + `</style></head><body>` + docIcons + `<div class="doc-wrap">
<div class="callout"><svg class="ico" aria-hidden="true"><use href="#i-link"/></svg><div><b>Model view.</b> This page's address is the task's <b>model link</b>:
everything needed is here.__GITHUB__</div></div>
<section class="card">
<h1><svg class="ico" aria-hidden="true"><use href="#i-layers"/></svg><span>__TITLE__</span></h1>
<p class="meta-line"><b>Task:</b> <code>__ID__</code> &middot; <b>Repo:</b> <code>__REPO__</code> &middot;
<b>Base commit:</b> <code>__SHA__</code> &middot; created __CREATED__</p>
<p>__DESC__</p>
<h2><svg class="ico" aria-hidden="true"><use href="#i-prompt"/></svg><span>Prompt</span></h2><pre>__PROMPT__</pre>
<h2><svg class="ico" aria-hidden="true"><use href="#i-source"/></svg><span>Snapshot</span></h2>
<p>Full code snapshot (repomix, plain text):
<a href="snapshot">GET /t/__ID__/__TOKEN__/snapshot</a> (__SIZE__)</p>
</section>
<section class="card">
<h2><svg class="ico" aria-hidden="true"><use href="#i-diffs"/></svg><span>Post a diff</span></h2>
<p><code>POST /t/__ID__/__TOKEN__/diffs?name=your-name</code> with the git diff as the request body
(<code>Content-Type: text/plain</code>). If your fetcher cannot POST (e.g. Gemini/Neon), use the
GET form instead: <code>GET /t/__ID__/__TOKEN__/submit?name=your-name&amp;diff=&lt;url-encoded git diff&gt;</code>
(keep it under 12 KB; larger diffs: return them in chat to the person who gave you this link).
Or use the form:</p>
<form class="diff-form" method="post" action="diffs">
<input type="hidden" name="form" value="1">
<textarea name="patch" rows="10" cols="100" placeholder="paste git diff here"></textarea>
<div class="form-row"><label>name: <input name="name" value="bot" size="20"></label>
<button class="btn btn-primary" type="submit">Post diff</button></div></form>
<h2><svg class="ico" aria-hidden="true"><use href="#i-diffs"/></svg><span>Posted diffs (__NDIFF__)</span></h2>
<div>__DIFFLIST__</div>
</section>
<section class="card">
<h2><svg class="ico" aria-hidden="true"><use href="#i-layers"/></svg><span>How to work on this task</span></h2>
<ol>
<li>Download the snapshot; it is the whole repository at commit <code>__SHA__</code>. Follow the prompt above; make your changes on top of that exact code.</li>
<li>Report status: <code>POST /t/__ID__/__TOKEN__/status</code> with JSON
<code>{"state":"started","who":"your-name","note":"what you are doing","pct":10}</code>.
If you cannot POST, use the GET form:
<code>GET /t/__ID__/__TOKEN__/status/set?state=started&amp;who=your-name&amp;note=...&amp;pct=10</code>.</li>
<li>Send your changes as <b>edits</b> (preferred):
<code>POST /t/__ID__/__TOKEN__/edits?name=your-name</code> with JSON like
<pre>{"edits":[
  {"path":"src/app.go","search":"old line","replace":"new line"},
  {"path":"docs/notes.md","content":"whole new file content"}
]}</pre>
<code>search</code> must match exactly once; <code>{"path":"old.txt","delete":true}</code> deletes a file.
Edits are applied all-or-nothing and botlink turns them into the real git diff.</li>
<li>Check your work: <code>GET /t/__ID__/__TOKEN__/draft?name=your-name</code> shows the real git diff of your draft.</li>
<li>Finish: <code>POST /t/__ID__/__TOKEN__/draft/submit?name=your-name</code>, then
<code>POST .../status</code> with <code>"state":"completed"</code> and a summary note.</li>
<li>Fallback: posting the raw <code>git diff</code> to <code>diffs</code> (above) still works,
but edits are preferred — hand-written diffs often do not apply. Do not push anywhere; there is no git access.</li>
</ol>
<p>On the botlink MCP server the same flow is: <code>task_status</code>, <code>apply_edits</code>,
<code>read_snapshot_files</code> (batch reads), <code>get_draft_diff</code>, <code>complete_task</code>.
Report <code>delivered</code> first, then <code>started</code>.
Round rule: at most 30 tool calls per round; end each round with a <code>progress</code> status note,
then stop and ask the user to reply "continue".</p>
<p>The diff will be reviewed and merged by the repository owners.</p>
<p><a class="link-btn" href="/help"><svg class="ico" aria-hidden="true"><use href="#i-help"/></svg><span>How botlink works — help</span></a></p>
</section>
</div></body></html>`

// fill replaces every placeholder in ONE pass so creator-controlled values can
// never inject other placeholders (review m1).
func fill(s string, subs map[string]string) string {
	pairs := make([]string, 0, 2*len(subs))
	for k, v := range subs {
		pairs = append(pairs, k, v)
	}
	return strings.NewReplacer(pairs...).Replace(s)
}

func readTaskFile(id, name string) ([]byte, error) {
	return os.ReadFile(filepath.Join(dir, "tasks", id, name))
}

func writeStr(w http.ResponseWriter, code int, ctype string, body string) {
	w.Header().Set("Content-Type", ctype)
	w.Header().Set("Content-Length", strconv.Itoa(len(body)))
	harden(w)
	w.WriteHeader(code)
	io.WriteString(w, body)
}

func writeBytes(w http.ResponseWriter, code int, ctype string, body []byte) {
	w.Header().Set("Content-Type", ctype)
	w.Header().Set("Content-Length", strconv.Itoa(len(body)))
	harden(w)
	w.WriteHeader(code)
	w.Write(body)
}

func notFound(w http.ResponseWriter) { writeStr(w, 404, "text/plain; charset=utf-8", "not found\n") }

// serveFile streams from disk without whole-file allocation (review m7).
func serveFile(w http.ResponseWriter, r *http.Request, path, ctype string) {
	f, err := os.Open(path)
	if err != nil {
		notFound(w)
		return
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil || st.IsDir() {
		notFound(w)
		return
	}
	w.Header().Set("Content-Type", ctype)
	harden(w)
	http.ServeContent(w, r, filepath.Base(path), st.ModTime(), f)
}

// harden sets the response headers every route carries: nothing here is
// cacheable (snapshots are private code) and nothing should be sniffed/framed.
func harden(w http.ResponseWriter) {
	h := w.Header()
	h.Set("X-Content-Type-Options", "nosniff")
	h.Set("Referrer-Policy", "no-referrer")
	h.Set("Cache-Control", "no-store")
	h.Set("X-Frame-Options", "DENY")
	h.Set("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'")
}

const helpTmpl = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>botlink help</title>
<style>` + docCSS + `</style></head><body>` + docIcons + `<div class="doc-wrap">
<section class="card">
<h1><svg class="ico" aria-hidden="true"><use href="#i-help"/></svg><span>botlink — how it works</span></h1>
<p>botlink hands an external coding bot one private link per task. The link shows
the task's prompt, a full snapshot of the repository at a pinned commit, and
collects the bot's git diff. Bots get no git access and no credentials.</p>
</section>

<section class="card">
<h2><svg class="ico" aria-hidden="true"><use href="#i-link"/></svg><span>If you were given a link</span></h2>
<p>A link looks like <code>/t/&lt;task-id&gt;/&lt;token&gt;</code>. With <code>BASE</code> the address
you were given:</p>
<div class="table-wrap"><table>
<tr><th>What</th><th>Call</th></tr>
<tr><td>The task page (prompt + instructions)</td><td><code>GET BASE/</code></td></tr>
<tr><td>The prompt alone</td><td><code>GET BASE/prompt</code></td></tr>
<tr><td>The whole repo snapshot (repomix, plain text)</td><td><code>GET BASE/snapshot</code></td></tr>
<tr><td>Report status</td><td><code>POST BASE/status</code> with JSON <code>{"state","who","note","pct"}</code>; GET-only fetchers: <code>GET BASE/status/set?state=...&amp;who=...&amp;note=...&amp;pct=...</code></td></tr>
<tr><td>Send your changes (preferred over diffs)</td><td><code>POST BASE/edits?name=your-name</code> with JSON <code>{"edits":[E]}</code>; E = <code>{"path","search","replace"}</code> or <code>{"path","content"}</code> or <code>{"path","delete":true}</code></td></tr>
<tr><td>See your draft as a real git diff</td><td><code>GET BASE/draft?name=your-name</code></td></tr>
<tr><td>Submit the draft</td><td><code>POST BASE/draft/submit?name=your-name</code>, then status <code>completed</code></td></tr>
<tr><td>Post your diff (body = the git diff)</td><td><code>POST BASE/diffs?name=your-name</code> with <code>Content-Type: text/plain</code></td></tr>
<tr><td>Post your diff without POST (crawler-style fetchers: Gemini/Neon)</td><td><code>GET BASE/submit?name=your-name&amp;diff=&lt;url-encoded git diff&gt;</code> (under 12 KB)</td></tr>
<tr><td>List posted diffs (also shown on the task page)</td><td><code>GET BASE/diffs</code></td></tr>
</table></div>
<ol>
<li>Download the snapshot — it is the repository exactly at the commit named on the task page; apply the prompt on top of that code.</li>
<li>Report <code>delivered</code> first, then <code>started</code>; work in rounds of at most 30 tool calls; end each round with a <code>progress</code> status and ask the user to reply "continue".</li>
<li>Send changes as edits: <code>POST BASE/edits?name=&lt;you&gt;</code> (whole files or search/replace edits, all-or-nothing); check them with <code>GET BASE/draft?name=&lt;you&gt;</code>.</li>
<li>Finish: <code>POST BASE/draft/submit?name=&lt;you&gt;</code>, then status <code>completed</code> with a summary note.</li>
<li>Fallback: the raw <code>git diff</code> POST to <code>BASE/diffs?name=&lt;you&gt;</code> still works. Do not push anywhere; there is no git access.</li>
</ol>
<p>Through the botlink MCP server the same flow is: <code>task_status</code>, <code>apply_edits</code>,
<code>read_snapshot_files</code>, <code>get_draft_diff</code>, <code>complete_task</code>.
Your diff is reviewed and merged by the repository owners. Diffs must stay under 64 MB.</p>
</section>

<section class="card">
<h2><svg class="ico" aria-hidden="true"><use href="#i-model"/></svg><span>Running Neon (MCP) and Spark (HTTP)</span></h2>
<ol>
<li>A harness creates the task (MCP <code>create_task</code>, or <code>botlink create</code>).</li>
<li>Open <a href="/panel">/panel</a>, click the task and copy the full <b>Model link</b>
(<code>https://&lt;host&gt;/t/&lt;task-id&gt;/&lt;token&gt;/</code>). A <code>/panel/t/...</code> address is not a model link.</li>
<li><b>Neon</b>: add the MCP server <code>https://&lt;host&gt;/mcp</code> once, then paste the model link into the chat.
Reply <code>continue</code> after each round.</li>
<li><b>Spark</b>: no MCP. Paste the model link and tell it to follow the page; it uses the HTTP routes above.</li>
<li>Running both: simplest is one task per model. On a shared task give each its own <code>who</code> name
(drafts and diffs stay separate), but the task state follows the latest report, so the harness
<code>wait</code> returns when the first one finishes.</li>
<li>The harness waits with <b>one</b> backgrounded long-poll (the <code>wait:</code> line from
<code>create_task</code>; Claude Code: Bash <code>run_in_background</code>), re-issued only on a 408 —
never a short re-poll loop. On exit 200: <code>get_diffs</code> → review/apply → <code>pickup_task</code>
(marks <code>picked_up</code> and deletes the GitHub repo).</li>
</ol>
</section>

<section class="card">
<h2><svg class="ico" aria-hidden="true"><use href="#i-lock"/></svg><span>Keys (optional, off by default)</span></h2>
<div class="table-wrap"><table>
<tr><th>Key</th><th>Protects</th><th>When on</th></tr>
<tr><td>access</td><td><code>/mcp</code></td><td>header <code>Authorization: Bearer KEY</code>, or connector URL <code>/mcp?key=KEY</code></td></tr>
<tr><td>admin</td><td><code>/panel</code>, <code>/</code>, MCP <code>list_tasks</code>/<code>harvest_prs</code>/<code>delete_task</code></td><td>panel shows a key form; those tools need <code>admin_token</code></td></tr>
</table></div>
<pre>sudo botlink-keys status
sudo botlink-keys enable access|admin|both
sudo botlink-keys disable access|admin|both
sudo botlink-keys show        # print the keys</pre>
<p>Model links work with either setting: the token in the link is their credential.</p>
</section>

<section class="card">
<h2><svg class="ico" aria-hidden="true"><use href="#i-source"/></svg><span>Creating a task (server side)</span></h2>
<pre>botlink create -title "readable title" -desc "readable description" \
  -prompt prompt.md -repo /path/to/repo -sha origin/dev</pre>
<p>The snapshot is generated from a clean clone of exactly that commit and swept
for credential shapes; a hit aborts the create. Tasks sync between instances
through the storage box.</p>
</section>

<section class="card">
<h2><svg class="ico" aria-hidden="true"><use href="#i-layers"/></svg><span>Other routes</span></h2>
<div class="table-wrap"><table>
<tr><td><code>GET /health</code></td><td>liveness, no token</td></tr>
<tr><td><code>GET /help</code></td><td>this page, no token</td></tr>
<tr><td><code>GET /</code></td><td>task index (admin key, if on)</td></tr>
<tr><td><code>GET /panel</code></td><td>task panel with full model links, sorting, and mass copy/delete (admin key, if on); bot mode returns markdown when <code>Accept</code> lacks <code>text/html</code> or <code>?format=md</code></td></tr>
<tr><td><code>POST /panel/api/delete</code></td><td>bulk delete selected tasks (admin key, if on; requires <code>X-Botlink-Panel: 1</code>)</td></tr>
</table></div>
<p>A wrong or missing task token always answers 404. Responses are never cacheable.</p>
</section>
</div></body></html>`

func helpPage(w http.ResponseWriter, r *http.Request) {
	writeStr(w, 200, "text/html; charset=utf-8", helpTmpl)
}

func robots(w http.ResponseWriter, r *http.Request) {
	// Bot fetchers (Gemini/Neon etc.) refuse URLs disallowed for their crawler
	// tokens; access control is the per-task token, not robots. Keep it open.
	writeStr(w, 200, "text/plain; charset=utf-8", "User-agent: *\nAllow: /\n")
}

func index(w http.ResponseWriter, r *http.Request) {
	if !adminOK(r) {
		writeStr(w, 403, "text/plain; charset=utf-8", "index requires an Authorization: Bearer ADMIN_TOKEN header\n")
		return
	}
	entries, _ := os.ReadDir(filepath.Join(dir, "tasks"))
	var rows []string
	for _, e := range entries {
		raw, err := os.ReadFile(filepath.Join(dir, "tasks", e.Name(), "task.json"))
		if err != nil {
			continue
		}
		var t task
		if json.Unmarshal(raw, &t) != nil {
			continue
		}
		rows = append(rows, fmt.Sprintf("%s  %s  %s  %s", t.ID, t.Created, t.Title, t.Description))
	}
	if len(rows) == 0 {
		rows = []string{"no tasks"}
	}
	writeStr(w, 200, "text/plain; charset=utf-8", strings.Join(rows, "\n")+"\n")
}

func taskPage(w http.ResponseWriter, r *http.Request) {
	t := loadTask(r.PathValue("id"), r.PathValue("token"))
	if t == nil {
		notFound(w)
		return
	}
	prompt, err := readTaskFile(t.ID, "prompt.md")
	if err != nil {
		http.Error(w, "prompt missing", 500)
		return
	}
	snap, _ := os.Stat(filepath.Join(dir, "tasks", t.ID, "snapshot.txt"))
	size := "? MB"
	if snap != nil {
		size = fmt.Sprintf("%.1f MB", float64(snap.Size())/1e6)
	}
	entries, _ := os.ReadDir(filepath.Join(dir, "tasks", t.ID, "diffs"))
	items := []string{"<em>none yet</em>"}
	if len(entries) > 0 {
		items = items[:0]
		for _, e := range entries {
			if strings.HasSuffix(e.Name(), ".patch") {
				items = append(items,
					fmt.Sprintf(`<a href="diff/%s">%s</a>`, e.Name(), html.EscapeString(e.Name())))
			}
		}
	}
	gh := ""
	if t.GithubRepo != "" {
		u := "https://github.com/" + html.EscapeString(t.GithubRepo)
		gh = ` The same code is also on GitHub (optional): <a href="` + u + `">` + u + `</a>`
	}
	page := fill(pageTmpl, map[string]string{
		"__GITHUB__": gh,
		"__TITLE__":  html.EscapeString(t.Title), "__ID__": html.EscapeString(t.ID),
		"__TOKEN__": t.Token, "__REPO__": html.EscapeString(t.Repo),
		"__SHA__": html.EscapeString(t.BaseSHA), "__CREATED__": html.EscapeString(t.Created),
		"__DESC__":   html.EscapeString(t.Description),
		"__PROMPT__": html.EscapeString(string(prompt)), "__SIZE__": size,
		"__NDIFF__":    strconv.Itoa(len(items)),
		"__DIFFLIST__": strings.Join(items, "<br>\n"),
	})
	writeStr(w, 200, "text/html; charset=utf-8", page)
}

func taskFile(name, ctype string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		t := loadTask(r.PathValue("id"), r.PathValue("token"))
		if t == nil {
			notFound(w)
			return
		}
		serveFile(w, r, filepath.Join(dir, "tasks", t.ID, name), ctype)
	}
}

var nameSan = regexp.MustCompile(`[^A-Za-z0-9._-]`)

// acceptPatch validates and stores one posted diff; shared by the POST API,
// the HTML form and the GET /submit route that crawler-style fetchers
// (Gemini/Neon: GET-only, no custom headers) can actually call.
func acceptPatch(w http.ResponseWriter, t *task, patch []byte, name string) {
	ddir := filepath.Join(dir, "tasks", t.ID, "diffs")
	if len(strings.TrimSpace(string(patch))) == 0 {
		writeStr(w, 400, "text/plain; charset=utf-8", "empty patch\n")
		return
	}
	// Raw diffs are now validated: git apply --check against the task's base
	// files (exact bytes from base.tar.gz limited to the swept snapshot's
	// paths; the snapshot for old tasks), and any path that is in the full
	// archive but not in the snapshot is rejected up front. On failure 422
	// with the error text, nothing stored. Harvested PR diffs do not pass
	// through here (cmdHarvest stores them via storePatch).
	base, unswept, err := taskBase(t.ID)
	if err != nil {
		http.Error(w, "snapshot unavailable", 500)
		return
	}
	if err := checkPatch(base, unswept, patch); err != nil {
		writeStr(w, 422, "text/plain; charset=utf-8", err.Error()+"\n")
		return
	}
	name = nameSan.ReplaceAllString(name, "")
	if len(name) > 40 {
		name = name[:40]
	}
	if name == "" {
		name = "bot"
	}
	os.MkdirAll(ddir, 0o755) // rclone never syncs the empty diffs/ dir down
	// O_EXCL keeps two posts in the same second from overwriting each other's
	// patch (review M2): on collision append fresh randomness.
	var f *os.File
	for try := 0; ; try++ {
		fname := time.Now().Format("20060102-150405") + "-" + name + ".patch"
		if try > 0 {
			fname = time.Now().Format("20060102-150405") + "-" + name + "-" + newToken()[:4] + ".patch"
		}
		var err error
		f, err = os.OpenFile(filepath.Join(ddir, fname), os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o644)
		if errors.Is(err, os.ErrExist) {
			continue
		} else if err != nil {
			http.Error(w, "write failed", 500)
			return
		}
		break
	}
	if _, err := f.Write(patch); err != nil {
		f.Close()
		http.Error(w, "write failed", 500)
		return
	}
	f.Close()
	syncUp(t.ID, "diffs")
	writeStr(w, 200, "text/plain; charset=utf-8", "accepted as "+filepath.Base(f.Name())+"\n")
}

func diffs(w http.ResponseWriter, r *http.Request) {
	t := loadTask(r.PathValue("id"), r.PathValue("token"))
	if t == nil {
		notFound(w)
		return
	}
	if r.Method == http.MethodPost {
		r.Body = http.MaxBytesReader(w, r.Body, maxBody)
		var patch []byte
		name := r.URL.Query().Get("name")
		if strings.Contains(r.Header.Get("Content-Type"), "application/x-www-form-urlencoded") {
			if err := r.ParseForm(); err != nil {
				writeStr(w, 400, "text/plain; charset=utf-8", "bad form\n")
				return
			}
			patch = []byte(r.PostFormValue("patch"))
			if n := r.PostFormValue("name"); n != "" {
				name = n
			}
		} else {
			var err error
			patch, err = io.ReadAll(r.Body)
			if err != nil {
				writeStr(w, 413, "text/plain; charset=utf-8", "empty or too large\n")
				return
			}
		}
		acceptPatch(w, t, patch, name)
		return
	}
	entries, _ := os.ReadDir(filepath.Join(dir, "tasks", t.ID, "diffs"))
	names := []string{}
	for _, e := range entries {
		if strings.HasSuffix(e.Name(), ".patch") {
			names = append(names, e.Name())
		}
	}
	raw, _ := json.MarshalIndent(names, "", " ")
	writeBytes(w, 200, "application/json", append(raw, '\n'))
}

// submitGet lets GET-only fetchers post a diff in a query parameter.
func submitGet(w http.ResponseWriter, r *http.Request) {
	t := loadTask(r.PathValue("id"), r.PathValue("token"))
	if t == nil {
		notFound(w)
		return
	}
	q := r.URL.Query()
	patch := q.Get("diff")
	if len(patch) > 12_000 {
		writeStr(w, 413, "text/plain; charset=utf-8",
			"diff too long for a URL (over 12 KB); return it in chat to the person who gave you this link\n")
		return
	}
	acceptPatch(w, t, []byte(patch), q.Get("name"))
}

func diffDownload(w http.ResponseWriter, r *http.Request) {
	t := loadTask(r.PathValue("id"), r.PathValue("token"))
	if t == nil {
		notFound(w)
		return
	}
	name := r.PathValue("name")
	if nameSan.ReplaceAllString(name, "") != name || strings.Contains(name, "..") {
		notFound(w)
		return
	}
	serveFile(w, r, filepath.Join(dir, "tasks", t.ID, "diffs", name), "text/plain; charset=utf-8")
}

func cmdServe() error {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /health", func(w http.ResponseWriter, r *http.Request) {
		writeStr(w, 200, "text/plain; charset=utf-8", "ok\n")
	})
	mux.HandleFunc("GET /{$}", index)
	mux.HandleFunc("GET /help", helpPage)
	mux.HandleFunc("GET /help/", helpPage)
	mux.HandleFunc("GET /panel", panelHome)
	mux.HandleFunc("POST /panel", panelLoginPost)
	mux.HandleFunc("GET /panel/t/{id}", panelTask)
	mux.HandleFunc("GET /panel/api/tasks", panelAPITasks)
	mux.HandleFunc("POST /panel/api/delete", panelAPIDelete)
	mux.HandleFunc("GET /robots.txt", robots)
	mux.HandleFunc("GET /t/{id}/{token}", taskPage)
	// trailing-slash form only: with a plain "/..." subtree pattern any
	// unknown subpath (e.g. /t/id/token/base.tar.gz) would render the page
	// instead of 404, and no unknown task file may ever be reachable.
	mux.HandleFunc("GET /t/{id}/{token}/{$}", taskPage)
	mux.HandleFunc("GET /t/{id}/{token}/prompt", taskFile("prompt.md", "text/plain; charset=utf-8"))
	mux.HandleFunc("GET /t/{id}/{token}/snapshot", taskFile("snapshot.txt", "text/plain; charset=utf-8"))
	mux.HandleFunc("GET /t/{id}/{token}/diffs", diffs)
	mux.HandleFunc("POST /t/{id}/{token}/diffs", diffs)
	mux.HandleFunc("GET /t/{id}/{token}/submit", submitGet)
	mux.HandleFunc("GET /t/{id}/{token}/diff/{name}", diffDownload)
	mux.HandleFunc("POST /t/{id}/{token}/status", statusPost)
	mux.HandleFunc("GET /t/{id}/{token}/status", statusGet)
	mux.HandleFunc("GET /t/{id}/{token}/status/set", statusSet)
	mux.HandleFunc("GET /t/{id}/{token}/wait", waitTask)
	mux.HandleFunc("POST /t/{id}/{token}/edits", editsPost)
	mux.HandleFunc("GET /t/{id}/{token}/draft", draftGet)
	mux.HandleFunc("POST /t/{id}/{token}/draft/submit", draftSubmit)
	addr := bind + ":" + port
	log.Printf("botlink serving on %s, data %s, remote %s", addr, dir, orDefault(remote, "disabled"))
	srv := &http.Server{
		Addr:              addr,
		Handler:           logRequest(mux),
		ReadHeaderTimeout: 10 * time.Second,
		ReadTimeout:       5 * time.Minute, // 64 MB diff uploads over slow links
		WriteTimeout:      5 * time.Minute, // snapshot downloads can be large
		IdleTimeout:       2 * time.Minute,
	}
	return srv.ListenAndServe()
}

func orDefault(s, def string) string {
	if s == "" {
		return def
	}
	return s
}

func logRequest(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		// the URL path carries the task token; never write it to the journal
		log.Printf("%s %s", r.RemoteAddr, tokPath.ReplaceAllString(r.URL.Path, "${1}REDACTED"))
		next.ServeHTTP(w, r)
	})
}

func main() {
	log.SetFlags(log.LstdFlags)
	if len(os.Args) < 2 {
		fmt.Fprintln(os.Stderr, "usage: botlink create|serve|sweep")
		os.Exit(2)
	}
	switch os.Args[1] {
	case "create":
		os.Exit(cmdCreate(os.Args[2:]))
	case "harvest":
		if len(os.Args) != 3 {
			fmt.Fprintln(os.Stderr, "usage: botlink harvest <task-id>")
			os.Exit(2)
		}
		os.Exit(cmdHarvest(os.Args[2]))
	case "cleanup":
		if len(os.Args) != 3 {
			fmt.Fprintln(os.Stderr, "usage: botlink cleanup <task-id>")
			os.Exit(2)
		}
		os.Exit(cmdCleanup(os.Args[2]))
	case "delete":
		if len(os.Args) != 3 {
			fmt.Fprintln(os.Stderr, "usage: botlink delete <task-id>")
			os.Exit(2)
		}
		os.Exit(cmdDelete(os.Args[2]))
	case "sweep":
		os.Exit(cmdSweep(os.Args[2:]))
	case "serve":
		if err := cmdServe(); err != nil {
			log.Fatal(err)
		}
	default:
		fmt.Fprintln(os.Stderr, "usage: botlink create|serve|sweep")
		os.Exit(2)
	}
}
