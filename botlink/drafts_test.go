package main

import (
	"archive/tar"
	"bytes"
	"compress/gzip"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"testing"
	"time"
)

// testEnv points the package's storage at a temp dir, disables the remote
// sync and isolates the base cache; it returns the temp dir.
func testEnv(t *testing.T) string {
	t.Helper()
	oldDir, oldRemote := dir, remote
	dir, remote = t.TempDir(), ""
	t.Cleanup(func() { dir, remote = oldDir, oldRemote })
	baseCache.Lock()
	saved := baseCache.m
	baseCache.m = map[string]baseCached{}
	baseCache.Unlock()
	t.Cleanup(func() {
		baseCache.Lock()
		baseCache.m = saved
		baseCache.Unlock()
	})
	return dir
}

func strp(s string) *string { return &s }
func boolp(b bool) *bool    { return &b }

func TestValidPath(t *testing.T) {
	valid := map[string]string{ // input -> normalized output
		"a.txt":              "a.txt",
		"src/main.go":        "src/main.go",
		"src/sub/deep/f.txt": "src/sub/deep/f.txt",
		"a/./b.txt":          "a/b.txt",
		"a//b.txt":           "a/b.txt",
		"./x.txt":            "x.txt",
		"dir/":               "dir",
		"a..b.txt":           "a..b.txt",
		"...":                "...",
		"a b.txt":            "a b.txt",
	}
	for in, want := range valid {
		if got, ok := validPath(in); !ok || got != want {
			t.Errorf("validPath(%q) = %q, %v; want %q, true", in, got, ok, want)
		}
	}
	for _, in := range []string{
		"", ".", "..", "../x", "a/../b", "a/b/../c", "a/..", "/abs.txt",
		"\\x.txt", "a\\b.txt", "a\x00b.txt",
		".git", ".git/config", "./.git/config", "a/.GIT/hooks/x", "a/.Git/x", "x/.git/y",
	} {
		if got, ok := validPath(in); ok {
			t.Errorf("validPath(%q) = %q, true; want rejected", in, got)
		}
	}
	// .git-like names that are NOT the .git directory stay valid
	for _, in := range []string{".gitignore", "a/.gitattributes", ".gitlab-ci.yml", "git/config"} {
		if _, ok := validPath(in); !ok {
			t.Errorf("validPath(%q) rejected, want valid", in)
		}
	}
}

// mkTask creates a task dir with a snapshot whose content regions are
// exactly the given base values (what parseSnapshot would return for them).
func mkTask(t *testing.T, root, id string, base map[string]string) {
	t.Helper()
	tdir := filepath.Join(root, "tasks", id)
	if err := os.MkdirAll(tdir, 0o755); err != nil {
		t.Fatal(err)
	}
	var sb strings.Builder
	for p, c := range base {
		sb.WriteString("================\nFile: " + p + "\n================\n" + c)
	}
	if err := os.WriteFile(filepath.Join(tdir, "snapshot.txt"), []byte(sb.String()), 0o644); err != nil {
		t.Fatal(err)
	}
}

var testBase = map[string]string{
	"a.txt": "hello\n\n",
	"b.txt": "line one\nline two\nline three\n\n",
}

func overlayContent(t *testing.T, root, id, who, p string) (string, bool) {
	t.Helper()
	b, err := os.ReadFile(filepath.Join(root, "tasks", id, "drafts", who, "files", filepath.FromSlash(p)))
	if err != nil {
		return "", false
	}
	return string(b), true
}

func TestMatchEOL(t *testing.T) {
	cases := []struct {
		name string
		base string
		in   string
		want string
	}{
		{"base LF + trailing newline, write has none: appended", "one\ntwo\n", "x", "x\n"},
		{"base LF, write already ends with newline: untouched", "one\ntwo\n", "x\n", "x\n"},
		{"base without trailing newline: nothing appended", "one\ntwo", "x", "x"},
		{"base empty: nothing appended", "", "x", "x"},
		{"CRLF base: lone \\n becomes \\r\\n", "one\r\ntwo\r\n", "x\ny\n", "x\r\ny\r\n"},
		{"CRLF base: existing \\r\\n kept, lone \\n converted", "one\r\ntwo\r\n", "a\r\nb\n", "a\r\nb\r\n"},
		{"CRLF base without trailing newline: no append, converted", "one\r\ntwo", "x", "x"},
		{"CRLF base, write without trailing newline: \\r\\n appended", "one\r\ntwo\r\n", "x", "x\r\n"},
		{"mixed base counts as CRLF", "a\nb\r\n", "x\n", "x\r\n"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			if got := matchEOL(c.base, c.in); got != c.want {
				t.Errorf("matchEOL(%q, %q) = %q, want %q", c.base, c.in, got, c.want)
			}
		})
	}
}

func TestLockDraft(t *testing.T) {
	root := testEnv(t)
	id := "20260105-lock-task"
	mkTask(t, root, id, testBase)

	unlock := lockDraft(id, "model") // held
	acquired := make(chan struct{})
	go func() {
		u := lockDraft(id, "model")
		u()
		close(acquired)
	}()
	select {
	case <-acquired:
		t.Fatal("second lockDraft for the same draft acquired while held")
	case <-time.After(50 * time.Millisecond):
	}
	unlock()
	select {
	case <-acquired:
	case <-time.After(2 * time.Second):
		t.Fatal("second lockDraft did not acquire after unlock")
	}

	// different drafts do not block each other
	u1 := lockDraft(id, "a")
	u2 := lockDraft(id, "b")
	u1()
	u2()
}

func TestTaskBaseArchiveAndFallback(t *testing.T) {
	root := testEnv(t)
	id := "20260105-archive-task"
	tdir := filepath.Join(root, "tasks", id)

	// no base.tar.gz, no snapshot: error
	if _, _, err := taskBase(id); err == nil {
		t.Fatal("taskBase on a task with no base files: want error")
	}

	// old task: snapshot fallback, nothing unswept
	mkTask(t, root, id, map[string]string{"a.txt": "hello\n\n"})
	base, unswept, err := taskBase(id)
	if err != nil {
		t.Fatal(err)
	}
	if base["a.txt"] != "hello\n\n" {
		t.Fatalf("fallback base = %q", base["a.txt"])
	}
	if len(unswept) != 0 {
		t.Fatalf("old task has unswept paths %v, want none", sortedKeys(unswept))
	}

	// new task: base.tar.gz wins with the exact bytes — but only for paths
	// that are also in the snapshot (sub/b.txt is not: filtered out and
	// reported as unswept)
	repo := filepath.Join(root, "repo")
	os.MkdirAll(repo, 0o755)
	if out, err := gitRun(repo, "init", "-q"); err != nil {
		t.Fatalf("git init: %v: %s", err, out)
	}
	gitRun(repo, "config", "user.email", "t@t")
	gitRun(repo, "config", "user.name", "t")
	os.WriteFile(filepath.Join(repo, "a.txt"), []byte("hello\n"), 0o644) // exact, no blank line
	os.MkdirAll(filepath.Join(repo, "sub"), 0o755)
	if err := os.WriteFile(filepath.Join(repo, "sub", "b.txt"), []byte("one\r\ntwo"), 0o644); err != nil {
		t.Fatal(err) // exact CRLF, no trailing newline
	}
	if out, err := gitRun(repo, "add", "-A"); err != nil {
		t.Fatalf("git add: %v: %s", err, out)
	}
	if out, err := gitRun(repo, "commit", "-q", "-m", "base"); err != nil {
		t.Fatalf("git commit: %v: %s", err, out)
	}
	if err := writeGitArchive(repo, "HEAD", filepath.Join(tdir, "base.tar.gz")); err != nil {
		t.Fatal(err)
	}
	base, unswept, err = taskBase(id)
	if err != nil {
		t.Fatal(err)
	}
	if base["a.txt"] != "hello\n" {
		t.Fatalf("archive base = %q, want exact bytes for the swept path", base["a.txt"])
	}
	if _, ok := base["sub/b.txt"]; ok {
		t.Fatalf("archive-only path sub/b.txt leaked into the base: %q", base["sub/b.txt"])
	}
	if !unswept["sub/b.txt"] || !unswept["sub"] || len(unswept) != 2 {
		t.Fatalf("unswept = %v, want [sub sub/b.txt] (the dir entry collides too)", sortedKeys(unswept))
	}

	// a new mtime re-parses
	arc := filepath.Join(tdir, "base.tar.gz")
	st, _ := os.Stat(arc)
	os.WriteFile(filepath.Join(repo, "a.txt"), []byte("rewritten\n"), 0o644)
	gitRun(repo, "add", "-A")
	gitRun(repo, "commit", "-q", "-m", "second")
	writeGitArchive(repo, "HEAD", arc)
	os.Chtimes(arc, st.ModTime().Add(2*time.Second), st.ModTime().Add(2*time.Second))
	base, _, err = taskBase(id)
	if err != nil {
		t.Fatal(err)
	}
	if base["a.txt"] != "rewritten\n" {
		t.Fatalf("archive not re-parsed: %q", base["a.txt"])
	}

	// a snapshot rewrite with a new mtime also re-parses (the filter keys on
	// both mtimes): a.txt leaves the snapshot, so it leaves the base; c.txt
	// is in the snapshot but not in the archive, so it has no exact bytes
	// and no base entry either
	mkTask(t, root, id, map[string]string{"c.txt": "other\n\n"})
	snap := filepath.Join(tdir, "snapshot.txt")
	sst, _ := os.Stat(snap)
	os.Chtimes(snap, sst.ModTime().Add(2*time.Second), sst.ModTime().Add(2*time.Second))
	base, unswept, err = taskBase(id)
	if err != nil {
		t.Fatal(err)
	}
	if len(base) != 0 {
		t.Fatalf("base = %v, want empty (no snapshot path is in the archive)", base)
	}
	for _, p := range []string{"a.txt", "sub", "sub/b.txt"} {
		if !unswept[p] {
			t.Fatalf("unswept = %v, want %q in it", sortedKeys(unswept), p)
		}
	}
}

func TestTaskBaseCacheCap(t *testing.T) {
	root := testEnv(t)
	for i := 0; i < 40; i++ {
		id := fmt.Sprintf("20260105-cap-%02d", i)
		mkTask(t, root, id, map[string]string{"a.txt": "hello\n\n"})
		if _, _, err := taskBase(id); err != nil {
			t.Fatal(err)
		}
	}
	baseCache.Lock()
	n := len(baseCache.m)
	baseCache.Unlock()
	if n > 32 {
		t.Errorf("cache holds %d entries, cap is 32", n)
	}
}

func TestParseBaseArchiveSkipsNonFiles(t *testing.T) {
	// hand-build a tar.gz with a symlink, a dir and a .git path
	root := testEnv(t)
	id := "20260105-tar-task"
	tdir := filepath.Join(root, "tasks", id)
	os.MkdirAll(tdir, 0o755)
	f, err := os.Create(filepath.Join(tdir, "base.tar.gz"))
	if err != nil {
		t.Fatal(err)
	}
	zw := gzip.NewWriter(f)
	tw := tar.NewWriter(zw)
	hdr := func(name string, typ byte, size int64) *tar.Header {
		return &tar.Header{Name: name, Mode: 0o644, Typeflag: typ, Size: size}
	}
	tw.WriteHeader(hdr("a.txt", tar.TypeReg, 6))
	tw.Write([]byte("hello\n"))
	tw.WriteHeader(&tar.Header{Name: "dir", Typeflag: tar.TypeDir})
	tw.WriteHeader(&tar.Header{Name: "link", Typeflag: tar.TypeSymlink, Linkname: "a.txt"})
	tw.WriteHeader(hdr(".git/config", tar.TypeReg, 6))
	tw.Write([]byte("evil\n"))
	tw.WriteHeader(hdr("x/.GIT/hooks/pre-commit", tar.TypeReg, 6))
	tw.Write([]byte("evil\n"))
	tw.Close()
	zw.Close()
	f.Close()
	// the archive needs a snapshot to filter by: only a.txt was swept
	if err := os.WriteFile(filepath.Join(tdir, "snapshot.txt"),
		[]byte("================\nFile: a.txt\n================\nhello\n\n"), 0o644); err != nil {
		t.Fatal(err)
	}

	files, unswept, err := taskBase(id)
	if err != nil {
		t.Fatal(err)
	}
	if len(files) != 1 || files["a.txt"] != "hello\n" {
		t.Fatalf("base = %v, want only a.txt with exact content", files)
	}
	// the archive's path list covers every entry type (a write to the dir or
	// the symlink path would collide with the real repo) but never .git
	for _, p := range []string{"dir", "link"} {
		if !unswept[p] {
			t.Errorf("unswept missing %q: %v", p, sortedKeys(unswept))
		}
	}
	for _, p := range []string{".git/config", "x/.GIT/hooks/pre-commit", "a.txt"} {
		if unswept[p] {
			t.Errorf("unswept unexpectedly has %q: %v", p, sortedKeys(unswept))
		}
	}
}

func TestApplyEditsEOLStyle(t *testing.T) {
	root := testEnv(t)
	id := "20260105-eol-task"
	base := map[string]string{
		"a.txt": "one\ntwo\n",     // trailing newline
		"b.txt": "one\ntwo",       // no trailing newline
		"c.txt": "one\r\ntwo\r\n", // CRLF
	}
	mkTask(t, root, id, base)

	// whole-file write keeps the base style; new files untouched
	n, errs := applyEdits(id, "m", base, nil, []editReq{
		{Path: "a.txt", Content: strp("ONE\n")},
		{Path: "b.txt", Content: strp("TWO")},
		{Path: "c.txt", Content: strp("THREE\n")},
		{Path: "new.txt", Content: strp("plain\n")},
	})
	if len(errs) > 0 || n != 4 {
		t.Fatalf("edits: n=%d errs=%v", n, errs)
	}
	files, _ := readDraft(id, "m")
	want := map[string]string{
		"a.txt":   "ONE\n",
		"b.txt":   "TWO",
		"c.txt":   "THREE\r\n",
		"new.txt": "plain\n",
	}
	for p, w := range want {
		if files[p] != w {
			t.Errorf("%s = %q, want %q", p, files[p], w)
		}
	}

	// a write that matches the base exactly (after EOL adaptation) is a no-op
	n, errs = applyEdits(id, "m2", base, nil, []editReq{{Path: "a.txt", Content: strp("one\ntwo")}})
	if len(errs) > 0 || n != 0 {
		t.Fatalf("EOL-matched write: n=%d errs=%v", n, errs)
	}
	if _, err := os.Stat(filepath.Join(root, "tasks", id, "drafts", "m2")); !os.IsNotExist(err) {
		t.Error("no-op write should not create a draft")
	}
}

func TestApplyEdits(t *testing.T) {
	cases := []struct {
		name         string
		edits        func() []editReq
		setup        func(t *testing.T, root, id, who string) // prior state, if any
		filesChanged int
		wantErrs     []string          // error texts of the 422 entries, in order
		wantOverlay  map[string]string // expected overlay files afterwards (nil: none may exist)
		wantDeleted  []string
	}{
		{
			name: "whole-file write of a new file",
			edits: func() []editReq {
				return []editReq{{Path: "new.txt", Content: strp("stuff\n")}}
			},
			filesChanged: 1,
			wantOverlay:  map[string]string{"new.txt": "stuff\n"},
		},
		{
			name: "whole-file write of a base file",
			edits: func() []editReq {
				return []editReq{{Path: "a.txt", Content: strp("changed\n")}}
			},
			filesChanged: 1,
			wantOverlay:  map[string]string{"a.txt": "changed\n"},
		},
		{
			name: "whole-file write identical to base: no overlay file, zero changes",
			edits: func() []editReq {
				return []editReq{{Path: "a.txt", Content: strp("hello\n\n")}}
			},
			filesChanged: 0,
			wantOverlay:  map[string]string{},
		},
		{
			name: "search/replace on a base file",
			edits: func() []editReq {
				return []editReq{{Path: "b.txt", Search: strp("line two"), Replace: strp("LINE TWO")}}
			},
			filesChanged: 1,
			wantOverlay:  map[string]string{"b.txt": "line one\nLINE TWO\nline three\n\n"},
		},
		{
			name: "search with empty string is an edit error",
			edits: func() []editReq {
				return []editReq{{Path: "b.txt", Search: strp(""), Replace: strp("x")}}
			},
			wantErrs:    []string{"search must be non-empty"},
			wantOverlay: map[string]string{},
		},
		{
			name: "search matches zero times: not found",
			edits: func() []editReq {
				return []editReq{{Path: "b.txt", Search: strp("nope"), Replace: strp("x")}}
			},
			wantErrs:    []string{"not found"},
			wantOverlay: map[string]string{},
		},
		{
			name: "search matches N times",
			edits: func() []editReq {
				return []editReq{{Path: "b.txt", Search: strp("line"), Replace: strp("x")}}
			},
			wantErrs:    []string{"matched 3 times"},
			wantOverlay: map[string]string{},
		},
		{
			name: "search on a path that exists in neither draft nor base",
			edits: func() []editReq {
				return []editReq{{Path: "nope.txt", Search: strp("x"), Replace: strp("y")}}
			},
			wantErrs:    []string{"file not found"},
			wantOverlay: map[string]string{},
		},
		{
			name: "two search edits in one request apply sequentially",
			edits: func() []editReq {
				return []editReq{
					{Path: "b.txt", Search: strp("line one"), Replace: strp("LINE ONE")},
					{Path: "b.txt", Search: strp("line three"), Replace: strp("LINE THREE")},
				}
			},
			filesChanged: 1,
			wantOverlay:  map[string]string{"b.txt": "LINE ONE\nline two\nLINE THREE\n\n"},
		},
		{
			name: "all-or-nothing: one bad edit writes nothing",
			setup: func(t *testing.T, root, id, who string) {
				n, _ := applyEdits(id, who, testBase, nil, []editReq{{Path: "a.txt", Content: strp("round one\n")}})
				if n != 1 {
					t.Fatalf("setup: filesChanged = %d", n)
				}
			},
			edits: func() []editReq {
				return []editReq{
					{Path: "b.txt", Search: strp("line two"), Replace: strp("X")},
					{Path: "b.txt", Search: strp("missing"), Replace: strp("Y")},
				}
			},
			wantErrs:    []string{"not found"},
			wantOverlay: map[string]string{"a.txt": "round one\n"}, // earlier round intact
		},
		{
			name: "delete a base file",
			edits: func() []editReq {
				return []editReq{{Path: "a.txt", Delete: boolp(true)}}
			},
			filesChanged: 1,
			wantOverlay:  map[string]string{},
			wantDeleted:  []string{"a.txt"},
		},
		{
			name: "delete a draft file",
			setup: func(t *testing.T, root, id, who string) {
				applyEdits(id, who, testBase, nil, []editReq{{Path: "new.txt", Content: strp("round\n")}})
			},
			edits: func() []editReq {
				return []editReq{{Path: "new.txt", Delete: boolp(true)}}
			},
			filesChanged: 1,
			wantOverlay:  map[string]string{},
			wantDeleted:  []string{"new.txt"},
		},
		{
			name: "delete a path that exists in neither",
			edits: func() []editReq {
				return []editReq{{Path: "ghost.txt", Delete: boolp(true)}}
			},
			wantErrs:    []string{"file not found"},
			wantOverlay: map[string]string{},
		},
		{
			name: "whole-file write to a deleted path un-deletes it",
			setup: func(t *testing.T, root, id, who string) {
				applyEdits(id, who, testBase, nil, []editReq{{Path: "a.txt", Delete: boolp(true)}})
			},
			edits: func() []editReq {
				return []editReq{{Path: "a.txt", Content: strp("back\n")}}
			},
			filesChanged: 1, // deleted -> present with new content
			wantOverlay:  map[string]string{"a.txt": "back\n"},
			wantDeleted:  nil,
		},
		{
			name: "write equal to base after a change reconciles the overlay away",
			setup: func(t *testing.T, root, id, who string) {
				applyEdits(id, who, testBase, nil, []editReq{{Path: "a.txt", Content: strp("changed\n")}})
			},
			edits: func() []editReq {
				return []editReq{{Path: "a.txt", Content: strp("hello\n\n")}}
			},
			filesChanged: 1, // changed -> back at base
			wantOverlay:  map[string]string{},
		},
		{
			name: "over 2 MB content is rejected",
			edits: func() []editReq {
				return []editReq{{Path: "big.txt", Content: strp(strings.Repeat("x", maxEditFile+1))}}
			},
			wantErrs:    []string{"content exceeds 2 MB"},
			wantOverlay: map[string]string{},
		},
		{
			name: "search/replace result over 2 MB is rejected",
			edits: func() []editReq {
				return []editReq{{Path: "a.txt", Search: strp("hello"), Replace: strp(strings.Repeat("x", maxEditFile+1))}}
			},
			wantErrs:    []string{"content exceeds 2 MB"},
			wantOverlay: map[string]string{},
		},
		{
			name: "path with .. is an edit error (handlers pre-validate with 400)",
			edits: func() []editReq {
				return []editReq{{Path: "../x", Content: strp("no")}}
			},
			wantErrs:    []string{"bad path"},
			wantOverlay: map[string]string{},
		},
		{
			name: "edit setting multiple kinds is rejected",
			edits: func() []editReq {
				return []editReq{{Path: "a.txt", Content: strp("x"), Search: strp("h"), Replace: strp("y")}}
			},
			wantErrs:    []string{"edit must set exactly one of content, search/replace, or delete"},
			wantOverlay: map[string]string{},
		},
		{
			name: "write under an existing overlay file is rejected",
			setup: func(t *testing.T, root, id, who string) {
				applyEdits(id, who, testBase, nil, []editReq{{Path: "a.txt", Content: strp("file\n")}})
			},
			edits: func() []editReq {
				return []editReq{{Path: "a.txt/sub.txt", Content: strp("x")}}
			},
			wantErrs:    []string{"path is inside existing file a.txt"},
			wantOverlay: map[string]string{"a.txt": "file\n"},
		},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			root := testEnv(t)
			id := "20260105-test-task"
			mkTask(t, root, id, testBase)
			who := "model"
			if c.setup != nil {
				c.setup(t, root, id, who)
			}
			n, errs := applyEdits(id, who, testBase, nil, c.edits())
			if len(errs) != len(c.wantErrs) {
				t.Fatalf("got %d errors %v, want %d %v", len(errs), errs, len(c.wantErrs), c.wantErrs)
			}
			for i, want := range c.wantErrs {
				if errs[i].Error != want {
					t.Errorf("error %d = %q, want %q", i, errs[i].Error, want)
				}
			}
			if len(errs) == 0 && n != c.filesChanged {
				t.Errorf("filesChanged = %d, want %d", n, c.filesChanged)
			}
			// overlay files on disk
			gotOverlay := map[string]string{}
			files, _ := readDraft(id, who)
			for p, c := range files {
				gotOverlay[p] = c
			}
			if !reflect.DeepEqual(gotOverlay, c.wantOverlay) {
				t.Errorf("overlay:\n got %q\nwant %q", gotOverlay, c.wantOverlay)
			}
			// deleted.txt
			_, deleted := readDraft(id, who)
			if c.wantDeleted == nil {
				c.wantDeleted = []string{}
			}
			if len(deleted) != len(c.wantDeleted) {
				t.Errorf("deleted = %v, want %v", deleted, c.wantDeleted)
			} else {
				for i, p := range c.wantDeleted {
					if deleted[i] != p {
						t.Errorf("deleted[%d] = %q, want %q", i, deleted[i], p)
					}
				}
			}
			if _, err := os.Stat(filepath.Join(root, "tasks", id, "drafts", who, "deleted.txt")); err == nil && len(deleted) == 0 {
				t.Error("deleted.txt exists but no paths are deleted")
			}
		})
	}
}

func TestDraftDiff(t *testing.T) {
	root := testEnv(t)
	id := "20260105-test-task"
	mkTask(t, root, id, testBase)
	who := "model"

	if diff, err := draftDiff(id, who, testBase); err != nil || diff != "" {
		t.Fatalf("empty draft: got %q, %v; want \"\"", diff, err)
	}

	// modification
	if _, errs := applyEdits(id, who, testBase, nil, []editReq{
		{Path: "b.txt", Search: strp("line two"), Replace: strp("LINE TWO")},
	}); len(errs) > 0 {
		t.Fatal(errs)
	}
	diff, err := draftDiff(id, who, testBase)
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{"diff --git a/b.txt b/b.txt", "--- a/b.txt", "+++ b/b.txt", "-line two", "+LINE TWO"} {
		if !strings.Contains(diff, want) {
			t.Errorf("diff missing %q:\n%s", want, diff)
		}
	}

	// the generated diff must be applicable to the reconstructed base
	repo := t.TempDir()
	if out, err := gitRun(repo, "init", "-q"); err != nil {
		t.Fatalf("git init: %v: %s", err, out)
	}
	for p, c := range testBase {
		dst := filepath.Join(repo, filepath.FromSlash(p))
		os.MkdirAll(filepath.Dir(dst), 0o755)
		os.WriteFile(dst, []byte(c), 0o644)
	}
	if err := checkPatch(testBase, nil, []byte(diff)); err != nil {
		t.Errorf("generated diff does not apply: %v", err)
	}

	// new file and deleted file
	if _, errs := applyEdits(id, who, testBase, nil, []editReq{
		{Path: "added.txt", Content: strp("added\n")},
		{Path: "a.txt", Delete: boolp(true)},
	}); len(errs) > 0 {
		t.Fatal(errs)
	}
	diff, err = draftDiff(id, who, testBase)
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{"new file mode", "deleted file mode", "+++ b/added.txt", "--- /dev/null", "-hello"} {
		if !strings.Contains(diff, want) {
			t.Errorf("diff missing %q:\n%s", want, diff)
		}
	}
	if !strings.Contains(diff, "diff --git a/added.txt b/added.txt") {
		t.Errorf("diff missing added.txt entry:\n%s", diff)
	}
	if strings.Contains(diff, "b/b.txt") && strings.Contains(diff, "rename from") {
		t.Errorf("diff unexpectedly contains a rename:\n%s", diff)
	}
	if err := checkPatch(testBase, nil, []byte(diff)); err != nil {
		t.Errorf("generated diff does not apply: %v", err)
	}
}

func TestDraftDiffShadowedBaseFile(t *testing.T) {
	// base has file a/b.txt; the draft replaces the directory with file a.
	root := testEnv(t)
	id := "20260105-test-task"
	base := map[string]string{"a/b.txt": "under\n\n"}
	mkTask(t, root, id, base)
	if _, errs := applyEdits(id, "model", base, nil, []editReq{
		{Path: "a/b.txt", Delete: boolp(true)},
		{Path: "a", Content: strp("file\n")},
	}); len(errs) > 0 {
		t.Fatal(errs)
	}
	diff, err := draftDiff(id, "model", base)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(diff, "diff --git a/a b/a") || !strings.Contains(diff, "deleted file mode") {
		t.Errorf("diff missing file/dir replacement:\n%s", diff)
	}
	if err := checkPatch(base, nil, []byte(diff)); err != nil {
		t.Errorf("generated diff does not apply: %v", err)
	}
}

func TestDraftDiffOverlayFileOverBaseFile(t *testing.T) {
	// base has file a; the draft replaces it with directory a/b.txt.
	root := testEnv(t)
	id := "20260105-test-task"
	base := map[string]string{"a": "was a file\n\n"}
	mkTask(t, root, id, base)
	if _, errs := applyEdits(id, "model", base, nil, []editReq{
		{Path: "a", Delete: boolp(true)},
		{Path: "a/b.txt", Content: strp("now a dir\n")},
	}); len(errs) > 0 {
		t.Fatal(errs)
	}
	diff, err := draftDiff(id, "model", base)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(diff, "diff --git a/a b/a") || !strings.Contains(diff, "new file mode 100644") {
		t.Errorf("diff missing file/dir replacement:\n%s", diff)
	}
	if err := checkPatch(base, nil, []byte(diff)); err != nil {
		t.Errorf("generated diff does not apply: %v", err)
	}
}

func TestCheckPatch(t *testing.T) {
	base := map[string]string{
		"a.txt": "hello\n\n",
		"b.txt": "line one\nline two\nline three\n\n",
	}
	valid := "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1,2 +1,2 @@\n-hello\n+changed\n \n"
	if err := checkPatch(base, nil, []byte(valid)); err != nil {
		t.Errorf("valid patch rejected: %v", err)
	}
	addNew := "diff --git a/n.txt b/n.txt\nnew file mode 100644\n--- /dev/null\n+++ b/n.txt\n@@ -0,0 +1 @@\n+hi\n"
	if err := checkPatch(base, nil, []byte(addNew)); err != nil {
		t.Errorf("new-file patch rejected: %v", err)
	}
	ren := "diff --git a/a.txt b/renamed.txt\nsimilarity index 100%\nrename from a.txt\nrename to renamed.txt\n"
	if err := checkPatch(base, nil, []byte(ren)); err != nil {
		t.Errorf("rename patch rejected: %v", err)
	}

	bad := []struct {
		name  string
		patch string
		want  string // substring of the error text
	}{
		{"garbage", "this is not a diff\n", ""},
		{"context mismatch", "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1,2 +1,2 @@\n-wrong\n+changed\n \n", "patch failed"},
		{"file missing from base", "diff --git a/ghost.txt b/ghost.txt\n--- a/ghost.txt\n+++ b/ghost.txt\n@@ -1 +1 @@\n-x\n+y\n", "No such file or directory"},
		{"bare @@ hunk", "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@\n-hello\n+changed\n", ""},
		{"unsafe path", "diff --git a/../evil b/../evil\n--- a/../evil\n+++ b/../evil\n@@ -1 +1 @@\n-x\n+y\n", "unsafe path"},
		{"absolute path", "diff --git a/x b/x\n--- /etc/passwd\n+++ b/x\n@@ -1 +1 @@\n-x\n+y\n", "unsafe path"},
	}
	for _, c := range bad {
		t.Run(c.name, func(t *testing.T) {
			err := checkPatch(base, nil, []byte(c.patch))
			if err == nil {
				t.Fatalf("patch accepted, want rejection")
			}
			if c.want != "" && !strings.Contains(err.Error(), c.want) {
				t.Errorf("error %q missing %q", err.Error(), c.want)
			}
			if strings.TrimSpace(err.Error()) == "" {
				t.Error("empty error text")
			}
		})
	}
}

func TestPatchPaths(t *testing.T) {
	// a "-" content line that looks like a header must not be parsed as one
	patch := "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1,3 +1,3 @@\n x\n--- not a header\n y\n"
	got, err := patchPaths([]byte(patch))
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(got, []string{"a.txt"}) {
		t.Errorf("patchPaths = %v, want [a.txt]", got)
	}

	// quoted paths with spaces
	qpatch := "diff --git \"a/a b\" \"b/a b\"\n--- \"a/a b\"\t2026-01-01 00:00:00\n+++ \"b/a b\"\n@@ -1 +1 @@\n-x\n+y\n"
	got, err = patchPaths([]byte(qpatch))
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(got, []string{"a b"}) {
		t.Errorf("patchPaths = %v, want [a b]", got)
	}

	// rename patch: only the diff --git line carries the paths
	rpatch := "diff --git a/old.txt b/new.txt\nsimilarity index 100%\nrename from old.txt\nrename to new.txt\n"
	got, err = patchPaths([]byte(rpatch))
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(got, []string{"old.txt", "new.txt"}) {
		t.Errorf("patchPaths = %v, want [old.txt new.txt]", got)
	}

	if _, err := patchPaths([]byte("diff --git a/.. b/..\n")); err == nil {
		t.Error("unsafe path accepted")
	}
}

func TestTaskBaseCache(t *testing.T) {
	root := testEnv(t)
	id := "20260105-test-task"
	mkTask(t, root, id, map[string]string{"a.txt": "hello\n\n"})

	b1, _, err := taskBase(id)
	if err != nil {
		t.Fatal(err)
	}
	if b1["a.txt"] != "hello\n\n" {
		t.Fatalf("taskBase = %q", b1["a.txt"])
	}
	b2, _, _ := taskBase(id)
	if len(b1) != 1 || b2["a.txt"] != "hello\n\n" {
		t.Fatal("cache lookup changed the result")
	}

	// same mtime: the cached parse stays even though the file changed
	snap := filepath.Join(root, "tasks", id, "snapshot.txt")
	st, _ := os.Stat(snap)
	mkTask(t, root, id, map[string]string{"a.txt": "rewritten\n\n"})
	os.Chtimes(snap, st.ModTime(), st.ModTime())
	b3, _, _ := taskBase(id)
	if b3["a.txt"] != "hello\n\n" {
		t.Error("same-mtime rewrite should hit the cache")
	}

	// new mtime: re-parse
	mkTask(t, root, id, map[string]string{"a.txt": "rewritten\n\n"})
	os.Chtimes(snap, st.ModTime().Add(2*time.Second), st.ModTime().Add(2*time.Second))
	b4, _, err := taskBase(id)
	if err != nil {
		t.Fatal(err)
	}
	if b4["a.txt"] != "rewritten\n\n" {
		t.Error("new-mtime rewrite should re-parse")
	}
}

// ---- handlers ----

const htok = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

func mkHTask(t *testing.T, root string) string {
	t.Helper()
	id := "20260105-handler-task"
	mkTask(t, root, id, testBase)
	raw := `{"id":"` + id + `","token":"` + htok + `"}`
	if err := os.WriteFile(filepath.Join(root, "tasks", id, "task.json"), []byte(raw), 0o644); err != nil {
		t.Fatal(err)
	}
	return id
}

func serveDraft(t *testing.T, method, target, body string) *httptest.ResponseRecorder {
	t.Helper()
	mux := http.NewServeMux()
	mux.HandleFunc("POST /t/{id}/{token}/edits", editsPost)
	mux.HandleFunc("GET /t/{id}/{token}/draft", draftGet)
	mux.HandleFunc("POST /t/{id}/{token}/draft/submit", draftSubmit)
	var rd strings.Reader
	req := httptest.NewRequest(method, target, &rd)
	if body != "" {
		req = httptest.NewRequest(method, target, strings.NewReader(body))
	}
	req.Header.Set("Content-Type", "application/json")
	rec := httptest.NewRecorder()
	mux.ServeHTTP(rec, req)
	return rec
}

// TestDraftRoundTripExactBase is the end-to-end proof that base content is
// exact and generated diffs apply to the real repo: a real git repo with the
// shapes the repomix snapshot parser gets wrong, base.tar.gz created via
// git archive exactly like cmdCreate does, then for each file a
// search/replace near EOF, a whole-file write and a delete — each draft's
// diff must pass git apply --check against a clean checkout of the repo —
// plus a new-file case.
func TestDraftRoundTripExactBase(t *testing.T) {
	root := testEnv(t)
	id := "20260105-e2e-task"

	files := map[string]string{
		"trailing.txt": "one\ntwo\n",  // trailing newline
		"notrail.txt":  "one\ntwo",    // no trailing newline
		"blanks.txt":   "one\n\n\n\n", // 3 trailing blank lines
		"crlf.txt":     "one\r\ntwo\r\n",
		"dashes.txt":   "================\nnot a header\n================\ntail\n",
		"empty.txt":    "",
		"unicode.txt":  "héllo\n日本語\n",
	}
	repo := filepath.Join(root, "repo")
	os.MkdirAll(repo, 0o755)
	for _, c := range [][]string{
		{"init", "-q"}, {"config", "user.email", "t@t"}, {"config", "user.name", "t"},
	} {
		if out, err := gitRun(repo, c...); err != nil {
			t.Fatalf("git %v: %v: %s", c, err, out)
		}
	}
	for p, c := range files {
		dst := filepath.Join(repo, filepath.FromSlash(p))
		if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(dst, []byte(c), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	for _, c := range [][]string{{"add", "-A"}, {"commit", "-q", "-m", "base"}} {
		if out, err := gitRun(repo, c...); err != nil {
			t.Fatalf("git %v: %v: %s", c, err, out)
		}
	}

	// base.tar.gz, exactly as cmdCreate writes it
	tdir := filepath.Join(root, "tasks", id)
	os.MkdirAll(tdir, 0o755)
	if err := writeGitArchive(repo, "HEAD", filepath.Join(tdir, "base.tar.gz")); err != nil {
		t.Fatal(err)
	}
	// and the swept snapshot fixture, built by hand like mkTask does: every
	// repo file went through the sweep, so the base keeps them all. Blocks
	// need a newline separator: real repomix content always ends with one,
	// and without it a no-trailing-newline file glues itself to the next
	// block's delimiter and the parser drops that block.
	var sb strings.Builder
	for p, c := range files {
		sb.WriteString("================\nFile: " + p + "\n================\n" + c)
		if !strings.HasSuffix(c, "\n") {
			sb.WriteByte('\n')
		}
	}
	if err := os.WriteFile(filepath.Join(tdir, "snapshot.txt"), []byte(sb.String()), 0o644); err != nil {
		t.Fatal(err)
	}
	base, unswept, err := taskBase(id)
	if err != nil {
		t.Fatal(err)
	}
	if len(base) != len(files) {
		t.Fatalf("base has %d files, want %d", len(base), len(files))
	}
	if len(unswept) != 0 {
		t.Fatalf("fully-swept repo has unswept paths %v", sortedKeys(unswept))
	}
	for p, want := range files {
		if base[p] != want {
			t.Errorf("base[%q] = %q, want the exact bytes %q", p, base[p], want)
		}
	}

	// the real repo checkout the generated diffs must apply against
	co := filepath.Join(root, "checkout")
	if out, err := gitRun(root, "-c", "core.autocrlf=false", "clone", "--quiet", "--no-hardlinks", repo, co); err != nil {
		t.Fatalf("clone: %v: %s", err, out)
	}

	applies := 0
	checkApply := func(who, kind, diff string) {
		t.Helper()
		if diff == "" {
			t.Errorf("%s / %s: empty diff", who, kind)
			return
		}
		pf := filepath.Join(root, "check.patch")
		if err := os.WriteFile(pf, []byte(diff), 0o644); err != nil {
			t.Fatal(err)
		}
		var stderr bytes.Buffer
		c := exec.Command("git", "-C", co, "-c", "core.autocrlf=false",
			"apply", "--check", "--whitespace=nowarn", pf)
		c.Stderr = &stderr
		if err := c.Run(); err != nil {
			t.Errorf("%s / %s: git apply --check failed: %v: %s", who, kind, err, stderr.String())
			return
		}
		applies++
		t.Logf("E2E %-22s %-14s apply OK", who, kind)
	}
	runCase := func(who, kind string, edits []editReq) {
		t.Helper()
		if _, errs := applyEdits(id, who, base, unswept, edits); len(errs) > 0 {
			t.Fatalf("%s / %s: edits failed: %v", who, kind, errs)
		}
		diff, err := draftDiff(id, who, base)
		if err != nil {
			t.Fatalf("%s / %s: draftDiff: %v", who, kind, err)
		}
		checkApply(who, kind, diff)
	}

	// search/replace near EOF (empty.txt has nothing to search: a 422)
	sr := map[string][2]string{
		"trailing.txt": {"two", "TWO"},
		"notrail.txt":  {"two", "TWO"},
		"blanks.txt":   {"one", "ONE"},
		"crlf.txt":     {"two", "TWO"},
		"dashes.txt":   {"not a header", "IS a header"},
		"unicode.txt":  {"日本語", "nihongo"},
	}
	for _, p := range sortedMapKeys(sr) {
		e := sr[p]
		runCase("sr-"+p, "search/replace", []editReq{{Path: p, Search: strp(e[0]), Replace: strp(e[1])}})
	}
	if _, errs := applyEdits(id, "sr-empty", base, unswept, []editReq{{Path: "empty.txt", Search: strp("x"), Replace: strp("y")}}); len(errs) != 1 || errs[0].Error != "not found" {
		t.Errorf("search on empty.txt: errs = %v, want one 'not found'", errs)
	}

	// whole-file writes (EOL style kept; overlay content asserted)
	writes := []struct{ path, in, want string }{
		{"trailing.txt", "one\nTWO", "one\nTWO\n"}, // trailing newline appended
		{"notrail.txt", "one\nNEW", "one\nNEW"},    // base has none: none appended
		{"blanks.txt", "one\nX", "one\nX\n"},
		{"crlf.txt", "one\nTWO\n", "one\r\nTWO\r\n"}, // LF converted to CRLF
		{"dashes.txt", "================\nIS a header\n================\ntail\n", "================\nIS a header\n================\ntail\n"},
		{"empty.txt", "x", "x"}, // empty base: no adaptation
		{"unicode.txt", "héllo\nnihongo\n", "héllo\nnihongo\n"},
	}
	for _, c := range writes {
		runCase("wf-"+c.path, "whole-file", []editReq{{Path: c.path, Content: strp(c.in)}})
		got, _ := readDraft(id, "wf-"+c.path)
		if got[c.path] != c.want {
			t.Errorf("wf-%s overlay = %q, want %q", c.path, got[c.path], c.want)
		}
	}

	// deletes
	for _, p := range sortedMapKeys(files) {
		runCase("del-"+p, "delete", []editReq{{Path: p, Delete: boolp(true)}})
	}

	// a new file
	runCase("new", "new file", []editReq{{Path: "brand.txt", Content: strp("brand new\n")}})

	if applies != len(sr)+len(writes)+len(files)+1 {
		t.Errorf("checked %d diffs, expected %d", applies, len(sr)+len(writes)+len(files)+1)
	}
}

func sortedMapKeys[V any](m map[string]V) []string {
	ks := make([]string, 0, len(m))
	for k := range m {
		ks = append(ks, k)
	}
	sort.Strings(ks)
	return ks
}

func TestEditsPostHandler(t *testing.T) {
	root := testEnv(t)
	id := mkHTask(t, root)
	base := "/t/" + id + "/" + htok

	rec := serveDraft(t, "POST", base+"/edits?name=Neon", `{"edits":[{"path":"b.txt","search":"line two","replace":"LINE TWO"}]}`)
	if rec.Code != 200 {
		t.Fatalf("code %d: %s", rec.Code, rec.Body.String())
	}
	if !strings.Contains(rec.Body.String(), `"files_changed": 1`) {
		t.Errorf("body: %s", rec.Body.String())
	}

	// a fresh who: the draft overlay is per (task, who), so this 422 must
	// also leave that who's draft untouched
	rec = serveDraft(t, "POST", base+"/edits?name=spark", `{"edits":[{"path":"b.txt","search":"line","replace":"X"}]}`)
	if rec.Code != 422 {
		t.Fatalf("code %d, want 422: %s", rec.Code, rec.Body.String())
	}
	want := `"ok": false`
	if !strings.Contains(rec.Body.String(), want) || !strings.Contains(rec.Body.String(), `"matched 3 times"`) ||
		!strings.Contains(rec.Body.String(), `"index": 0`) || !strings.Contains(rec.Body.String(), `"path": "b.txt"`) {
		t.Errorf("422 body: %s", rec.Body.String())
	}

	for _, c := range []struct {
		name   string
		target string
		body   string
		code   int
	}{
		{"bad name", base + "/edits?name=bad+name", `{"edits":[{"path":"b.txt","content":"x"}]}`, 400},
		{"missing name", base + "/edits", `{"edits":[{"path":"b.txt","content":"x"}]}`, 400},
		{"bad JSON", base + "/edits?name=neon", `{"edits":[`, 400},
		{"missing edits", base + "/edits?name=neon", `{}`, 400},
		{"bad path", base + "/edits?name=neon", `{"edits":[{"path":"../x","content":"no"}]}`, 400},
		{"backslash path", base + "/edits?name=neon", `{"edits":[{"path":"a\\b","content":"no"}]}`, 400},
	} {
		t.Run(c.name, func(t *testing.T) {
			rec := serveDraft(t, "POST", c.target, c.body)
			if rec.Code != c.code {
				t.Errorf("code %d, want %d: %s", rec.Code, c.code, rec.Body.String())
			}
		})
	}

	// wrong token: 404 like every route
	rec = serveDraft(t, "POST", "/t/"+id+"/"+"0123456789abcdef0123456789abcdef"+"/edits?name=neon", `{"edits":[]}`)
	if rec.Code != 404 {
		t.Errorf("wrong token: code %d, want 404", rec.Code)
	}
}

func TestDraftGetAndSubmitHandlers(t *testing.T) {
	root := testEnv(t)
	id := mkHTask(t, root)
	base := "/t/" + id + "/" + htok

	// empty draft: GET is empty, submit is 409
	rec := serveDraft(t, "GET", base+"/draft?name=neon", "")
	if rec.Code != 200 || rec.Body.String() != "" {
		t.Fatalf("empty draft GET: code %d body %q", rec.Code, rec.Body.String())
	}
	rec = serveDraft(t, "POST", base+"/draft/submit?name=neon", "")
	if rec.Code != 409 {
		t.Fatalf("empty draft submit: code %d, want 409", rec.Code)
	}

	// an edit, then the diff, then submit
	rec = serveDraft(t, "POST", base+"/edits?name=neon", `{"edits":[{"path":"b.txt","search":"line two","replace":"LINE TWO"}]}`)
	if rec.Code != 200 {
		t.Fatalf("edits: code %d: %s", rec.Code, rec.Body.String())
	}
	rec = serveDraft(t, "GET", base+"/draft?name=neon", "")
	if rec.Code != 200 || !strings.Contains(rec.Body.String(), "+LINE TWO") {
		t.Fatalf("draft GET: code %d body:\n%s", rec.Code, rec.Body.String())
	}
	if ct := rec.Header().Get("Content-Type"); !strings.HasPrefix(ct, "text/plain") {
		t.Errorf("draft Content-Type = %q", ct)
	}
	rec = serveDraft(t, "POST", base+"/draft/submit?name=neon", "")
	if rec.Code != 200 {
		t.Fatalf("submit: code %d: %s", rec.Code, rec.Body.String())
	}
	if !strings.Contains(rec.Body.String(), `"ok": true`) || !strings.Contains(rec.Body.String(), `"diff": "`) {
		t.Errorf("submit body: %s", rec.Body.String())
	}

	// the stored patch is on disk under diffs/ and is a real applicable diff
	entries, _ := os.ReadDir(filepath.Join(root, "tasks", id, "diffs"))
	found := ""
	for _, e := range entries {
		if strings.HasSuffix(e.Name(), "-neon.patch") {
			found = e.Name()
		}
	}
	if found == "" {
		t.Fatalf("no stored patch in diffs/: %v", entries)
	}
	b, err := os.ReadFile(filepath.Join(root, "tasks", id, "diffs", found))
	if err != nil {
		t.Fatal(err)
	}
	if err := checkPatch(testBase, nil, b); err != nil {
		t.Errorf("stored draft diff does not apply: %v", err)
	}

	// bad name on the draft routes: 400
	rec = serveDraft(t, "GET", base+"/draft", "")
	if rec.Code != 400 {
		t.Errorf("draft GET without name: code %d, want 400", rec.Code)
	}
	rec = serveDraft(t, "POST", base+"/draft/submit?name=BAD!", "")
	if rec.Code != 400 {
		t.Errorf("submit with bad name: code %d, want 400", rec.Code)
	}
}

// ---- unswept base paths: the blocker fix ----

// secretContent is the committed-but-never-swept file's content. The draft
// diff must never contain it: a delete or search/replace on the unswept path
// would otherwise echo it back, and the search error text would be a guessing
// oracle.
const secretContent = "HUNTER2-TOPSECRET-DO-NOT-LEAK\n"

// mkSweptTask builds the blocker fixture: a real repo with a committed
// secret.key, base.tar.gz from git archive exactly as cmdCreate writes it,
// and a hand-built snapshot fixture WITHOUT secret.key (repomix left it out
// of the snapshot, so the secret sweep never saw it). Returns the task's
// base and unswept set.
func mkSweptTask(t *testing.T, root, id string) (map[string]string, map[string]bool) {
	t.Helper()
	tdir := filepath.Join(root, "tasks", id)
	if err := os.MkdirAll(tdir, 0o755); err != nil {
		t.Fatal(err)
	}
	files := map[string]string{
		"README.md":  "read me\n",
		"src/app.go": "package main\n",
		secretKey:    secretContent,
	}
	repo := filepath.Join(root, "repo")
	os.MkdirAll(repo, 0o755)
	for _, c := range [][]string{
		{"init", "-q"}, {"config", "user.email", "t@t"}, {"config", "user.name", "t"},
	} {
		if out, err := gitRun(repo, c...); err != nil {
			t.Fatalf("git %v: %v: %s", c, err, out)
		}
	}
	for p, c := range files {
		dst := filepath.Join(repo, filepath.FromSlash(p))
		if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(dst, []byte(c), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	if out, err := gitRun(repo, "add", "-A"); err != nil {
		t.Fatalf("git add: %v: %s", err, out)
	}
	if out, err := gitRun(repo, "commit", "-q", "-m", "base"); err != nil {
		t.Fatalf("git commit: %v: %s", err, out)
	}
	if err := writeGitArchive(repo, "HEAD", filepath.Join(tdir, "base.tar.gz")); err != nil {
		t.Fatal(err)
	}
	// the snapshot fixture: built by hand, WITHOUT secret.key
	var sb strings.Builder
	for _, p := range []string{"README.md", "src/app.go"} {
		sb.WriteString("================\nFile: " + p + "\n================\n" + files[p])
	}
	if err := os.WriteFile(filepath.Join(tdir, "snapshot.txt"), []byte(sb.String()), 0o644); err != nil {
		t.Fatal(err)
	}
	base, unswept, err := taskBase(id)
	if err != nil {
		t.Fatal(err)
	}
	return base, unswept
}

const secretKey = "secret.key"

// TestUnsweptPathsRefused is the regression test for the blocker: base.tar.gz
// holds the whole tree, including files repomix leaves out that the secret
// sweep never saw. Edits (any kind) to such a path must be refused with 422
// "path not in snapshot" — a delete or search/replace would leak the unswept
// content through the draft diff, a whole-file write would forge a new-file
// diff that collides with the real repo — checkPatch must reject raw patches
// touching it, and a genuinely new path must still work.
func TestUnsweptPathsRefused(t *testing.T) {
	root := testEnv(t)
	id := "20260105-swept-task"
	base, unswept := mkSweptTask(t, root, id)

	// the base keeps only the swept paths, with the archive's exact bytes
	if len(base) != 2 || base["README.md"] != "read me\n" || base["src/app.go"] != "package main\n" {
		t.Fatalf("base = %q, want exactly the two swept paths with exact bytes", base)
	}
	if _, ok := base[secretKey]; ok {
		t.Fatalf("unswept %s leaked into the base", secretKey)
	}
	if !unswept[secretKey] || unswept["README.md"] || unswept["src/app.go"] {
		t.Fatalf("unswept = %v, want %s (and at most repo dir entries like src), never swept paths", sortedKeys(unswept), secretKey)
	}

	// unit level: every edit kind is refused, nothing is written
	kinds := []struct {
		name string
		edit editReq
	}{
		{"delete", editReq{Path: secretKey, Delete: boolp(true)}},
		{"whole-file write", editReq{Path: secretKey, Content: strp("overwrite\n")}},
		{"search/replace", editReq{Path: secretKey, Search: strp("HUNTER2"), Replace: strp("x")}},
	}
	for _, k := range kinds {
		n, errs := applyEdits(id, "model", base, unswept, []editReq{k.edit})
		if len(errs) != 1 || errs[0].Error != "path not in snapshot" || errs[0].Path != secretKey {
			t.Fatalf("%s: errs = %v, want one 'path not in snapshot' for %s", k.name, errs, secretKey)
		}
		if n != 0 {
			t.Errorf("%s: filesChanged = %d, want 0", k.name, n)
		}
	}
	if _, err := os.Stat(filepath.Join(root, "tasks", id, "drafts")); !os.IsNotExist(err) {
		t.Error("refused edits created a draft directory")
	}

	// handler level: all three kinds get 422 with the errors list
	raw := `{"id":"` + id + `","token":"` + htok + `"}`
	if err := os.WriteFile(filepath.Join(root, "tasks", id, "task.json"), []byte(raw), 0o644); err != nil {
		t.Fatal(err)
	}
	hbase := "/t/" + id + "/" + htok
	for _, k := range kinds {
		body, err := json.Marshal(struct {
			Edits []editReq `json:"edits"`
		}{[]editReq{k.edit}})
		if err != nil {
			t.Fatal(err)
		}
		rec := serveDraft(t, "POST", hbase+"/edits?name=model", string(body))
		if rec.Code != 422 {
			t.Fatalf("%s: code %d, want 422: %s", k.name, rec.Code, rec.Body.String())
		}
		for _, want := range []string{`"ok": false`, `"path": "` + secretKey + `"`, "path not in snapshot"} {
			if !strings.Contains(rec.Body.String(), want) {
				t.Errorf("%s: 422 body missing %q: %s", k.name, want, rec.Body.String())
			}
		}
	}

	// draftDiff never contains the secret's path or content — before and
	// after a legit edit elsewhere
	diff, err := draftDiff(id, "model", base)
	if err != nil {
		t.Fatal(err)
	}
	if diff != "" {
		t.Fatalf("draft of refused edits is not empty:\n%s", diff)
	}
	if _, errs := applyEdits(id, "model", base, unswept, []editReq{
		{Path: "README.md", Search: strp("read me"), Replace: strp("READ ME")},
	}); len(errs) > 0 {
		t.Fatal(errs)
	}
	diff, err = draftDiff(id, "model", base)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(diff, "+READ ME") {
		t.Fatalf("legit edit missing from the draft diff:\n%s", diff)
	}
	for _, leak := range []string{secretKey, "HUNTER2", "TOPSECRET", "DO-NOT-LEAK"} {
		if strings.Contains(diff, leak) {
			t.Fatalf("draft diff leaks %q:\n%s", leak, diff)
		}
	}

	// checkPatch rejects patches touching the unswept path: a modification
	// (git's context check would be a guessing oracle) and a new-file patch
	// (a diff that collides with the real repo)
	modPatch := "diff --git a/secret.key b/secret.key\n--- a/secret.key\n+++ b/secret.key\n@@ -1 +1 @@\n-HUNTER2-TOPSECRET-DO-NOT-LEAK\n+x\n"
	if err := checkPatch(base, unswept, []byte(modPatch)); err == nil || !strings.Contains(err.Error(), "path not in snapshot") {
		t.Fatalf("modification patch on %s: err = %v, want 'path not in snapshot'", secretKey, err)
	}
	newPatch := "diff --git a/secret.key b/secret.key\nnew file mode 100644\n--- /dev/null\n+++ b/secret.key\n@@ -0,0 +1 @@\n+guess\n"
	if err := checkPatch(base, unswept, []byte(newPatch)); err == nil || !strings.Contains(err.Error(), "path not in snapshot") {
		t.Fatalf("new-file patch on %s: err = %v, want 'path not in snapshot'", secretKey, err)
	}
	// a patch on a swept path still validates
	okPatch := "diff --git a/README.md b/README.md\n--- a/README.md\n+++ b/README.md\n@@ -1 +1 @@\n-read me\n+swept\n"
	if err := checkPatch(base, unswept, []byte(okPatch)); err != nil {
		t.Fatalf("patch on a swept path rejected: %v", err)
	}

	// a genuinely new path (in neither the snapshot nor the archive) still
	// works — unit level and through the handler
	n, errs := applyEdits(id, "model2", base, unswept, []editReq{{Path: "brand-new.txt", Content: strp("brand new\n")}})
	if len(errs) > 0 || n != 1 {
		t.Fatalf("new path: n=%d errs=%v, want 1 change, no errors", n, errs)
	}
	rec := serveDraft(t, "POST", hbase+"/edits?name=model3", `{"edits":[{"path":"brand-new2.txt","content":"also new\n"}]}`)
	if rec.Code != 200 {
		t.Fatalf("new path via handler: code %d, want 200: %s", rec.Code, rec.Body.String())
	}
}
