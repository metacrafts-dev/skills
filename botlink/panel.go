package main

// Admin panel (parcel P4): admin-token-gated HTML pages and a JSON feed over
// the same task dir the token routes serve. Stdlib html/template only, no JS;
// the pages carry the harden() headers (which already send a CSP allowing
// inline styles) and auto-refresh every 15 s.

import (
	"crypto/subtle"
	"encoding/json"
	"html/template"
	"io/fs"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

// adminOK reports whether the request carries the admin token: either an
// Authorization: Bearer header (like the index route) or the botlink_admin
// cookie that GET /panel?key=<token> hands out. Constant-time compared
// against the same adminTk that index() uses.
func adminOK(r *http.Request) bool {
	if !adminAuth {
		return true
	}
	if adminTk == "" {
		return false
	}
	if subtle.ConstantTimeCompare([]byte(tokenHex(strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer "))),
		[]byte(tokenHex(adminTk))) == 1 {
		return true
	}
	c, err := r.Cookie("botlink_admin")
	if err != nil {
		return false
	}
	return subtle.ConstantTimeCompare([]byte(tokenHex(c.Value)), []byte(tokenHex(adminTk))) == 1
}

// panelKeyLogin answers GET /panel?key=<token>: constant-time check, then the
// 30-day botlink_admin cookie per the contract (HttpOnly, Secure, SameSite
// Strict, Path=/panel) and a 303 back to /panel. False = not a valid key.
func panelKeyLogin(w http.ResponseWriter, r *http.Request, key string) bool {
	if key == "" || adminTk == "" ||
		subtle.ConstantTimeCompare([]byte(tokenHex(key)), []byte(tokenHex(adminTk))) != 1 {
		return false
	}
	http.SetCookie(w, &http.Cookie{
		Name: "botlink_admin", Value: adminTk, Path: "/panel",
		MaxAge:   30 * 24 * 3600,
		HttpOnly: true, Secure: true, SameSite: http.SameSiteStrictMode,
	})
	harden(w)
	http.Redirect(w, r, "/panel", http.StatusSeeOther)
	return true
}

func panelHome(w http.ResponseWriter, r *http.Request) {
	if panelKeyLogin(w, r, r.URL.Query().Get("key")) {
		return
	}
	if !adminOK(r) {
		panelLoginForm(w, "")
		return
	}
	var b strings.Builder
	if err := panelListPage.Execute(&b, panelTasks()); err != nil {
		writeStr(w, 500, "text/plain; charset=utf-8", "panel render failed\n")
		return
	}
	writeStr(w, 200, "text/html; charset=utf-8", b.String())
}

// panelLoginForm is what an unauthenticated /panel shows: a key form that POSTs
// back to /panel (a POST keeps the key out of URLs and proxy logs). 401, not 404.
func panelLoginForm(w http.ResponseWriter, msg string) {
	harden(w)
	writeStr(w, http.StatusUnauthorized, "text/html; charset=utf-8", `<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>botlink panel</title>
<body style="font-family:system-ui;max-width:24rem;margin:4rem auto">
<h1>botlink panel</h1>`+template.HTMLEscapeString(msg)+`
<form method="post" action="/panel"><label>Admin key<br>
<input type="password" name="key" autocomplete="current-password" required autofocus style="width:100%"></label>
<p><button type="submit">Open panel</button></p></form></body>`)
}

// panelLoginPost answers the form: right key → cookie + 303 to /panel.
func panelLoginPost(w http.ResponseWriter, r *http.Request) {
	r.Body = http.MaxBytesReader(w, r.Body, 4096)
	if err := r.ParseForm(); err == nil && panelKeyLogin(w, r, r.PostFormValue("key")) {
		return
	}
	panelLoginForm(w, "<p style=\"color:#b00\">Wrong key.</p>")
}

// panelRow is one line of the list page and one object of /panel/api/tasks.
// Link carries the task token: with the admin key off, the panel is public.
type panelRow struct {
	ID            string `json:"id"`
	Title         string `json:"title"`
	Description   string `json:"description,omitempty"`
	Created       string `json:"created"`
	GithubRepo    string `json:"github_repo,omitempty"`
	State         string `json:"state"`
	Pct           int    `json:"pct"`
	SourceSession string `json:"source_session,omitempty"`
	RootDir       string `json:"root_dir,omitempty"`
	ModelHint     string `json:"model_hint,omitempty"`
	LastEvent     string `json:"last_event,omitempty"`

	Link string `json:"link"`

	createdTs string // list ordering key: created event ts, else task.json Created
}

// panelTasks lists every locally readable task the same way index() does
// (skip unreadable/unparsable task.json; no per-task remote pull), newest created first.
func panelTasks() []panelRow {
	entries, _ := os.ReadDir(filepath.Join(dir, "tasks"))
	rows := []panelRow{}
	for _, e := range entries {
		raw, err := os.ReadFile(filepath.Join(dir, "tasks", e.Name(), "task.json"))
		if err != nil {
			continue
		}
		var t task
		if json.Unmarshal(raw, &t) != nil {
			continue
		}
		rows = append(rows, panelRowFor(&t))
	}
	sort.Slice(rows, func(i, j int) bool { return rows[i].createdTs > rows[j].createdTs })
	return rows
}

func panelRowFor(t *task) panelRow {
	row := panelRow{
		ID: t.ID, Title: t.Title, Description: t.Description,
		Created: t.Created, GithubRepo: t.GithubRepo,
		State: "created", Pct: -1,
		Link: publicURL + "/t/" + t.ID + "/" + t.Token + "/",
	}
	if m, err := readMeta(t.ID); err == nil {
		row.SourceSession, row.RootDir, row.ModelHint = m["source_session"], m["root_dir"], m["model_hint"]
	}
	evs, _ := readEvents(t.ID)
	row.State, row.Pct = deriveState(evs)
	if len(evs) > 0 { // events are chronological: the last one is the newest
		row.LastEvent = evs[len(evs)-1].TS
		row.createdTs = evs[0].TS // the created event comes first
	}
	if row.createdTs == "" {
		row.createdTs = t.Created // pre-lifecycle task without events: fall back to task.json
	}
	return row
}

// panelNewestFirst returns a newest-first copy (the timeline renders top-down);
// RFC3339 UTC timestamps compare correctly as plain strings.
func panelNewestFirst(evs []event) []event {
	out := make([]event, len(evs))
	copy(out, evs)
	sort.Slice(out, func(i, j int) bool { return out[i].TS > out[j].TS })
	return out
}

// panelDraftWhos lists the draft overlay owners of a task, sorted.
func panelDraftWhos(id string) []string {
	entries, err := os.ReadDir(filepath.Join(dir, "tasks", id, "drafts"))
	if err != nil {
		return nil
	}
	var whos []string
	for _, e := range entries {
		if e.IsDir() {
			whos = append(whos, e.Name())
		}
	}
	sort.Strings(whos)
	return whos
}

// panelDraftCount counts a draft's changed files: every file under
// drafts/<who>/files plus the lines of drafts/<who>/deleted.txt (contract).
func panelDraftCount(id, who string) int {
	n := 0
	files := filepath.Join(dir, "tasks", id, "drafts", who, "files")
	filepath.WalkDir(files, func(_ string, d fs.DirEntry, err error) error {
		if err == nil && d.Type().IsRegular() {
			n++
		}
		return nil
	})
	if b, err := os.ReadFile(filepath.Join(dir, "tasks", id, "drafts", who, "deleted.txt")); err == nil {
		if s := strings.TrimRight(string(b), "\n"); s != "" {
			n += strings.Count(s, "\n") + 1
		}
	}
	return n
}

func panelAPITasks(w http.ResponseWriter, r *http.Request) {
	if !adminOK(r) {
		notFound(w)
		return
	}
	raw, _ := json.MarshalIndent(panelTasks(), "", " ")
	writeBytes(w, 200, "application/json", append(raw, '\n'))
}

// panelDraft is one draft overlay shown on the detail page.
type panelDraft struct {
	Who   string
	Count int
	URL   string
}

type panelDetailData struct {
	Row    panelRow
	Token  string
	Meta   map[string]string
	Prompt string
	Events []event
	Drafts []panelDraft
	Diffs  []string
}

func panelTask(w http.ResponseWriter, r *http.Request) {
	if !adminOK(r) {
		notFound(w)
		return
	}
	t, err := loadTaskByID(r.PathValue("id"))
	if err != nil {
		notFound(w)
		return
	}
	d := panelDetailData{Row: panelRowFor(t), Token: t.Token, Meta: map[string]string{}}
	if m, err := readMeta(t.ID); err == nil {
		d.Meta = m
	}
	if p, err := readTaskFile(t.ID, "prompt.md"); err == nil {
		d.Prompt = string(p)
	} else {
		d.Prompt = "(prompt.md missing)"
	}
	evs, _ := readEvents(t.ID)
	d.Events = panelNewestFirst(evs)
	for _, who := range panelDraftWhos(t.ID) {
		d.Drafts = append(d.Drafts, panelDraft{
			Who: who, Count: panelDraftCount(t.ID, who),
			URL: "/t/" + t.ID + "/" + t.Token + "/draft?name=" + url.QueryEscape(who),
		})
	}
	if entries, _ := os.ReadDir(filepath.Join(dir, "tasks", t.ID, "diffs")); entries != nil {
		for _, e := range entries {
			if strings.HasSuffix(e.Name(), ".patch") {
				d.Diffs = append(d.Diffs, e.Name())
			}
		}
	}
	var b strings.Builder
	if err := panelDetailPage.Execute(&b, d); err != nil {
		writeStr(w, 500, "text/plain; charset=utf-8", "panel render failed\n")
		return
	}
	writeStr(w, 200, "text/html; charset=utf-8", b.String())
}

// panelStateClass maps a lifecycle state to a badge color class.
func panelStateClass(state string) string {
	switch state {
	case "completed", "picked_up":
		return "b-ok"
	case "failed":
		return "b-bad"
	case "started", "progress":
		return "b-run"
	default: // created, delivered, anything unknown
		return "b-dim"
	}
}

// Minimal inline CSS matching the look of the pages in main.go; harden()
// already sends a CSP with style-src 'unsafe-inline' for it.
const panelCSS = `body{font-family:system-ui,sans-serif;max-width:60em;margin:2em auto;padding:0 1em}
pre{background:#f4f4f4;padding:.7em;overflow-x:auto;white-space:pre-wrap}
h1{font-size:1.4em}h2{font-size:1.15em}code{background:#f4f4f4;padding:.1em .3em}
table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:.3em .6em;text-align:left}
.badge{display:inline-block;padding:0 .5em;border-radius:.7em;font-size:.8em;color:#fff;white-space:nowrap}
.b-ok{background:#287d28}.b-bad{background:#b03030}.b-run{background:#b58900}.b-dim{background:#787878}`

const panelListTmpl = `<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="refresh" content="15">
<title>tasks — botlink panel</title>
<style>` + panelCSS + `</style></head><body>
<h1>botlink tasks</h1>
<p>{{len .}} tasks, newest first; auto-refreshes every 15 s.</p>
<table>
<tr><th>id</th><th>title</th><th>source</th><th>model</th><th>state</th><th>pct</th><th>last event</th><th>github</th><th>task link</th></tr>
{{range .}}<tr>
<td><a href="/panel/t/{{.ID}}">{{.ID}}</a></td>
<td>{{.Title}}</td>
<td><code>{{.SourceSession}}</code></td>
<td><code>{{.ModelHint}}</code></td>
<td><span class="badge {{stateClass .State}}">{{.State}}</span></td>
<td>{{if ge .Pct 0}}{{.Pct}}%{{else}}&mdash;{{end}}</td>
<td>{{.LastEvent}}</td>
<td>{{if .GithubRepo}}<a href="https://github.com/{{.GithubRepo}}">{{.GithubRepo}}</a>{{else}}&mdash;{{end}}</td>
<td style="word-break:break-all"><a href="{{.Link}}">{{.Link}}</a></td>
</tr>
{{end}}</table>
<p><a href="/help">How botlink works — help</a></p>
</body></html>`

const panelDetailTmpl = `<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="refresh" content="15">
<title>{{.Row.Title}} — botlink panel</title>
<style>` + panelCSS + `</style></head><body>
<h1>{{.Row.Title}}</h1>
<p><b>Task:</b> <code>{{.Row.ID}}</code> &middot; created {{.Row.Created}} &middot;
state <span class="badge {{stateClass .Row.State}}">{{.Row.State}}</span>
{{if ge .Row.Pct 0}}&middot; {{.Row.Pct}}%{{end}}
{{if .Row.LastEvent}}&middot; last event {{.Row.LastEvent}}{{end}}</p>
<p>{{.Row.Description}}</p>
<p><b>Task link (paste this to the model):</b></p>
<pre>{{.Row.Link}}</pre>
<p><a href="{{.Row.Link}}">open task page</a>
{{if .Row.GithubRepo}}&middot; <b>GitHub:</b> <a href="https://github.com/{{.Row.GithubRepo}}">{{.Row.GithubRepo}}</a>{{end}}</p>
<p><a href="/panel">&larr; all tasks</a></p>
<h2>Meta</h2>
<table>
{{range $k, $v := .Meta}}<tr><td><code>{{$k}}</code></td><td>{{$v}}</td></tr>{{end}}
</table>
<h2>Drafts</h2>
{{if .Drafts}}<table>
<tr><th>who</th><th>files changed</th><th>draft diff</th></tr>
{{range .Drafts}}<tr><td>{{.Who}}</td><td>{{.Count}}</td><td><a href="{{.URL}}">GET {{.URL}}</a></td></tr>{{end}}
</table>{{else}}<p><em>none yet</em></p>{{end}}
<h2>Posted diffs ({{len .Diffs}})</h2>
{{if .Diffs}}{{range .Diffs}}<a href="/t/{{$.Row.ID}}/{{$.Token}}/diff/{{.}}">{{.}}</a><br>
{{end}}{{else}}<p><em>none yet</em></p>{{end}}
<h2>Events (newest first)</h2>
<table>
<tr><th>time (UTC)</th><th>state</th><th>who</th><th>pct</th><th>note</th></tr>
{{range .Events}}<tr><td>{{.TS}}</td><td><span class="badge {{stateClass .State}}">{{.State}}</span></td>
<td>{{.Who}}</td><td>{{if ge .Pct 0}}{{.Pct}}{{else}}&mdash;{{end}}</td><td>{{.Note}}</td></tr>
{{end}}</table>
<h2>Prompt</h2>
<pre>{{.Prompt}}</pre>
</body></html>`

var panelListPage = template.Must(template.New("panelList").
	Funcs(template.FuncMap{"stateClass": panelStateClass}).Parse(panelListTmpl))

var panelDetailPage = template.Must(template.New("panelDetail").
	Funcs(template.FuncMap{"stateClass": panelStateClass}).Parse(panelDetailTmpl))
