package main

// Tests for the parcel P4 panel helpers: admin auth, key-login handler flow,
// draft counting, event ordering, badge mapping, and the task listing that
// feeds both the list page and /panel/api/tasks.

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestAdminOK(t *testing.T) {
	oldTk := adminTk
	defer func() { adminTk = oldTk }()
	adminTk = "panel-test-token"
	adminAuth = true
	defer func() { adminAuth = false }()
	cases := []struct {
		name   string
		header string
		cookie string
		want   bool
	}{
		{"bearer ok", "Bearer panel-test-token", "", true},
		{"cookie ok", "", "panel-test-token", true},
		{"bearer wrong", "Bearer nope", "", false},
		{"cookie wrong", "", "nope", false},
		{"none", "", "", false},
		{"non-bearer header", "Basic cGFuZWw=", "", false},
		{"bearer prefix only", "Bearer ", "", false},
	}
	for _, c := range cases {
		r := httptest.NewRequest("GET", "/panel", nil)
		if c.header != "" {
			r.Header.Set("Authorization", c.header)
		}
		if c.cookie != "" {
			r.AddCookie(&http.Cookie{Name: "botlink_admin", Value: c.cookie})
		}
		if got := adminOK(r); got != c.want {
			t.Errorf("%s: adminOK = %v, want %v", c.name, got, c.want)
		}
	}
	adminTk = ""
	adminAuth = true
	defer func() { adminAuth = false }()
	r := httptest.NewRequest("GET", "/panel", nil)
	r.Header.Set("Authorization", "Bearer panel-test-token")
	if adminOK(r) {
		t.Error("adminOK must be false when no admin token is configured")
	}
}

func TestPanelKeyLogin(t *testing.T) {
	oldTk, oldDir := adminTk, dir
	defer func() { adminTk, dir = oldTk, oldDir }()
	adminTk, dir = "panel-key-token", t.TempDir()
	adminAuth = true
	defer func() { adminAuth = false }()

	// right key: 303 + contract cookie, back to /panel
	w := httptest.NewRecorder()
	panelHome(w, httptest.NewRequest("GET", "/panel?key=panel-key-token", nil))
	if w.Code != http.StatusSeeOther {
		t.Errorf("key login: code = %d, want 303", w.Code)
	}
	if loc := w.Header().Get("Location"); loc != "/panel" {
		t.Errorf("key login: Location = %q, want /panel", loc)
	}
	ck := w.Header().Get("Set-Cookie")
	for _, want := range []string{
		"botlink_admin=panel-key-token", "HttpOnly", "Secure", "SameSite=Strict", "Path=/panel",
	} {
		if !strings.Contains(ck, want) {
			t.Errorf("key login cookie %q missing %q", ck, want)
		}
	}
	// wrong key and no auth get the login form (401), never the list
	for _, tc := range []struct{ url string }{{"/panel?key=wrong"}, {"/panel"}} {
		w := httptest.NewRecorder()
		panelHome(w, httptest.NewRequest("GET", tc.url, nil))
		if w.Code != http.StatusUnauthorized || !strings.Contains(w.Body.String(), `name="key"`) {
			t.Errorf("%s: code = %d, want 401 login form", tc.url, w.Code)
		}
	}
	// form POST: wrong key → form again; right key → 303 + cookie
	post := func(key string) *httptest.ResponseRecorder {
		r := httptest.NewRequest("POST", "/panel", strings.NewReader("key="+key))
		r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
		w := httptest.NewRecorder()
		panelLoginPost(w, r)
		return w
	}
	if w := post("wrong"); w.Code != http.StatusUnauthorized || strings.Contains(w.Header().Get("Set-Cookie"), "botlink_admin") {
		t.Errorf("wrong POST key: code = %d, cookie %q", w.Code, w.Header().Get("Set-Cookie"))
	}
	if w := post("panel-key-token"); w.Code != http.StatusSeeOther || !strings.Contains(w.Header().Get("Set-Cookie"), "botlink_admin=panel-key-token") {
		t.Errorf("right POST key: code = %d", w.Code)
	}
	// the cookie then authenticates the list page
	r := httptest.NewRequest("GET", "/panel", nil)
	r.AddCookie(&http.Cookie{Name: "botlink_admin", Value: "panel-key-token"})
	w = httptest.NewRecorder()
	panelHome(w, r)
	if w.Code != 200 {
		t.Errorf("cookie list: code = %d, want 200", w.Code)
	}
}

func TestPanelDraftCount(t *testing.T) {
	oldDir := dir
	defer func() { dir = oldDir }()
	dir = t.TempDir()
	tdir := filepath.Join(dir, "tasks", "t1")
	mk := func(rel, body string) {
		p := filepath.Join(tdir, rel)
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	mk("drafts/alice/files/main.go", "x")
	mk("drafts/alice/files/sub/dir/deep.txt", "x")
	mk("drafts/alice/deleted.txt", "old/a.txt\nold/b.txt\n")
	mk("drafts/bob/files/only.txt", "x")
	mk("drafts/bob/deleted.txt", "\n") // blank line only: counts 0
	cases := []struct {
		who  string
		want int
	}{
		{"alice", 4}, // 2 files under files/ + 2 deleted
		{"bob", 1},   // 1 file, deleted.txt counts 0
		{"carol", 0}, // no draft dir at all
	}
	for _, c := range cases {
		if got := panelDraftCount("t1", c.who); got != c.want {
			t.Errorf("panelDraftCount(%q) = %d, want %d", c.who, got, c.want)
		}
	}
}

func TestPanelNewestFirst(t *testing.T) {
	evs := []event{
		{TS: "2026-01-01T00:00:00Z", State: "created"},
		{TS: "2026-01-03T00:00:00Z", State: "progress", Pct: 40},
		{TS: "2026-01-02T00:00:00Z", State: "started", Pct: 10},
	}
	got := panelNewestFirst(evs)
	want := []string{"2026-01-03T00:00:00Z", "2026-01-02T00:00:00Z", "2026-01-01T00:00:00Z"}
	for i, w := range want {
		if got[i].TS != w {
			t.Fatalf("position %d: got %s, want %s", i, got[i].TS, w)
		}
	}
	if evs[0].TS != "2026-01-01T00:00:00Z" {
		t.Error("panelNewestFirst mutated its input")
	}
}

// TestDeriveStatePanelView keeps the deriveState cases the panel code was
// written against (P4 authored them against its build stub). events_test.go
// has the full table for P1's real implementation.
func TestDeriveStatePanelView(t *testing.T) {
	cases := []struct {
		name      string
		evs       []event
		wantState string
		wantPct   int
	}{
		{"completed last", []event{{State: "completed", Pct: 80}}, "completed", 80},
		{"progress after started", []event{{State: "started", Pct: 10}, {State: "progress", Pct: 50}}, "progress", 50},
		{"completed after progress", []event{{State: "progress", Pct: 50}, {State: "completed", Pct: 100}}, "completed", 100},
		{"progress without pct", []event{{State: "completed", Pct: 100}, {State: "progress", Pct: -1}}, "progress", 100},
		{"no pct ever", []event{{State: "delivered", Pct: -1}}, "delivered", -1},
	}
	for _, c := range cases {
		state, pct := deriveState(c.evs)
		if state != c.wantState || pct != c.wantPct {
			t.Errorf("%s: deriveState = (%q,%d), want (%q,%d)", c.name, state, pct, c.wantState, c.wantPct)
		}
	}
}

func TestPanelStateClass(t *testing.T) {
	cases := map[string]string{
		"completed": "b-ok", "picked_up": "b-ok",
		"failed":  "b-bad",
		"started": "b-run", "progress": "b-run",
		"created": "b-dim", "delivered": "b-dim",
	}
	for state, want := range cases {
		if got := panelStateClass(state); got != want {
			t.Errorf("panelStateClass(%q) = %q, want %q", state, got, want)
		}
	}
}

func TestPanelTasks(t *testing.T) {
	oldDir := dir
	defer func() { dir = oldDir }()
	dir = t.TempDir()
	// mkTask writes a task whose created event has ts createdTS and whose newest
	// event has ts startedTS; taskCreated is the task.json Created display string.
	mkTask := func(id, createdTS, startedTS, taskCreated string) {
		tdir := filepath.Join(dir, "tasks", id)
		if err := os.MkdirAll(tdir, 0o755); err != nil {
			t.Fatal(err)
		}
		raw, _ := json.Marshal(task{ID: id, Title: "T " + id, Created: taskCreated})
		os.WriteFile(filepath.Join(tdir, "task.json"), raw, 0o644)
		os.WriteFile(filepath.Join(tdir, "events.jsonl"),
			[]byte("{\"ts\":\""+createdTS+"\",\"state\":\"created\",\"who\":\"harness\",\"note\":\"\",\"pct\":-1}\n"+
				"{\"ts\":\""+startedTS+"\",\"state\":\"started\",\"who\":\"neon\",\"note\":\"go\",\"pct\":10}\n"), 0o644)
		os.WriteFile(filepath.Join(tdir, "meta.json"),
			[]byte("{\"source_session\":\"s1\",\"root_dir\":\"/r\",\"model_hint\":\"gemini\"}\n"), 0o644)
	}
	mkTask("20260103-new", "2026-01-03T08:00:00Z", "2026-01-04T09:00:00Z", "2026-01-03 08:00 UTC")
	mkTask("20260102-old", "2026-01-02T08:00:00Z", "2026-01-03T09:00:00Z", "2026-01-02 08:00 UTC")
	// a pre-lifecycle task with no events: ordered by its task.json Created
	os.MkdirAll(filepath.Join(dir, "tasks", "20260101-noev"), 0o755)
	raw, _ := json.Marshal(task{ID: "20260101-noev", Title: "T old", Created: "2026-01-01 09:00 UTC"})
	os.WriteFile(filepath.Join(dir, "tasks", "20260101-noev", "task.json"), raw, 0o644)
	// unparsable task.json must be skipped, same as index() does
	os.MkdirAll(filepath.Join(dir, "tasks", "broken"), 0o755)
	os.WriteFile(filepath.Join(dir, "tasks", "broken", "task.json"), []byte("{"), 0o644)

	rows := panelTasks()
	if len(rows) != 3 {
		t.Fatalf("panelTasks: %d rows, want 3", len(rows))
	}
	want := []string{"20260103-new", "20260102-old", "20260101-noev"}
	for i, id := range want {
		if rows[i].ID != id {
			t.Errorf("position %d: got %s, want %s (newest created first)", i, rows[i].ID, id)
		}
	}
	r := rows[0]
	if r.State != "started" || r.Pct != 10 || r.LastEvent != "2026-01-04T09:00:00Z" {
		t.Errorf("row state/pct/last = %q,%d,%q", r.State, r.Pct, r.LastEvent)
	}
	if r.SourceSession != "s1" || r.RootDir != "/r" || r.ModelHint != "gemini" {
		t.Errorf("row meta = %q,%q,%q", r.SourceSession, r.RootDir, r.ModelHint)
	}
	rawJSON, _ := json.Marshal(rows)
	if !strings.Contains(string(rawJSON), `"source_session":"s1"`) || strings.Contains(string(rawJSON), "token") {
		t.Errorf("api json wrong: %s", rawJSON)
	}
}

func TestAdminAuthOffByDefault(t *testing.T) {
	oldDir := dir
	defer func() { dir = oldDir }()
	dir = t.TempDir()
	if adminAuth {
		t.Fatal("admin auth must be off unless BOTLINK_ADMIN_AUTH=on")
	}
	w := httptest.NewRecorder()
	panelHome(w, httptest.NewRequest("GET", "/panel", nil))
	if w.Code != 200 {
		t.Errorf("open panel: code = %d, want 200", w.Code)
	}
	if got := panelRowFor(&task{ID: "x", Token: "abc"}).Link; got != publicURL+"/t/x/abc/" {
		t.Errorf("link = %q", got)
	}
}
