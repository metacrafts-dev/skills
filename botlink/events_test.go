// Tests for the P1 lifecycle pieces: validation helpers, state derivation,
// events.jsonl/meta.json round-trips, drafts counting, and the status/wait
// routes (through the same ServeMux patterns cmdServe registers).

package main

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"
)

// setTestDir points the package globals at a throwaway data dir with the
// rclone sync off, and restores them when the test ends.
func setTestDir(t *testing.T) string {
	t.Helper()
	oldDir, oldRemote := dir, remote
	dir = t.TempDir()
	remote = ""
	t.Cleanup(func() { dir, remote = oldDir, oldRemote })
	return dir
}

func writeTaskJSON(t *testing.T, id, token string) {
	t.Helper()
	tdir := filepath.Join(dir, "tasks", id)
	if err := os.MkdirAll(tdir, 0o755); err != nil {
		t.Fatal(err)
	}
	raw, err := json.Marshal(task{ID: id, Title: "t", Token: token, Created: "now", Repo: "r", BaseSHA: "sha"})
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(tdir, "task.json"), raw, 0o644); err != nil {
		t.Fatal(err)
	}
}

func newLifecycleMux() *http.ServeMux {
	mux := http.NewServeMux()
	mux.HandleFunc("POST /t/{id}/{token}/status", statusPost)
	mux.HandleFunc("GET /t/{id}/{token}/status", statusGet)
	mux.HandleFunc("GET /t/{id}/{token}/status/set", statusSet)
	mux.HandleFunc("GET /t/{id}/{token}/wait", waitTask)
	return mux
}

func callLifecycle(t *testing.T, mux *http.ServeMux, method, target, body string) *httptest.ResponseRecorder {
	t.Helper()
	var rd io.Reader
	if body != "" {
		rd = strings.NewReader(body)
	}
	r := httptest.NewRequest(method, target, rd)
	w := httptest.NewRecorder()
	mux.ServeHTTP(w, r)
	return w
}

func TestValidWho(t *testing.T) {
	cases := []struct {
		in, want string
		ok       bool
	}{
		{"neon", "neon", true},
		{"Neon", "neon", true},
		{"NEON", "neon", true},
		{"model.2-beta_x", "model.2-beta_x", true},
		{strings.Repeat("a", 40), strings.Repeat("a", 40), true},
		{"", "", false},
		{strings.Repeat("a", 41), strings.Repeat("a", 41), false},
		{"bad name", "bad name", false},
		{"user@host", "user@host", false},
		{"harness:x", "harness:x", false},
		{"café", "café", false},
	}
	for _, c := range cases {
		got, ok := validWho(c.in)
		if ok != c.ok || got != c.want {
			t.Errorf("validWho(%q) = (%q, %v), want (%q, %v)", c.in, got, ok, c.want, c.ok)
		}
	}
}

func TestValidState(t *testing.T) {
	for _, s := range []string{"created", "delivered", "started", "progress", "completed", "failed", "picked_up"} {
		if !validState(s) {
			t.Errorf("validState(%q) = false, want true", s)
		}
	}
	for _, s := range []string{"", "banana", "Created", "PICKED_UP", "picked up", "in_progress", "progressing"} {
		if validState(s) {
			t.Errorf("validState(%q) = true, want false", s)
		}
	}
}

func TestClampPct(t *testing.T) {
	cases := []struct{ in, want int }{
		{-100, -1}, {-2, -1}, {-1, -1}, {0, 0}, {42, 42}, {100, 100}, {101, 100}, {9999, 100},
	}
	for _, c := range cases {
		if got := clampPct(c.in); got != c.want {
			t.Errorf("clampPct(%d) = %d, want %d", c.in, got, c.want)
		}
	}
}

func TestTruncNote(t *testing.T) {
	if got := truncNote("short"); got != "short" {
		t.Errorf("truncNote(short) = %q", got)
	}
	if got := truncNote(strings.Repeat("a", 4000)); len(got) != 4000 {
		t.Errorf("4000-note changed: %d", len(got))
	}
	if got := truncNote(strings.Repeat("a", 4001)); got != strings.Repeat("a", 4000) {
		t.Errorf("4001 ascii runes not cut to 4000: %d", len(got))
	}
	if got := truncNote(strings.Repeat("é", 3000)); len(got) != 6000 {
		t.Errorf("3000 multibyte runes under the char cap were cut: %d bytes", len(got))
	}
	if got := truncNote(strings.Repeat("é", 5000)); got != strings.Repeat("é", 4000) {
		t.Errorf("5000 multibyte runes not cut to 4000 chars")
	}
}

func TestDeriveState(t *testing.T) {
	ev := func(state string, pct int) event { return event{State: state, Pct: pct} }
	cases := []struct {
		name      string
		evs       []event
		wantState string
		wantPct   int
	}{
		{"no events", nil, "created", -1},
		{"created only", []event{ev("created", -1)}, "created", -1},
		{"started", []event{ev("created", -1), ev("started", -1)}, "started", -1},
		{"progress after started", []event{ev("created", -1), ev("started", -1), ev("progress", 40)}, "progress", 40},
		{"last progress pct wins", []event{ev("created", -1), ev("started", -1), ev("progress", 40), ev("progress", 60)}, "progress", 60},
		{"completed after progress", []event{ev("created", -1), ev("started", -1), ev("progress", 40), ev("completed", 100)}, "completed", 100},
		{"completed without pct", []event{ev("created", -1), ev("completed", -1)}, "completed", 100},
		{"completed freezes at 100 not last progress", []event{ev("created", -1), ev("started", -1), ev("progress", 60), ev("completed", -1)}, "completed", 100},
		{"failed", []event{ev("created", -1), ev("failed", -1)}, "failed", -1},
		{"failed keeps last pct", []event{ev("created", -1), ev("progress", 30), ev("failed", -1)}, "failed", 30},
		{"picked_up after completed", []event{ev("created", -1), ev("completed", 100), ev("picked_up", -1)}, "picked_up", 100},
		{"picked_up after pctless completed", []event{ev("created", -1), ev("progress", 50), ev("completed", -1), ev("picked_up", -1)}, "picked_up", 100},
		{"progress after completed is progress again", []event{ev("created", -1), ev("completed", 100), ev("progress", 90)}, "progress", 90},
		{"pct persists past a pctless event", []event{ev("created", -1), ev("progress", 20), ev("started", -1)}, "started", 20},
		{"delivered", []event{ev("created", -1), ev("delivered", -1)}, "delivered", -1},
		{"only progress", []event{ev("progress", 5)}, "progress", 5},
	}
	for _, c := range cases {
		state, pct := deriveState(c.evs)
		if state != c.wantState || pct != c.wantPct {
			t.Errorf("%s: deriveState = (%q, %d), want (%q, %d)", c.name, state, pct, c.wantState, c.wantPct)
		}
	}
}

func TestAppendReadEvents(t *testing.T) {
	setTestDir(t)
	id := "20060102-task-ab01"
	writeTaskJSON(t, id, newToken())
	for i, e := range []event{
		{State: "created", Who: "creator", Pct: -1},
		{State: "started", Who: "neon", Note: "begin", Pct: -1},
		{State: "progress", Who: "neon", Note: "half", Pct: 50},
	} {
		if err := appendEvent(id, e); err != nil {
			t.Fatalf("appendEvent %d: %v", i, err)
		}
	}
	evs, err := readEvents(id)
	if err != nil {
		t.Fatal(err)
	}
	if len(evs) != 3 {
		t.Fatalf("got %d events, want 3", len(evs))
	}
	if evs[0].State != "created" || evs[0].Who != "creator" {
		t.Errorf("first event = %+v", evs[0])
	}
	if evs[0].TS == "" {
		t.Error("appendEvent did not stamp TS")
	}
	if _, err := time.Parse(time.RFC3339, evs[0].TS); err != nil {
		t.Errorf("TS %q is not RFC3339: %v", evs[0].TS, err)
	}
	// one line of the file must carry exactly the contract's JSON keys
	raw, err := os.ReadFile(eventsPath(id))
	if err != nil {
		t.Fatal(err)
	}
	var m map[string]any
	if err := json.Unmarshal(raw[:strings.IndexByte(string(raw), '\n')], &m); err != nil {
		t.Fatalf("first line not valid JSON: %v", err)
	}
	for _, k := range []string{"ts", "state", "who", "note", "pct"} {
		if _, ok := m[k]; !ok {
			t.Errorf("event line missing key %q: %v", k, m)
		}
	}
}

func TestAppendEventConcurrent(t *testing.T) {
	setTestDir(t)
	id := "20060102-task-ab02"
	writeTaskJSON(t, id, newToken())
	var wg sync.WaitGroup
	for i := 0; i < 50; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			if err := appendEvent(id, event{State: "progress", Who: "bot", Note: strconv.Itoa(i), Pct: i % 101}); err != nil {
				t.Errorf("append %d: %v", i, err)
			}
		}(i)
	}
	wg.Wait()
	evs, err := readEvents(id)
	if err != nil {
		t.Fatal(err)
	}
	if len(evs) != 50 {
		t.Fatalf("got %d events after 50 concurrent appends, want 50", len(evs))
	}
}

func TestReadEventsTolerant(t *testing.T) {
	setTestDir(t)
	id := "20060102-task-ab03"
	writeTaskJSON(t, id, newToken())
	evs, err := readEvents(id)
	if err != nil || len(evs) != 0 {
		t.Fatalf("missing file: readEvents = (%v, %v), want empty, no error", evs, err)
	}
	body := "not json\n\n{\"state\":\"started\",\"who\":\"n\",\"note\":\"\",\"pct\":-1}\n{broken\n"
	if err := os.WriteFile(eventsPath(id), []byte(body), 0o644); err != nil {
		t.Fatal(err)
	}
	evs, err = readEvents(id)
	if err != nil {
		t.Fatal(err)
	}
	if len(evs) != 1 || evs[0].State != "started" {
		t.Fatalf("malformed lines not skipped: %+v", evs)
	}
}

func TestMetaRoundTrip(t *testing.T) {
	setTestDir(t)
	id := "20060102-task-ab04"
	writeTaskJSON(t, id, newToken())
	m, err := readMeta(id)
	if err != nil || len(m) != 0 {
		t.Fatalf("missing meta: readMeta = (%v, %v), want empty map, no error", m, err)
	}
	in := map[string]string{"source_session": "sess", "root_dir": "/repo/dir", "model_hint": ""}
	if err := writeMeta(id, in); err != nil {
		t.Fatal(err)
	}
	got, err := readMeta(id)
	if err != nil {
		t.Fatal(err)
	}
	for k, v := range in {
		if got[k] != v {
			t.Errorf("meta[%q] = %q, want %q", k, got[k], v)
		}
	}
}

func TestCountDrafts(t *testing.T) {
	setTestDir(t)
	id := "20060102-task-ab05"
	writeTaskJSON(t, id, newToken())
	if m := countDrafts(id); len(m) != 0 {
		t.Errorf("missing drafts dir gives %v, want {}", m)
	}
	root := filepath.Join(dir, "tasks", id, "drafts")
	os.MkdirAll(filepath.Join(root, "neon", "files", "sub"), 0o755)
	os.WriteFile(filepath.Join(root, "neon", "files", "a.txt"), []byte("x"), 0o644)
	os.WriteFile(filepath.Join(root, "neon", "files", "sub", "b.go"), []byte("y"), 0o644)
	os.WriteFile(filepath.Join(root, "neon", "deleted.txt"), []byte("old.txt\n\nother/c.txt\n"), 0o644)
	os.MkdirAll(filepath.Join(root, "spark", "files"), 0o755) // no deleted.txt
	os.WriteFile(filepath.Join(root, "spark", "files", "c.md"), []byte("z"), 0o644)
	m := countDrafts(id)
	if m["neon"] != 4 {
		t.Errorf("neon = %d, want 4 (2 files + 2 deleted lines)", m["neon"])
	}
	if m["spark"] != 1 {
		t.Errorf("spark = %d, want 1", m["spark"])
	}
	if len(m) != 2 {
		t.Errorf("drafts map = %v, want exactly neon+spark", m)
	}
}

func TestStatusRoutes(t *testing.T) {
	setTestDir(t)
	id, tok := "20060102-task-ab06", strings.Repeat("ab", 16)
	writeTaskJSON(t, id, tok)
	mux := newLifecycleMux()
	base := "/t/" + id + "/" + tok

	if w := callLifecycle(t, mux, "GET", "/t/"+id+"/"+strings.Repeat("ff", 16)+"/status", ""); w.Code != 404 {
		t.Errorf("wrong token: code %d, want 404", w.Code)
	}

	w := callLifecycle(t, mux, "GET", base+"/status", "")
	if w.Code != 200 {
		t.Fatalf("initial GET status: code %d body %s", w.Code, w.Body)
	}
	var full statusFull
	if err := json.Unmarshal(w.Body.Bytes(), &full); err != nil {
		t.Fatalf("bad status JSON: %v", err)
	}
	if full.State != "created" || full.Pct != -1 || full.Meta == nil || len(full.Events) != 0 || len(full.Drafts) != 0 {
		t.Errorf("initial status = %+v", full)
	}

	// POST status: happy path (who is lowercased)
	w = callLifecycle(t, mux, "POST", base+"/status", `{"state":"started","who":"Neon","note":"begin"}`)
	if w.Code != 200 {
		t.Fatalf("POST started: code %d body %s", w.Code, w.Body)
	}
	var resp statusResp
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatal(err)
	}
	if !resp.OK || resp.State != "started" || resp.Pct != -1 {
		t.Errorf("POST started resp = %+v", resp)
	}

	// validation failures
	for _, body := range []string{
		`{"state":"progress","who":"bad name"}`, // bad who
		`{"state":"hmm","who":"neon"}`,          // bad state
		`{"state":"started"}`,                   // missing who
		`{`,                                     // bad json
	} {
		if w := callLifecycle(t, mux, "POST", base+"/status", body); w.Code != 400 {
			t.Errorf("POST status %q: code %d, want 400", body, w.Code)
		}
	}

	// pct is clamped to 100
	w = callLifecycle(t, mux, "POST", base+"/status", `{"state":"progress","who":"neon","pct":250}`)
	if w.Code != 200 {
		t.Fatalf("POST progress: code %d", w.Code)
	}
	json.Unmarshal(w.Body.Bytes(), &resp)
	if resp.State != "progress" || resp.Pct != 100 {
		t.Errorf("clamped progress resp = %+v", resp)
	}

	// note is truncated to 4000
	w = callLifecycle(t, mux, "POST", base+"/status", `{"state":"progress","who":"neon","pct":10,"note":"`+strings.Repeat("x", 5000)+`"}`)
	if w.Code != 200 {
		t.Fatalf("POST long note: code %d", w.Code)
	}
	evs, _ := readEvents(id)
	if n := len(evs); n == 0 {
		t.Fatal("no events stored")
	} else if len(evs[n-1].Note) != 4000 {
		t.Errorf("stored note len = %d, want 4000", len(evs[n-1].Note))
	}

	// GET form
	w = callLifecycle(t, mux, "GET", base+"/status/set?state=progress&who=neon&pct=40", "")
	if w.Code != 200 {
		t.Fatalf("status/set: code %d body %s", w.Code, w.Body)
	}
	json.Unmarshal(w.Body.Bytes(), &resp)
	if !resp.OK || resp.State != "progress" || resp.Pct != 40 {
		t.Errorf("status/set resp = %+v", resp)
	}
	for _, target := range []string{
		base + "/status/set?state=progress&who=neon&pct=abc", // bad pct
		base + "/status/set?state=picked_up&who=harness",     // GET form must reject picked_up
		base + "/status/set?state=exploded&who=neon",         // bad state
		base + "/status/set?state=progress&who=bad+name",     // bad who
		base + "/status/set?state=progress",                  // missing who
	} {
		if w := callLifecycle(t, mux, "GET", target, ""); w.Code != 400 {
			t.Errorf("GET %s: code %d, want 400", target, w.Code)
		}
	}

	// GET status carries events, meta and the drafts overview
	os.MkdirAll(filepath.Join(dir, "tasks", id, "drafts", "neon", "files"), 0o755)
	os.WriteFile(filepath.Join(dir, "tasks", id, "drafts", "neon", "files", "a.txt"), []byte("x"), 0o644)
	os.WriteFile(filepath.Join(dir, "tasks", id, "drafts", "neon", "deleted.txt"), []byte("gone.txt\n"), 0o644)
	if err := writeMeta(id, map[string]string{"source_session": "s", "root_dir": "/r", "model_hint": ""}); err != nil {
		t.Fatal(err)
	}
	w = callLifecycle(t, mux, "GET", base+"/status", "")
	if w.Code != 200 {
		t.Fatalf("GET status: code %d", w.Code)
	}
	json.Unmarshal(w.Body.Bytes(), &full)
	if full.State != "progress" || full.Drafts["neon"] != 2 || full.Meta["source_session"] != "s" || len(full.Events) != 4 {
		t.Errorf("full status = %+v", full)
	}

	// picked_up is allowed via POST (harness side)
	w = callLifecycle(t, mux, "POST", base+"/status", `{"state":"picked_up","who":"harness"}`)
	if w.Code != 200 {
		t.Fatalf("POST picked_up: code %d body %s", w.Code, w.Body)
	}
	json.Unmarshal(w.Body.Bytes(), &resp)
	if resp.State != "picked_up" {
		t.Errorf("POST picked_up resp = %+v", resp)
	}
}

func TestWaitTask(t *testing.T) {
	setTestDir(t)
	tok := strings.Repeat("cd", 16)
	mux := newLifecycleMux()
	id := "20060102-task-ab07"
	writeTaskJSON(t, id, tok)
	base := "/t/" + id + "/" + tok

	for _, target := range []string{
		base + "/wait?until=banana",
		base + "/wait?timeout=abc",
		base + "/wait?timeout=0",
		base + "/wait?timeout=-5",
	} {
		if w := callLifecycle(t, mux, "GET", target, ""); w.Code != 400 {
			t.Errorf("GET %s: code %d, want 400", target, w.Code)
		}
	}

	// already terminal → 200 immediately with the status JSON
	if err := appendEvent(id, event{State: "completed", Who: "neon", Pct: 100}); err != nil {
		t.Fatal(err)
	}
	start := time.Now()
	w := callLifecycle(t, mux, "GET", base+"/wait?timeout=60", "")
	if w.Code != 200 {
		t.Fatalf("wait on completed: code %d body %s", w.Code, w.Body)
	}
	if time.Since(start) > 2*time.Second {
		t.Error("wait on a terminal task did not return immediately")
	}
	var full statusFull
	if err := json.Unmarshal(w.Body.Bytes(), &full); err != nil {
		t.Fatal(err)
	}
	if full.State != "completed" || full.Pct != 100 {
		t.Errorf("wait body = %+v", full)
	}

	// non-terminal task → 408 with the same JSON once the timeout hits
	id2 := "20060102-task-ab08"
	writeTaskJSON(t, id2, tok)
	w = callLifecycle(t, mux, "GET", "/t/"+id2+"/"+tok+"/wait?timeout=1", "")
	if w.Code != 408 {
		t.Fatalf("wait timeout: code %d, want 408", w.Code)
	}
	json.Unmarshal(w.Body.Bytes(), &full)
	if full.State != "created" {
		t.Errorf("408 body state = %q, want created", full.State)
	}

	// until=picked_up: completed does not match, picked_up does
	id3 := "20060102-task-ab09"
	writeTaskJSON(t, id3, tok)
	appendEvent(id3, event{State: "completed", Who: "neon"})
	if w := callLifecycle(t, mux, "GET", "/t/"+id3+"/"+tok+"/wait?until=picked_up&timeout=1", ""); w.Code != 408 {
		t.Errorf("completed matched until=picked_up: code %d", w.Code)
	}
	appendEvent(id3, event{State: "picked_up", Who: "harness"})
	if w := callLifecycle(t, mux, "GET", "/t/"+id3+"/"+tok+"/wait?until=picked_up&timeout=60", ""); w.Code != 200 {
		t.Errorf("picked_up did not match until=picked_up: code %d", w.Code)
	}

	// a client that goes away stops the poll without writing anything
	id4 := "20060102-task-ab10"
	writeTaskJSON(t, id4, tok)
	ctx, cancel := context.WithCancel(context.Background())
	r := httptest.NewRequest("GET", "/t/"+id4+"/"+tok+"/wait?timeout=30", nil).WithContext(ctx)
	w = httptest.NewRecorder()
	cancel()
	mux.ServeHTTP(w, r)
	if w.Body.Len() != 0 {
		t.Errorf("cancelled wait wrote a body: %q", w.Body)
	}
}

func TestWaitTaskSemaphore(t *testing.T) {
	setTestDir(t)
	id, tok := "20060102-task-ab11", strings.Repeat("ef", 16)
	writeTaskJSON(t, id, tok)
	if err := appendEvent(id, event{State: "completed", Who: "neon"}); err != nil {
		t.Fatal(err)
	}
	mux := newLifecycleMux()
	target := "/t/" + id + "/" + tok + "/wait?timeout=60"

	for i := 0; i < cap(waitSem); i++ { // fill every long-poll slot
		waitSem <- struct{}{}
	}
	w := callLifecycle(t, mux, "GET", target, "")
	if w.Code != 503 || !strings.Contains(w.Body.String(), "too many waiters") {
		t.Errorf("full semaphore: code %d body %q, want 503 too many waiters", w.Code, w.Body)
	}
	for i := 0; i < cap(waitSem); i++ {
		<-waitSem
	}
	if w := callLifecycle(t, mux, "GET", target, ""); w.Code != 200 {
		t.Errorf("drained semaphore: code %d, want 200", w.Code)
	}
}

func TestSyncArgs(t *testing.T) {
	cases := []struct {
		name     string
		src, dst string
		isFile   bool
		want     []string
	}{
		{
			"file goes copyto (exact remote path, no nesting)",
			"/data/tasks/x/events.jsonl", "hostbrr:botlink/tasks/x/events.jsonl", true,
			[]string{"copyto", "/data/tasks/x/events.jsonl", "hostbrr:botlink/tasks/x/events.jsonl"},
		},
		{
			"dir goes copy (dst is the copy's parent)",
			"/data/tasks/x", "hostbrr:botlink/tasks/x", false,
			[]string{"copy", "/data/tasks/x", "hostbrr:botlink/tasks/x"},
		},
		{
			"missing src falls back to copy",
			"/data/tasks/x/nope", "hostbrr:botlink/tasks/x/nope", false,
			[]string{"copy", "/data/tasks/x/nope", "hostbrr:botlink/tasks/x/nope"},
		},
	}
	for _, c := range cases {
		if got := syncArgs(c.src, c.dst, c.isFile); !reflect.DeepEqual(got, c.want) {
			t.Errorf("%s: syncArgs(%q, %q, %v) = %v, want %v", c.name, c.src, c.dst, c.isFile, got, c.want)
		}
	}
}
