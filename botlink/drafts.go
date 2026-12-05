// drafts.go — per-(task, model) draft overlay on top of the task's swept
// base (base.tar.gz limited to the snapshot's paths; see taskBase): the
// edits API (whole-file writes, search/replace, deletes — refused for repo
// paths the secret sweep never saw), git diff generation for a draft, and
// apply-check validation of raw posted diffs.
// Routes and JSON shapes are fixed by botlink/LIFECYCLE.md.
//
// Draft layout (see the contract):
//
//	<taskdir>/drafts/<who>/files/<repo-relative path>   full new content
//	<taskdir>/drafts/<who>/deleted.txt                  deleted paths, one per line
package main

import (
	"archive/tar"
	"bytes"
	"compress/gzip"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"net/http"
	"os"
	"os/exec"
	"path"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	maxEditFile    = 2 << 20  // 2 MB per file (whole-file write or search/replace result)
	maxEditRequest = 16 << 20 // 16 MB per edits request (http.MaxBytesReader)
)

// ---- base content ----

// baseCache keeps one parsed base per task id, keyed by the source file's
// mtime (base.tar.gz for new tasks, snapshot.txt for old ones — plus the
// snapshot's mtime for archive tasks, since the snapshot filters them) and
// capped at 32 entries. The cached maps are shared and must be treated as
// read-only.
var baseCache = struct {
	sync.Mutex
	m map[string]baseCached
}{m: map[string]baseCached{}}

type baseCached struct {
	src       string
	mtime     time.Time
	snapMtime time.Time
	files     map[string]string
	unswept   map[string]bool
}

// hasGitSegment reports whether any /-separated segment of p is ".git"
// (case-insensitive). Writing draft or base files under a .git directory
// would let a draft forge git config or hooks inside the temp repos used
// for diff generation (RCE), so such paths are always rejected.
func hasGitSegment(p string) bool {
	for _, seg := range strings.Split(p, "/") {
		if strings.EqualFold(seg, ".git") {
			return true
		}
	}
	return false
}

// parseBaseArchive reads a gzipped git archive into the exact bytes of every
// regular file (files) and the set of every entry path it holds (paths):
// files is the content map, paths also covers directories, symlinks and other
// entry types, because an edit to any repo path that exists in the archive
// must be refused, not just regular files. Regular files only for content;
// pax headers and any path with a .git segment are skipped in both.
func parseBaseArchive(p string) (files map[string]string, paths map[string]bool, err error) {
	f, err := os.Open(p)
	if err != nil {
		return nil, nil, err
	}
	defer f.Close()
	zr, err := gzip.NewReader(f)
	if err != nil {
		return nil, nil, err
	}
	defer zr.Close()
	files = map[string]string{}
	paths = map[string]bool{}
	tr := tar.NewReader(zr)
	for {
		hdr, err := tr.Next()
		if err == io.EOF {
			break
		}
		if err != nil {
			return nil, nil, err
		}
		if hdr.Typeflag == tar.TypeXGlobalHeader || hdr.Typeflag == tar.TypeXHeader {
			continue // tar metadata, not a repo path
		}
		name := strings.TrimSuffix(hdr.Name, "/")
		if name == "" || hasGitSegment(name) {
			continue
		}
		paths[name] = true
		if hdr.Typeflag != tar.TypeReg {
			continue
		}
		b, err := io.ReadAll(tr)
		if err != nil {
			return nil, nil, err
		}
		files[name] = string(b)
	}
	return files, paths, nil
}

// writeGitArchive writes a gzipped tar archive of the commit in repo to dst:
// the exact base bytes for the edits/diff machinery. Created by cmdCreate
// from the clean clone of the pinned commit; never served over HTTP.
func writeGitArchive(repo, commit, dst string) error {
	c := exec.Command("git", "-C", repo, "archive", "--format=tar", commit)
	out, err := c.StdoutPipe()
	if err != nil {
		return err
	}
	if err := c.Start(); err != nil {
		return err
	}
	f, err := os.Create(dst)
	if err != nil {
		c.Process.Kill()
		c.Wait()
		return err
	}
	zw := gzip.NewWriter(f)
	_, copyErr := io.Copy(zw, out)
	zErr := zw.Close()
	fErr := f.Close()
	wErr := c.Wait()
	for _, e := range []error{copyErr, zErr, fErr, wErr} {
		if e != nil {
			return e
		}
	}
	return nil
}

// taskBase returns the task's base files and the set of unswept repo paths.
// The archive holds the WHOLE tree of the pinned commit, including files
// repomix leaves out (.gitignore'd, default-ignored, binaries) that the
// secret sweep never saw — so files is the exact bytes from base.tar.gz
// limited to the paths that are also keys of parseSnapshot(snapshot.txt)
// (the swept set), and unswept is the archive's full path list (every entry
// type: a write to a repo directory path collides with the real repo too)
// minus those keys: edits to those repo paths are refused with
// "path not in snapshot" (a delete or search/replace would leak their
// unswept content through the draft diff; a write would forge a new-file
// diff that collides with the real repo). Old tasks without an archive fall
// back to parsing the repomix snapshot (all of it swept; unswept is nil).
// Both results are cached per task id, keyed by the archive's and the
// snapshot's mtime, capped at 32 entries.
func taskBase(id string) (files map[string]string, unswept map[string]bool, err error) {
	tdir := filepath.Join(dir, "tasks", id)
	arc := filepath.Join(tdir, "base.tar.gz")
	snap := filepath.Join(tdir, "snapshot.txt")
	src := arc
	haveArc := true
	st, err := os.Stat(arc)
	if err != nil {
		src = snap
		haveArc = false
		st, err = os.Stat(snap)
	}
	if err != nil {
		return nil, nil, err
	}
	// An archive task is filtered by its snapshot, so the snapshot must
	// exist and its mtime is part of the cache key.
	var snapMod time.Time
	if haveArc {
		sst, serr := os.Stat(snap)
		if serr != nil {
			return nil, nil, fmt.Errorf("snapshot unavailable for %s: %w", id, serr)
		}
		snapMod = sst.ModTime()
	}
	baseCache.Lock()
	e, ok := baseCache.m[id]
	baseCache.Unlock()
	if ok && e.src == src && e.mtime.Equal(st.ModTime()) && e.snapMtime.Equal(snapMod) {
		return e.files, e.unswept, nil
	}
	if haveArc {
		var all map[string]string // every regular file in the archive
		var paths map[string]bool // every entry path in the archive
		all, paths, err = parseBaseArchive(src)
		if err == nil {
			var b []byte
			if b, err = os.ReadFile(snap); err == nil {
				var swept map[string]string // the swept path set -> content
				if swept, err = parseSnapshot(b); err == nil {
					files = make(map[string]string, len(swept))
					for p, c := range all {
						if _, ok := swept[p]; ok {
							files[p] = c
						}
					}
					unswept = make(map[string]bool, len(paths))
					for p := range paths {
						if _, ok := swept[p]; !ok {
							unswept[p] = true
						}
					}
				}
			}
		}
	} else {
		var b []byte
		if b, err = os.ReadFile(src); err == nil {
			files, err = parseSnapshot(b)
		}
	}
	if err != nil {
		return nil, nil, fmt.Errorf("parse base for %s: %w", id, err)
	}
	baseCache.Lock()
	if len(baseCache.m) >= 32 {
		for k := range baseCache.m { // full: evict any one entry
			delete(baseCache.m, k)
			break
		}
	}
	baseCache.m[id] = baseCached{src: src, mtime: st.ModTime(), snapMtime: snapMod, files: files, unswept: unswept}
	baseCache.Unlock()
	return files, unswept, nil
}

// ---- overlay state ----

func draftDir(id, who string) string {
	return filepath.Join(dir, "tasks", id, "drafts", who)
}

// validPath enforces the contract's path rules for draft files: clean and
// relative — no absolute path, no ".." segment, no ".git" segment
// (case-insensitive, checked both before and after path.Clean), no
// backslash, no NUL, not empty. It returns the path.Clean-normalized form;
// harmless variations like "a/./b" are accepted and normalized, anything
// whose cleaned form would point outside the overlay is rejected.
func validPath(p string) (string, bool) {
	if p == "" || path.IsAbs(p) {
		return "", false
	}
	if strings.Contains(p, "\\") || strings.Contains(p, "\x00") || hasGitSegment(p) {
		return "", false
	}
	for _, seg := range strings.Split(p, "/") {
		if seg == ".." {
			return "", false
		}
	}
	c := path.Clean(p)
	if c == "." || c == ".." || strings.HasPrefix(c, "../") || path.IsAbs(c) || hasGitSegment(c) {
		return "", false
	}
	return c, true
}

// readDraft loads the current overlay state for (id, who): the full content
// of every draft file and the deleted paths. A missing draft directory is an
// empty state.
func readDraft(id, who string) (files map[string]string, deleted []string) {
	files = map[string]string{}
	root := filepath.Join(draftDir(id, who), "files")
	filepath.WalkDir(root, func(p string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() || !d.Type().IsRegular() {
			return nil // missing root or non-file entry: not part of the draft
		}
		rel, err := filepath.Rel(root, p)
		if err != nil {
			return nil
		}
		b, err := os.ReadFile(p)
		if err != nil {
			return nil
		}
		files[filepath.ToSlash(rel)] = string(b)
		return nil
	})
	if b, err := os.ReadFile(filepath.Join(draftDir(id, who), "deleted.txt")); err == nil {
		for _, line := range strings.Split(string(b), "\n") {
			line = strings.TrimSuffix(line, "\r")
			if p, ok := validPath(line); ok {
				deleted = append(deleted, p)
			}
		}
	}
	return files, deleted
}

// editReq is one edit of a POST edits body. Pointers distinguish "field
// absent" from an empty string, so a whole-file write of "" is expressible.
type editReq struct {
	Path    string  `json:"path"`
	Content *string `json:"content"`
	Search  *string `json:"search"`
	Replace *string `json:"replace"`
	Delete  *bool   `json:"delete"`
}

// editErr is one entry of the 422 errors list.
type editErr struct {
	Index int    `json:"index"`
	Path  string `json:"path"`
	Error string `json:"error"`
}

func sortedKeys(m map[string]bool) []string {
	ks := make([]string, 0, len(m))
	for k := range m {
		ks = append(ks, k)
	}
	sort.Strings(ks)
	return ks
}

// ---- per-draft locking ----

// draftMu serializes draft mutations and diff generation per (task, who):
// one model, one draft — no interleaved overlay writes, no torn diffs.
var draftMu = struct {
	sync.Mutex
	m map[string]*sync.Mutex
}{m: map[string]*sync.Mutex{}}

// lockDraft locks the (id, who) draft and returns the unlock function.
func lockDraft(id, who string) func() {
	draftMu.Lock()
	mu, ok := draftMu.m[id+"/"+who]
	if !ok {
		mu = &sync.Mutex{}
		draftMu.m[id+"/"+who] = mu
	}
	draftMu.Unlock()
	mu.Lock()
	return mu.Unlock
}

// matchEOL adapts a whole-file write to the base file's line-ending style:
// a CRLF base (contains "\r\n") gets CRLF content (every lone "\n" becomes
// "\r\n"), and a base ending with a newline gets a trailing newline
// appended when the new content lacks one. New files are returned
// unchanged.
func matchEOL(base, nc string) string {
	crlf := strings.Contains(base, "\r\n")
	if crlf {
		var sb strings.Builder
		for i := 0; i < len(nc); i++ {
			if nc[i] == '\n' && (i == 0 || nc[i-1] != '\r') {
				sb.WriteString("\r\n")
			} else {
				sb.WriteByte(nc[i])
			}
		}
		nc = sb.String()
	}
	if strings.HasSuffix(base, "\n") && !strings.HasSuffix(nc, "\n") {
		if crlf {
			nc += "\r\n"
		} else {
			nc += "\n"
		}
	}
	return nc
}

// applyEdits applies a batch of edits to the (id, who) draft overlay.
// All-or-nothing: every edit is computed in memory against the current draft
// (falling back to base) first, and nothing is written unless the whole
// batch is valid. base is the task's swept base (taskBase's files) and is
// never modified; unswept is taskBase's set of repo paths that are in the
// full archive but not in the snapshot — any edit to one of those is
// refused ("path not in snapshot"), so unswept bytes are never read,
// echoed back or diffed. filesChanged counts the distinct paths whose
// effective content or existence this request changed.
func applyEdits(id, who string, base map[string]string, unswept map[string]bool, edits []editReq) (filesChanged int, errs []editErr) {
	if len(edits) == 0 {
		return 0, nil
	}
	beforeFiles, beforeDeleted := readDraft(id, who)
	beforeDel := map[string]bool{}
	for _, p := range beforeDeleted {
		beforeDel[p] = true
	}
	files := make(map[string]string, len(beforeFiles))
	for k, v := range beforeFiles {
		files[k] = v
	}
	del := map[string]bool{}
	for k := range beforeDel {
		del[k] = true
	}

	// effective content of p in this state: the draft file, else the base
	// file, else absent (deleted paths count as absent).
	content := func(f map[string]string, d map[string]bool, p string) (string, bool) {
		if c, ok := f[p]; ok {
			return c, true
		}
		if d[p] {
			return "", false
		}
		c, ok := base[p]
		return c, ok
	}
	fail := func(i int, p, msg string) {
		errs = append(errs, editErr{Index: i, Path: p, Error: msg})
	}
	// overlayPathOK rejects writes that would collide with an existing
	// overlay file or directory (caught up front so materialization cannot
	// fail halfway through and break the all-or-nothing promise).
	overlayPathOK := func(i int, p string) bool {
		for anc := path.Dir(p); anc != "." && anc != "/"; anc = path.Dir(anc) {
			if _, isFile := files[anc]; isFile {
				fail(i, p, "path is inside existing file "+anc)
				return false
			}
		}
		for existing := range files {
			if existing != p && strings.HasPrefix(existing, p+"/") {
				fail(i, p, "path would replace existing directory "+p)
				return false
			}
		}
		return true
	}

	for i, e := range edits {
		p, ok := validPath(e.Path)
		if !ok {
			fail(i, e.Path, "bad path")
			continue
		}
		// Unswept repo path (in the full archive, not in the snapshot):
		// refuse before any kind of edit can read, echo or diff its bytes.
		if unswept[p] {
			fail(i, p, "path not in snapshot")
			continue
		}
		isDel := e.Delete != nil && *e.Delete
		isSearch := e.Search != nil || e.Replace != nil
		isContent := e.Content != nil
		kinds := 0
		for _, k := range []bool{isDel, isSearch, isContent} {
			if k {
				kinds++
			}
		}
		if kinds != 1 {
			fail(i, e.Path, "edit must set exactly one of content, search/replace, or delete")
			continue
		}
		switch {
		case isDel:
			if _, exists := content(files, del, p); !exists {
				fail(i, p, "file not found")
				continue
			}
			delete(files, p)
			del[p] = true
		case isSearch:
			if e.Search == nil || *e.Search == "" {
				fail(i, p, "search must be non-empty")
				continue
			}
			if !overlayPathOK(i, p) {
				continue
			}
			cur, ok := content(files, del, p)
			if !ok {
				fail(i, p, "file not found")
				continue
			}
			replace := ""
			if e.Replace != nil {
				replace = *e.Replace
			}
			switch n := strings.Count(cur, *e.Search); {
			case n == 0:
				fail(i, p, "not found")
				continue
			case n > 1:
				fail(i, p, fmt.Sprintf("matched %d times", n))
				continue
			}
			nc := strings.Replace(cur, *e.Search, replace, 1)
			if len(nc) > maxEditFile {
				fail(i, p, "content exceeds 2 MB")
				continue
			}
			files[p] = nc
		default: // whole-file write
			if !overlayPathOK(i, p) {
				continue
			}
			nc := *e.Content
			if bc, inBase := base[p]; inBase {
				nc = matchEOL(bc, nc) // keep the base file's line-ending style
			}
			if len(nc) > maxEditFile {
				fail(i, p, "content exceeds 2 MB")
				continue
			}
			files[p] = nc
			delete(del, p) // a whole-file write to a deleted path un-deletes it
		}
	}
	if len(errs) > 0 {
		return 0, errs // nothing written
	}

	// filesChanged: distinct paths whose effective state changed.
	touched := map[string]bool{}
	for p := range beforeFiles {
		touched[p] = true
	}
	for p := range files {
		touched[p] = true
	}
	for p := range beforeDel {
		touched[p] = true
	}
	for p := range del {
		touched[p] = true
	}
	for p := range touched {
		c1, ok1 := content(beforeFiles, beforeDel, p)
		c2, ok2 := content(files, del, p)
		if ok1 != ok2 || c1 != c2 {
			filesChanged++
		}
	}

	// Materialize: the overlay holds exactly the files whose draft content
	// differs from base; deleted.txt holds the deleted paths.
	droot := draftDir(id, who)
	froot := filepath.Join(droot, "files")
	for p, c := range files {
		if bc, inBase := base[p]; inBase && bc == c {
			os.Remove(filepath.Join(froot, filepath.FromSlash(p))) // back at base: no overlay file
			continue
		}
		dst := filepath.Join(froot, filepath.FromSlash(p))
		if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
			errs = append(errs, editErr{Index: -1, Path: p, Error: "write: " + err.Error()})
			continue
		}
		if err := os.WriteFile(dst, []byte(c), 0o644); err != nil {
			errs = append(errs, editErr{Index: -1, Path: p, Error: "write: " + err.Error()})
		}
	}
	for p := range beforeFiles { // paths that left the overlay (un-deleted to base)
		if _, still := files[p]; !still {
			os.Remove(filepath.Join(froot, filepath.FromSlash(p)))
		}
	}
	dpath := filepath.Join(droot, "deleted.txt")
	if len(del) == 0 {
		os.Remove(dpath)
	} else {
		var sb strings.Builder
		for _, p := range sortedKeys(del) {
			sb.WriteString(p)
			sb.WriteByte('\n')
		}
		if err := os.MkdirAll(droot, 0o755); err != nil || os.WriteFile(dpath, []byte(sb.String()), 0o644) != nil {
			errs = append(errs, editErr{Index: -1, Error: "write deleted.txt failed"})
		}
	}
	if len(errs) > 0 {
		return 0, errs
	}
	syncUp(id, "drafts")
	return filesChanged, nil
}

// ---- diff generation ----

// gitRun runs git in dir with core.autocrlf=false and returns combined output.
func gitRun(dir string, args ...string) (string, error) {
	c := exec.Command("git", append([]string{"-C", dir, "-c", "core.autocrlf=false"}, args...)...)
	out, err := c.CombinedOutput()
	return string(out), err
}

// gitOut is gitRun with stdout and stderr separated, so diff text comes back
// clean even if git prints hints on stderr.
func gitOut(dir string, args ...string) (string, error) {
	c := exec.Command("git", append([]string{"-C", dir, "-c", "core.autocrlf=false"}, args...)...)
	var stderr bytes.Buffer
	c.Stderr = &stderr
	out, err := c.Output()
	if err != nil {
		return string(out), fmt.Errorf("git %s: %v: %s", strings.Join(args, " "), err, strings.TrimSpace(stderr.String()))
	}
	return string(out), nil
}

// draftDiff renders the (id, who) draft overlay as a unified git diff against
// the base snapshot: a temp git repo holds the base files for the touched
// paths, the overlay (writes and deletes) is applied on top, and
// git diff --cached against the base commit produces the patch. "" means no
// changes. The temp repo is removed afterwards.
func draftDiff(id, who string, base map[string]string) (string, error) {
	overlay, del := readDraft(id, who)
	dset := map[string]bool{}
	for _, p := range del {
		dset[p] = true
	}
	if len(overlay) == 0 && len(dset) == 0 {
		return "", nil
	}
	// Base files needed in the temp repo: every touched path, plus base files
	// that collide with an overlay path (file vs directory), so the diff can
	// show those as deletions and git never hits EISDIR.
	need := map[string]string{} // base files written into the base commit
	remov := map[string]bool{}  // of those, the ones the overlay deletes/shadows
	mark := func(p string) {
		if c, ok := base[p]; ok {
			need[p] = c
		}
	}
	for p := range overlay {
		mark(p)
		// base file at an ancestor of an overlay path must make way (file -> dir)
		for anc := path.Dir(p); anc != "." && anc != "/"; anc = path.Dir(anc) {
			if _, ok := base[anc]; ok {
				mark(anc)
				remov[anc] = true
			}
		}
	}
	for p := range dset {
		mark(p)
		remov[p] = true
	}
	for bp := range base { // base files under an overlay path are shadowed
		if _, isOverlay := overlay[bp]; isOverlay {
			continue
		}
		for anc := path.Dir(bp); anc != "." && anc != "/"; anc = path.Dir(anc) {
			if _, ok := overlay[anc]; ok {
				mark(bp)
				remov[bp] = true
				break
			}
		}
	}

	tmp, err := os.MkdirTemp("", "botlink-diff-*")
	if err != nil {
		return "", err
	}
	defer os.RemoveAll(tmp)
	for _, c := range [][]string{
		{"init", "-q"},
		{"config", "user.email", "botlink@localhost"},
		{"config", "user.name", "botlink"},
	} {
		if out, err := gitRun(tmp, c...); err != nil {
			return "", fmt.Errorf("git %s: %v: %s", strings.Join(c, " "), err, strings.TrimSpace(out))
		}
	}
	for p, c := range need {
		if hasGitSegment(p) {
			continue // never write into the temp repo's .git (RCE)
		}
		dst := filepath.Join(tmp, filepath.FromSlash(p))
		if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
			return "", err
		}
		if err := os.WriteFile(dst, []byte(c), 0o644); err != nil {
			return "", err
		}
	}
	if out, err := gitRun(tmp, "add", "-A"); err != nil {
		return "", fmt.Errorf("git add: %v: %s", err, strings.TrimSpace(out))
	}
	if out, err := gitRun(tmp, "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "base"); err != nil {
		return "", fmt.Errorf("git commit: %v: %s", err, strings.TrimSpace(out))
	}
	// Apply the overlay: removals first, then writes.
	for p := range remov {
		os.Remove(filepath.Join(tmp, filepath.FromSlash(p)))
	}
	for p, c := range overlay {
		dst := filepath.Join(tmp, filepath.FromSlash(p))
		if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
			return "", err
		}
		if fi, err := os.Stat(dst); err == nil && fi.IsDir() {
			os.Remove(dst) // empty dir left by a shadowed base file; best effort
		}
		if err := os.WriteFile(dst, []byte(c), 0o644); err != nil {
			return "", err
		}
	}
	if out, err := gitRun(tmp, "add", "-A"); err != nil {
		return "", fmt.Errorf("git add: %v: %s", err, strings.TrimSpace(out))
	}
	return gitOut(tmp, "diff", "--cached", "--no-renames")
}

// ---- apply-check on raw diffs ----

// readQuoted reads one C-style quoted token starting at s[pos]; git quotes
// paths with special characters this way in diffs.
func readQuoted(s string, pos int) (tok string, next int, ok bool) {
	if pos >= len(s) || s[pos] != '"' {
		return "", 0, false
	}
	var sb strings.Builder
	for i := pos + 1; i < len(s); i++ {
		switch s[i] {
		case '\\':
			if i+1 < len(s) {
				i++
			}
			sb.WriteByte(s[i])
		case '"':
			return sb.String(), i + 1, true
		default:
			sb.WriteByte(s[i])
		}
	}
	return "", 0, false
}

// patchPaths extracts the file paths a unified diff touches, from its
// `diff --git a/X b/Y` lines and its `--- a/X` / `+++ b/Y` header pairs. A
// "---" line only counts when the next line is a "+++" line (and vice
// versa), so identical-looking content lines inside hunks cannot confuse
// it. Paths come back without their a/ b/ prefixes, with /dev/null skipped
// and quoted paths unquoted. Any path that is not clean and relative is an
// error: the paths are used as filesystem paths under a temp repo.
func patchPaths(patch []byte) ([]string, error) {
	var out []string
	seen := map[string]bool{}
	add := func(tok string) error {
		tok = strings.TrimSuffix(tok, "\r")
		if tok == "" || tok == "/dev/null" {
			return nil
		}
		p, ok := validPath(tok)
		if !ok {
			return fmt.Errorf("patch touches unsafe path %q", tok)
		}
		if !seen[p] {
			seen[p] = true
			out = append(out, p)
		}
		return nil
	}
	strip := func(tok string) string {
		if strings.HasPrefix(tok, "a/") || strings.HasPrefix(tok, "b/") {
			return tok[2:]
		}
		return tok
	}
	tok := func(rest string) string { // path up to the tab before a timestamp
		if i := strings.IndexByte(rest, '\t'); i >= 0 {
			return rest[:i]
		}
		return rest
	}
	unquote := func(s string) string {
		if len(s) >= 2 && s[0] == '"' && s[len(s)-1] == '"' {
			if u, err := strconv.Unquote(s); err == nil {
				return u
			}
			return s[1 : len(s)-1]
		}
		return s
	}
	lines := strings.Split(string(patch), "\n")
	for i := 0; i < len(lines); i++ {
		line := lines[i]
		if strings.HasPrefix(line, "diff --git ") {
			rest := strings.TrimSuffix(line[len("diff --git "):], "\r")
			var x, y string
			if strings.HasPrefix(rest, `"`) {
				if a, n, ok := readQuoted(rest, 0); ok {
					if b, _, ok2 := readQuoted(strings.TrimLeft(rest[n:], " "), 0); ok2 {
						x, y = a, b
					}
				}
			} else if j := strings.Index(rest, " b/"); j > 0 {
				x, y = rest[:j], rest[j+3:]
			}
			for _, t := range []string{x, y} {
				if t == "" {
					continue
				}
				if err := add(strip(unquote(t))); err != nil {
					return nil, err
				}
			}
			continue
		}
		if !strings.HasPrefix(line, "--- ") {
			continue
		}
		if i+1 >= len(lines) || !strings.HasPrefix(lines[i+1], "+++ ") {
			continue // content line that happens to look like a header
		}
		minus := strings.TrimSuffix(line[4:], "\r")
		plus := strings.TrimSuffix(lines[i+1][4:], "\r")
		if err := add(strip(unquote(tok(minus)))); err != nil {
			return nil, err
		}
		if err := add(strip(unquote(tok(plus)))); err != nil {
			return nil, err
		}
		i++ // consume the paired +++ line
	}
	return out, nil
}

// checkPatch validates a raw unified diff by writing only the base files it
// touches into a temp git repo and running `git apply --check` there. base
// is the task's swept base (taskBase's files), unswept its unswept path set:
// a patch touching an unswept repo path is rejected up front ("path not in
// snapshot") — the git apply --check context matching would otherwise be a
// guessing oracle for unswept content, and a new-file patch for an unswept
// path would collide with the real repo. On failure the returned error
// carries git's stderr; nothing is stored.
func checkPatch(base map[string]string, unswept map[string]bool, patch []byte) error {
	paths, err := patchPaths(patch)
	if err != nil {
		return err
	}
	for _, p := range paths {
		if unswept[p] {
			return fmt.Errorf("%s: path not in snapshot", p)
		}
	}
	root, err := os.MkdirTemp("", "botlink-check-*")
	if err != nil {
		return err
	}
	defer os.RemoveAll(root)
	repo := filepath.Join(root, "repo")
	if err := os.Mkdir(repo, 0o755); err != nil {
		return err
	}
	if out, err := gitRun(repo, "init", "-q"); err != nil {
		return fmt.Errorf("git init: %v: %s", err, strings.TrimSpace(out))
	}
	for _, p := range paths {
		c, ok := base[p]
		if !ok {
			continue // a path the patch creates; git apply --check is the judge
		}
		dst := filepath.Join(repo, filepath.FromSlash(p))
		if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
			return err
		}
		if err := os.WriteFile(dst, []byte(c), 0o644); err != nil {
			return err
		}
	}
	pf := filepath.Join(root, "check.patch")
	if err := os.WriteFile(pf, patch, 0o644); err != nil {
		return err
	}
	c := exec.Command("git", "-C", repo, "-c", "core.autocrlf=false",
		"apply", "--check", "--whitespace=nowarn", pf)
	var stderr bytes.Buffer
	c.Stderr = &stderr
	if err := c.Run(); err != nil {
		msg := strings.TrimSpace(stderr.String())
		if msg == "" {
			msg = "git apply --check: " + err.Error()
		}
		return errors.New(msg)
	}
	return nil
}

// ---- HTTP handlers ----

// writeJSON marshals v (with the indented style the existing JSON routes
// use) and writes it with harden's headers.
func writeJSON(w http.ResponseWriter, code int, v interface{}) {
	raw, _ := json.MarshalIndent(v, "", " ")
	writeBytes(w, code, "application/json", append(raw, '\n'))
}

// draftWho validates the name query parameter the draft routes require.
// whoRe (declared in events.go) is the contract's name rule:
// [a-z0-9._-]{1,40} after lowercasing.
func draftWho(r *http.Request) (string, bool) {
	who := strings.ToLower(r.URL.Query().Get("name"))
	if !whoRe.MatchString(who) {
		return "", false
	}
	return who, true
}

// editsPost handles POST /t/{id}/{token}/edits?name=<who> — the whole-file /
// search-replace / delete edit API that replaces hand-written diffs.
// 400 on bad JSON, bad who or bad path; 422 with the per-edit errors list
// (nothing written); 200 {"ok":true,"files_changed":N}.
func editsPost(w http.ResponseWriter, r *http.Request) {
	t := loadTask(r.PathValue("id"), r.PathValue("token"))
	if t == nil {
		notFound(w)
		return
	}
	who, ok := draftWho(r)
	if !ok {
		writeStr(w, 400, "text/plain; charset=utf-8", "bad name\n")
		return
	}
	unlock := lockDraft(t.ID, who)
	defer unlock()
	r.Body = http.MaxBytesReader(w, r.Body, maxEditRequest)
	body, err := io.ReadAll(r.Body)
	if err != nil {
		writeStr(w, 413, "text/plain; charset=utf-8", "empty or too large\n")
		return
	}
	var req struct {
		Edits []editReq `json:"edits"`
	}
	if err := json.Unmarshal(body, &req); err != nil {
		writeStr(w, 400, "text/plain; charset=utf-8", "bad JSON: "+err.Error()+"\n")
		return
	}
	if req.Edits == nil {
		writeStr(w, 400, "text/plain; charset=utf-8", "missing edits array\n")
		return
	}
	for _, e := range req.Edits {
		if _, ok := validPath(e.Path); !ok {
			writeStr(w, 400, "text/plain; charset=utf-8", "bad path: "+strconv.Quote(e.Path)+"\n")
			return
		}
	}
	base, unswept, err := taskBase(t.ID)
	if err != nil {
		http.Error(w, "snapshot unavailable", 500)
		return
	}
	n, errs := applyEdits(t.ID, who, base, unswept, req.Edits)
	if len(errs) > 0 {
		writeJSON(w, 422, struct {
			OK     bool      `json:"ok"`
			Errors []editErr `json:"errors"`
		}{false, errs})
		return
	}
	writeJSON(w, 200, struct {
		OK           bool `json:"ok"`
		FilesChanged int  `json:"files_changed"`
	}{true, n})
}

// draftGet handles GET /t/{id}/{token}/draft?name=<who>: the draft as a
// unified git diff against the base snapshot (empty body if no changes).
func draftGet(w http.ResponseWriter, r *http.Request) {
	t := loadTask(r.PathValue("id"), r.PathValue("token"))
	if t == nil {
		notFound(w)
		return
	}
	who, ok := draftWho(r)
	if !ok {
		writeStr(w, 400, "text/plain; charset=utf-8", "bad name\n")
		return
	}
	unlock := lockDraft(t.ID, who)
	defer unlock()
	base, _, err := taskBase(t.ID)
	if err != nil {
		http.Error(w, "snapshot unavailable", 500)
		return
	}
	diff, err := draftDiff(t.ID, who, base)
	if err != nil {
		http.Error(w, "diff failed", 500)
		return
	}
	writeStr(w, 200, "text/plain; charset=utf-8", diff)
}

// draftSubmit handles POST /t/{id}/{token}/draft/submit?name=<who>: stores
// the generated draft diff via the existing storePatch (as a posted diff)
// and returns its file name; 409 when the draft is empty.
func draftSubmit(w http.ResponseWriter, r *http.Request) {
	t := loadTask(r.PathValue("id"), r.PathValue("token"))
	if t == nil {
		notFound(w)
		return
	}
	who, ok := draftWho(r)
	if !ok {
		writeStr(w, 400, "text/plain; charset=utf-8", "bad name\n")
		return
	}
	unlock := lockDraft(t.ID, who)
	defer unlock()
	base, _, err := taskBase(t.ID)
	if err != nil {
		http.Error(w, "snapshot unavailable", 500)
		return
	}
	diff, err := draftDiff(t.ID, who, base)
	if err != nil {
		http.Error(w, "diff failed", 500)
		return
	}
	if diff == "" {
		writeStr(w, 409, "text/plain; charset=utf-8", "empty draft\n")
		return
	}
	fname, err := storePatch(t, []byte(diff), who)
	if err != nil {
		http.Error(w, "write failed", 500)
		return
	}
	writeJSON(w, 200, struct {
		OK   bool   `json:"ok"`
		Diff string `json:"diff"`
	}{true, fname})
}
