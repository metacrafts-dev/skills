package main

// Tests for the panel: admin auth, key-login handler flow, draft counting,
// event ordering, badge mapping, task listing, sorting, content negotiation
// (HTML vs bot-mode markdown), CSP headers, markdown escaping, and bulk delete.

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
	// HTML mode: wrong key and no auth get the login form (401) with viewport, never the list
	for _, tc := range []struct{ url string }{{"/panel?key=wrong"}, {"/panel"}} {
		req := httptest.NewRequest("GET", tc.url, nil)
		req.Header.Set("Accept", "text/html")
		w := httptest.NewRecorder()
		panelHome(w, req)
		body := w.Body.String()
		if w.Code != http.StatusUnauthorized || !strings.Contains(body, `name="key"`) || !strings.Contains(body, `name="viewport"`) {
			t.Errorf("%s (html): code = %d, want 401 login form with viewport", tc.url, w.Code)
		}
	}
	// Markdown/bot mode: no auth gets 401 plain-text Bearer hint
	wMD := httptest.NewRecorder()
	panelHome(wMD, httptest.NewRequest("GET", "/panel", nil))
	if wMD.Code != http.StatusUnauthorized || !strings.Contains(wMD.Body.String(), "Authorization: Bearer") {
		t.Errorf("md unauth: code=%d body=%q", wMD.Code, wMD.Body.String())
	}
	if !strings.Contains(wMD.Header().Get("Vary"), "Accept") {
		t.Errorf("md unauth missing Vary: Accept: %q", wMD.Header().Get("Vary"))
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
	r.Header.Set("Accept", "text/html")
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
		{"completed last", []event{{State: "completed", Pct: 80}}, "completed", 100}, // completion overrides a contradictory pct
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

func TestPanelStateIcon(t *testing.T) {
	seen := map[string]string{}
	for _, st := range panelStatesOrder {
		got := panelStateIcon(st)
		want := "i-state-" + st
		if got != want {
			t.Errorf("panelStateIcon(%q) = %q, want %q", st, got, want)
		}
		if prev, dup := seen[got]; dup {
			t.Errorf("duplicate state icon %q for %q and %q", got, prev, st)
		}
		seen[got] = st
	}
	if got := panelStateIcon("bogus"); got != "i-state-unknown" {
		t.Errorf("panelStateIcon(bogus) = %q, want i-state-unknown", got)
	}
}

func writeTestTask(t *testing.T, id, title, desc, ghRepo, createdTS string, evs []event, prompt string) {
	t.Helper()
	tdir := filepath.Join(dir, "tasks", id)
	if err := os.MkdirAll(tdir, 0o755); err != nil {
		t.Fatal(err)
	}
	raw, _ := json.Marshal(task{
		ID: id, Title: title, Description: desc, Token: "tok-" + id,
		Created: createdTS, GithubRepo: ghRepo,
	})
	if err := os.WriteFile(filepath.Join(tdir, "task.json"), raw, 0o644); err != nil {
		t.Fatal(err)
	}
	if len(evs) > 0 {
		var sb strings.Builder
		for _, ev := range evs {
			b, _ := json.Marshal(ev)
			sb.Write(b)
			sb.WriteByte('\n')
		}
		if err := os.WriteFile(filepath.Join(tdir, "events.jsonl"), []byte(sb.String()), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	if prompt != "" {
		if err := os.WriteFile(filepath.Join(tdir, "prompt.md"), []byte(prompt), 0o644); err != nil {
			t.Fatal(err)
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

func TestPanelSorting(t *testing.T) {
	oldDir := dir
	defer func() { dir = oldDir }()
	dir = t.TempDir()

	writeTestTask(t, "20260101-picked", "Picked", "", "", "2026-01-01 00:00 UTC", []event{
		{TS: "2026-01-01T00:00:00Z", State: "picked_up", Pct: 100},
	}, "")
	writeTestTask(t, "20260102-prog-old", "Prog Old", "", "", "2026-01-02 00:00 UTC", []event{
		{TS: "2026-01-02T00:00:00Z", State: "progress", Pct: 20},
	}, "")
	writeTestTask(t, "20260105-prog-new", "Prog New", "", "", "2026-01-05 00:00 UTC", []event{
		{TS: "2026-01-05T00:00:00Z", State: "progress", Pct: 50},
	}, "")
	writeTestTask(t, "20260103-failed", "Failed", "", "", "2026-01-03 00:00 UTC", []event{
		{TS: "2026-01-03T00:00:00Z", State: "failed", Pct: -1},
	}, "")
	writeTestTask(t, "20260104-started", "Started", "", "", "2026-01-04 00:00 UTC", []event{
		{TS: "2026-01-04T00:00:00Z", State: "started", Pct: 10},
	}, "")
	writeTestTask(t, "20260106-completed", "Completed", "", "", "2026-01-06 00:00 UTC", []event{
		{TS: "2026-01-06T00:00:00Z", State: "completed", Pct: 100},
	}, "")

	ids := func(rows []panelRow) []string {
		out := make([]string, len(rows))
		for i, r := range rows {
			out[i] = r.ID
		}
		return out
	}

	gotStatusDesc := strings.Join(ids(panelTasksSorted("status", "desc")), ",")
	wantStatusDesc := "20260105-prog-new,20260102-prog-old,20260104-started,20260106-completed,20260103-failed,20260101-picked"
	if gotStatusDesc != wantStatusDesc {
		t.Errorf("status desc = %s, want %s", gotStatusDesc, wantStatusDesc)
	}

	gotStatusAsc := strings.Join(ids(panelTasksSorted("status", "asc")), ",")
	wantStatusAsc := "20260101-picked,20260103-failed,20260106-completed,20260104-started,20260105-prog-new,20260102-prog-old"
	if gotStatusAsc != wantStatusAsc {
		t.Errorf("status asc = %s, want %s", gotStatusAsc, wantStatusAsc)
	}

	gotCreatedAsc := strings.Join(ids(panelTasksSorted("created", "asc")), ",")
	wantCreatedAsc := "20260101-picked,20260102-prog-old,20260103-failed,20260104-started,20260105-prog-new,20260106-completed"
	if gotCreatedAsc != wantCreatedAsc {
		t.Errorf("created asc = %s, want %s", gotCreatedAsc, wantCreatedAsc)
	}

	// Unknown sort/order values fall back to created desc.
	gotFallback := strings.Join(ids(panelTasksSorted("bogus", "sideways")), ",")
	wantFallback := "20260106-completed,20260105-prog-new,20260104-started,20260103-failed,20260102-prog-old,20260101-picked"
	if gotFallback != wantFallback {
		t.Errorf("fallback sort = %s, want %s", gotFallback, wantFallback)
	}

	// /panel/api/tasks honours sort/order.
	w := httptest.NewRecorder()
	panelAPITasks(w, httptest.NewRequest("GET", "/panel/api/tasks?sort=status&order=desc", nil))
	if w.Code != 200 {
		t.Fatalf("api tasks status = %d", w.Code)
	}
	var apiRows []panelRow
	if err := json.Unmarshal(w.Body.Bytes(), &apiRows); err != nil {
		t.Fatal(err)
	}
	if strings.Join(ids(apiRows), ",") != wantStatusDesc {
		t.Errorf("api tasks sort = %s, want %s", strings.Join(ids(apiRows), ","), wantStatusDesc)
	}
}

func TestPanelContentNegotiationAndCSP(t *testing.T) {
	oldDir := dir
	defer func() { dir = oldDir }()
	dir = t.TempDir()
	writeTestTask(t, "20260101-demo-1234", "Demo Task", "desc", "owner/repo", "2026-01-01 00:00 UTC", []event{
		{TS: "2026-01-01T00:00:00Z", State: "created", Who: "harness", Note: "init", Pct: -1},
	}, "hello prompt")

	// HTML via Accept: text/html
	reqHTML := httptest.NewRequest("GET", "/panel", nil)
	reqHTML.Header.Set("Accept", "text/html,application/xhtml+xml")
	wHTML := httptest.NewRecorder()
	panelHome(wHTML, reqHTML)
	if wHTML.Code != 200 {
		t.Fatalf("list html code = %d", wHTML.Code)
	}
	if ct := wHTML.Header().Get("Content-Type"); !strings.HasPrefix(ct, "text/html") {
		t.Errorf("list html Content-Type = %q", ct)
	}
	if vary := wHTML.Header().Get("Vary"); vary != "Accept" {
		t.Errorf("list html Vary = %q", vary)
	}
	csp := wHTML.Header().Get("Content-Security-Policy")
	if !strings.Contains(csp, "script-src 'nonce-") || strings.Contains(csp, "script-src 'unsafe-inline'") || !strings.Contains(csp, "connect-src 'self'") {
		t.Errorf("panel CSP unexpected: %q", csp)
	}
	bodyHTML := wHTML.Body.String()
	if strings.Contains(bodyHTML, `http-equiv="refresh"`) || !strings.Contains(bodyHTML, `name="viewport"`) {
		t.Errorf("list html viewport/refresh wrong")
	}

	// Non-panel CSP must stay untouched.
	wHelp := httptest.NewRecorder()
	helpPage(wHelp, httptest.NewRequest("GET", "/help", nil))
	if got := wHelp.Header().Get("Content-Security-Policy"); got != "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'" {
		t.Errorf("non-panel CSP changed: %q", got)
	}

	// Markdown via curl-like Accept: */*
	reqMD := httptest.NewRequest("GET", "/panel", nil)
	reqMD.Header.Set("Accept", "*/*")
	wMD := httptest.NewRecorder()
	panelHome(wMD, reqMD)
	if ct := wMD.Header().Get("Content-Type"); !strings.HasPrefix(ct, "text/markdown") {
		t.Errorf("list md Content-Type = %q", ct)
	}
	if wMD.Header().Get("Vary") != "Accept" {
		t.Errorf("list md Vary = %q", wMD.Header().Get("Vary"))
	}
	if !strings.Contains(wMD.Body.String(), "# botlink tasks") || !strings.Contains(wMD.Body.String(), "20260101-demo-1234") {
		t.Errorf("list md body unexpected: %s", wMD.Body.String())
	}

	// ?format=md overrides Accept: text/html; ?format=html overrides Accept: */*
	reqOvMD := httptest.NewRequest("GET", "/panel?format=md", nil)
	reqOvMD.Header.Set("Accept", "text/html")
	wOvMD := httptest.NewRecorder()
	panelHome(wOvMD, reqOvMD)
	if !strings.HasPrefix(wOvMD.Header().Get("Content-Type"), "text/markdown") {
		t.Errorf("?format=md override failed: %q", wOvMD.Header().Get("Content-Type"))
	}

	reqOvHTML := httptest.NewRequest("GET", "/panel?format=html", nil)
	reqOvHTML.Header.Set("Accept", "*/*")
	wOvHTML := httptest.NewRecorder()
	panelHome(wOvHTML, reqOvHTML)
	if !strings.HasPrefix(wOvHTML.Header().Get("Content-Type"), "text/html") {
		t.Errorf("?format=html override failed: %q", wOvHTML.Header().Get("Content-Type"))
	}

	// Detail page negotiation: HTML vs markdown
	reqDetHTML := httptest.NewRequest("GET", "/panel/t/20260101-demo-1234", nil)
	reqDetHTML.SetPathValue("id", "20260101-demo-1234")
	reqDetHTML.Header.Set("Accept", "text/html")
	wDetHTML := httptest.NewRecorder()
	panelTask(wDetHTML, reqDetHTML)
	if wDetHTML.Code != 200 || !strings.HasPrefix(wDetHTML.Header().Get("Content-Type"), "text/html") {
		t.Errorf("detail html failed: code=%d ct=%q", wDetHTML.Code, wDetHTML.Header().Get("Content-Type"))
	}
	if !strings.Contains(wDetHTML.Header().Get("Content-Security-Policy"), "script-src 'nonce-") {
		t.Errorf("detail CSP missing nonce: %q", wDetHTML.Header().Get("Content-Security-Policy"))
	}

	reqDetMD := httptest.NewRequest("GET", "/panel/t/20260101-demo-1234", nil)
	reqDetMD.SetPathValue("id", "20260101-demo-1234")
	wDetMD := httptest.NewRecorder()
	panelTask(wDetMD, reqDetMD)
	if wDetMD.Code != 200 || !strings.HasPrefix(wDetMD.Header().Get("Content-Type"), "text/markdown") {
		t.Errorf("detail md failed: code=%d ct=%q", wDetMD.Code, wDetMD.Header().Get("Content-Type"))
	}
	if !strings.Contains(wDetMD.Body.String(), "## Prompt") || !strings.Contains(wDetMD.Body.String(), "hello prompt") {
		t.Errorf("detail md missing prompt: %s", wDetMD.Body.String())
	}
}

func TestPanelMarkdownEscaping(t *testing.T) {
	oldDir := dir
	defer func() { dir = oldDir }()
	dir = t.TempDir()

	evilTitle := "Fix | pipe\n# Heading [link](http://evil) `tick` <tag>"
	evilDesc := "Line1\r\nLine2 | [bad]"
	evilNote := "Note with | pipe\nand `ticks` and [brackets]"
	evilPrompt := "Here is code:\n````go\nfmt.Println(\"`````\")\n````\n"
	writeTestTask(t, "20260101-escape-test", evilTitle, evilDesc, "", "2026-01-01 00:00 UTC", []event{
		{TS: "2026-01-01T00:00:00Z", State: "started", Who: "bot", Note: evilNote, Pct: 10},
	}, evilPrompt)
	os.WriteFile(filepath.Join(dir, "tasks", "20260101-escape-test", "meta.json"),
		[]byte(`{"source_session":"sess|1\nline","model_hint":"m`+"`"+`1"}`), 0o644)

	// List markdown: each task must stay on a single table row with escaped specials.
	wList := httptest.NewRecorder()
	panelHome(wList, httptest.NewRequest("GET", "/panel?format=md", nil))
	mdList := wList.Body.String()
	if strings.Contains(mdList, "\n# Heading") {
		t.Errorf("newline in title broke markdown heading: %s", mdList)
	}
	for _, want := range []string{`Fix \| pipe`, `\[link\]`, `\` + "`tick\\`", `Note with \| pipe`, `sess\|1 line`} {
		if !strings.Contains(mdList, want) {
			t.Errorf("list md missing escaped %q in:\n%s", want, mdList)
		}
	}

	// Detail markdown: prompt fence must be longer than the 5-backtick run inside evilPrompt.
	reqDet := httptest.NewRequest("GET", "/panel/t/20260101-escape-test?format=md", nil)
	reqDet.SetPathValue("id", "20260101-escape-test")
	wDet := httptest.NewRecorder()
	panelTask(wDet, reqDet)
	mdDet := wDet.Body.String()
	if !strings.Contains(mdDet, "``````\n"+evilPrompt+"``````\n") {
		t.Errorf("detail md did not use 6-backtick fence around 5-backtick prompt:\n%s", mdDet)
	}
	if strings.Contains(mdDet, "Line1\nLine2") {
		t.Errorf("description newline not stripped in detail md:\n%s", mdDet)
	}
}

func TestPanelAPIDelete(t *testing.T) {
	oldDir, oldTk := dir, adminTk
	defer func() { dir, adminTk = oldDir, oldTk }()
	dir = t.TempDir()

	// Stub gh via PATH so real gh is never invoked.
	binDir := t.TempDir()
	ghFlag := filepath.Join(t.TempDir(), "gh_mode")
	ghScript := "#!/bin/sh\nmode=$(cat " + ghFlag + " 2>/dev/null || echo ok)\nif [ \"$mode\" = \"fail\" ]; then\n  echo \"HTTP 401: Bad credentials\" >&2\n  echo \"more detail\" >&2\n  exit 1\nfi\nexit 0\n"
	if err := os.WriteFile(filepath.Join(binDir, "gh"), []byte(ghScript), 0o755); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", binDir+":"+os.Getenv("PATH"))

	doDelete := func(body string, headers map[string]string) *httptest.ResponseRecorder {
		r := httptest.NewRequest("POST", "/panel/api/delete", strings.NewReader(body))
		for k, v := range headers {
			r.Header.Set(k, v)
		}
		w := httptest.NewRecorder()
		panelAPIDelete(w, r)
		return w
	}

	// Admin auth gate: 404 without credentials when enabled.
	adminTk = "secret-admin"
	adminAuth = true
	wUnauth := doDelete(`{"ids":["x"]}`, map[string]string{
		"X-Botlink-Panel": "1",
		"Content-Type":    "application/json",
	})
	if wUnauth.Code != http.StatusNotFound {
		t.Errorf("unauth delete code = %d, want 404", wUnauth.Code)
	}
	adminAuth = false

	// Header guards: missing X-Botlink-Panel or wrong Content-Type -> 403, no CORS.
	wNoHdr := doDelete(`{"ids":["x"]}`, map[string]string{"Content-Type": "application/json"})
	if wNoHdr.Code != http.StatusForbidden {
		t.Errorf("missing X-Botlink-Panel code = %d, want 403", wNoHdr.Code)
	}
	if wNoHdr.Header().Get("Access-Control-Allow-Origin") != "" {
		t.Errorf("unexpected CORS header: %q", wNoHdr.Header().Get("Access-Control-Allow-Origin"))
	}
	wBadCT := doDelete(`{"ids":["x"]}`, map[string]string{
		"X-Botlink-Panel": "1",
		"Content-Type":    "application/x-www-form-urlencoded",
	})
	if wBadCT.Code != http.StatusForbidden {
		t.Errorf("bad Content-Type code = %d, want 403", wBadCT.Code)
	}

	// >200 ids rejected with 400.
	many := make([]string, 201)
	for i := range many {
		many[i] = "t"
	}
	manyJSON, _ := json.Marshal(map[string][]string{"ids": many})
	wTooMany := doDelete(string(manyJSON), map[string]string{
		"X-Botlink-Panel": "1",
		"Content-Type":    "application/json",
	})
	if wTooMany.Code != http.StatusBadRequest {
		t.Errorf("201 ids code = %d, want 400", wTooMany.Code)
	}

	// Setup tasks: local-only, gh-fail, gh-ok.
	writeTestTask(t, "20260101-local", "Local", "", "", "2026-01-01 00:00 UTC", nil, "")
	writeTestTask(t, "20260102-ghfail", "GH Fail", "", "owner/repo-fail", "2026-01-02 00:00 UTC", nil, "")
	writeTestTask(t, "20260103-ghok", "GH OK", "", "owner/repo-ok", "2026-01-03 00:00 UTC", nil, "")

	// 1) Cleanup failure keeps task on disk and reports short first-line reason.
	os.WriteFile(ghFlag, []byte("fail"), 0o644)
	wMix := doDelete(`{"ids":["20260101-local","20260102-ghfail","../evil","missing-id"]}`, map[string]string{
		"X-Botlink-Panel": "1",
		"Content-Type":    "application/json",
	})
	if wMix.Code != http.StatusOK {
		t.Fatalf("mix delete code = %d, body=%s", wMix.Code, wMix.Body.String())
	}
	var resp struct {
		Deleted []string             `json:"deleted"`
		Failed  []panelDeleteFailure `json:"failed"`
	}
	if err := json.Unmarshal(wMix.Body.Bytes(), &resp); err != nil {
		t.Fatal(err)
	}
	if len(resp.Deleted) != 1 || resp.Deleted[0] != "20260101-local" {
		t.Errorf("deleted = %+v, want [20260101-local]", resp.Deleted)
	}
	if _, err := os.Stat(filepath.Join(dir, "tasks", "20260101-local")); !os.IsNotExist(err) {
		t.Errorf("local task should be deleted")
	}
	if _, err := os.Stat(filepath.Join(dir, "tasks", "20260102-ghfail", "task.json")); err != nil {
		t.Errorf("gh-fail task MUST NOT be deleted when cleanup fails: %v", err)
	}
	failMap := map[string]string{}
	for _, f := range resp.Failed {
		failMap[f.ID] = f.Error
	}
	if !strings.Contains(failMap["20260102-ghfail"], "GitHub repo cleanup failed: HTTP 401: Bad credentials") {
		t.Errorf("unexpected ghfail error: %q", failMap["20260102-ghfail"])
	}
	if failMap["../evil"] == "" || failMap["missing-id"] == "" {
		t.Errorf("expected failures for ../evil and missing-id, got %+v", failMap)
	}

	// 2) Cleanup success deletes both GitHub repo and task.
	os.WriteFile(ghFlag, []byte("ok"), 0o644)
	wOK := doDelete(`{"ids":["20260103-ghok"]}`, map[string]string{
		"X-Botlink-Panel": "1",
		"Content-Type":    "application/json",
	})
	if wOK.Code != http.StatusOK {
		t.Fatalf("ghok delete code = %d", wOK.Code)
	}
	var respOK struct {
		Deleted []string             `json:"deleted"`
		Failed  []panelDeleteFailure `json:"failed"`
	}
	json.Unmarshal(wOK.Body.Bytes(), &respOK)
	if len(respOK.Deleted) != 1 || respOK.Deleted[0] != "20260103-ghok" || len(respOK.Failed) != 0 {
		t.Errorf("ghok delete resp = %+v", respOK)
	}
	if _, err := os.Stat(filepath.Join(dir, "tasks", "20260103-ghok")); !os.IsNotExist(err) {
		t.Errorf("ghok task should be removed")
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

func TestPanelAPIPullsRemoteTasks(t *testing.T) {
	oldDir, oldRemote := dir, remote
	defer func() { dir, remote = oldDir, oldRemote }()
	dir, remote = t.TempDir(), "box:botlink"
	os.MkdirAll(filepath.Join(dir, "tasks"), 0o755)
	bin := t.TempDir()
	stub := "#!/bin/sh\ncase \"$*\" in *--timeout*) ;; *) exit 9;; esac\nif [ \"$1\" = lsf ]; then echo remote-one/; else echo '{\"id\":\"remote-one\",\"token\":\"ab\"}' > \"$3/task.json\"; fi\n"
	os.WriteFile(filepath.Join(bin, "rclone"), []byte(stub), 0o755)
	t.Setenv("PATH", bin+":"+os.Getenv("PATH"))
	w := httptest.NewRecorder()
	panelAPITasks(w, httptest.NewRequest("GET", "/panel/api/tasks?pull=1", nil))
	if !strings.Contains(w.Body.String(), `"remote-one"`) {
		t.Errorf("pulled task missing: %s", w.Body.String())
	}
}

func TestSyncDownCleansTempOnFailure(t *testing.T) {
	oldDir, oldRemote := dir, remote
	defer func() { dir, remote = oldDir, oldRemote }()
	dir, remote = t.TempDir(), "box:botlink"
	os.MkdirAll(filepath.Join(dir, "tasks"), 0o755)
	bin := t.TempDir()
	os.WriteFile(filepath.Join(bin, "rclone"), []byte("#!/bin/sh\nexit 1\n"), 0o755)
	t.Setenv("PATH", bin+":"+os.Getenv("PATH"))
	syncDown("some-id")
	ents, _ := os.ReadDir(dir)
	for _, e := range ents {
		if strings.HasPrefix(e.Name(), "pull-") {
			t.Errorf("temp dir %s left behind after failed pull", e.Name())
		}
	}
}

func TestPanelIconsAndTemplates(t *testing.T) {
	oldDir := dir
	defer func() { dir = oldDir }()
	dir = t.TempDir()
	writeTestTask(t, "20260101-ui-check", "UI <Check>", "desc", "owner/repo", "2026-01-01 00:00 UTC", []event{
		{TS: "2026-01-01T00:00:00Z", State: "progress", Who: "neon", Note: "working", Pct: 42},
	}, "test prompt")

	reqList := httptest.NewRequest("GET", "/panel", nil)
	reqList.Header.Set("Accept", "text/html")
	wList := httptest.NewRecorder()
	panelHome(wList, reqList)
	listHTML := wList.Body.String()
	for _, want := range []string{
		`class="svg-sprite"`,
		`#i-state-progress`,
		`class="stat-tile"`,
		`<span class="btn-label">Copy</span>`,
		`btn.querySelector(".btn-label")`,
		`UI &lt;Check&gt;`,
	} {
		if !strings.Contains(listHTML, want) {
			t.Errorf("list HTML missing %q", want)
		}
	}

	reqDet := httptest.NewRequest("GET", "/panel/t/20260101-ui-check", nil)
	reqDet.SetPathValue("id", "20260101-ui-check")
	reqDet.Header.Set("Accept", "text/html")
	wDet := httptest.NewRecorder()
	panelTask(wDet, reqDet)
	detHTML := wDet.Body.String()
	for _, want := range []string{
		`class="svg-sprite"`,
		`#i-state-progress`,
		`<span class="btn-label">Copy model link</span>`,
		`btn.querySelector(".btn-label")`,
		`GitHub code`,
	} {
		if !strings.Contains(detHTML, want) {
			t.Errorf("detail HTML missing %q", want)
		}
	}

	wLogin := httptest.NewRecorder()
	panelLoginForm(wLogin, "Wrong <key>.")
	loginHTML := wLogin.Body.String()
	for _, want := range []string{`#i-lock`, `Wrong &lt;key&gt;.`, `name="viewport"`} {
		if !strings.Contains(loginHTML, want) {
			t.Errorf("login HTML missing %q", want)
		}
	}
	if strings.Contains(loginHTML, "<script") {
		t.Error("login HTML must not contain script tags")
	}

	// Task page and help page: viewport + SVG icons + no script + single-pass fill escaping.
	hexTok := "0123456789abcdef0123456789abcdef"
	rawTask, _ := json.Marshal(task{
		ID: "20260101-ui-check", Title: "UI <Check>", Description: "desc",
		Token: hexTok, Created: "2026-01-01 00:00 UTC", GithubRepo: "owner/repo",
	})
	if err := os.WriteFile(filepath.Join(dir, "tasks", "20260101-ui-check", "task.json"), rawTask, 0o644); err != nil {
		t.Fatal(err)
	}
	reqTask := httptest.NewRequest("GET", "/t/20260101-ui-check/"+hexTok+"/", nil)
	reqTask.SetPathValue("id", "20260101-ui-check")
	reqTask.SetPathValue("token", hexTok)
	wTask := httptest.NewRecorder()
	taskPage(wTask, reqTask)
	if wTask.Code != 200 {
		t.Fatalf("task page code = %d, want 200", wTask.Code)
	}
	taskHTML := wTask.Body.String()
	for _, want := range []string{`name="viewport"`, `class="svg-sprite"`, `Model view.`, `GitHub (optional)`, `UI &lt;Check&gt;`} {
		if !strings.Contains(taskHTML, want) {
			t.Errorf("task page missing %q", want)
		}
	}
	if strings.Contains(taskHTML, "<script") {
		t.Error("task page must not contain script tags")
	}

	wHelp := httptest.NewRecorder()
	helpPage(wHelp, httptest.NewRequest("GET", "/help", nil))
	helpHTML := wHelp.Body.String()
	for _, want := range []string{`name="viewport"`, `class="svg-sprite"`, `botlink — how it works`, `#i-lock`} {
		if !strings.Contains(helpHTML, want) {
			t.Errorf("help page missing %q", want)
		}
	}
	if strings.Contains(helpHTML, "<script") {
		t.Error("help page must not contain script tags")
	}
}
