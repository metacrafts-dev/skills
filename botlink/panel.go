package main

// Admin panel: mobile-first HTML pages (html/template + embedded CSS/JS),
// markdown "bot mode" via content negotiation, sorting, multi-select bulk
// copy/delete, and the JSON task feed.

import (
	"crypto/rand"
	"crypto/subtle"
	"embed"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"html/template"
	"io"
	"io/fs"
	"log"
	"mime"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"
)

//go:embed panel.css panel_list.html panel_detail.html panel_icons.html
var panelFS embed.FS

var (
	panelCSSBytes, _ = panelFS.ReadFile("panel.css")
	panelCSS         = template.CSS(panelCSSBytes)
	panelFuncs       = template.FuncMap{
		"stateClass": panelStateClass,
		"stateIcon":  panelStateIcon,
	}
	panelListPage   = template.Must(template.New("panel_list.html").Funcs(panelFuncs).ParseFS(panelFS, "panel_list.html", "panel_icons.html"))
	panelDetailPage = template.Must(template.New("panel_detail.html").Funcs(panelFuncs).ParseFS(panelFS, "panel_detail.html", "panel_icons.html"))
	panelLoginPage  = template.Must(template.Must(template.New("panel_login.html").Parse(panelLoginTmpl)).ParseFS(panelFS, "panel_icons.html"))
)

var panelStatesOrder = []string{
	"created", "delivered", "started", "progress", "completed", "failed", "picked_up",
}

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

func wantsMarkdown(r *http.Request) bool {
	switch strings.ToLower(r.URL.Query().Get("format")) {
	case "md":
		return true
	case "html":
		return false
	}
	return !strings.Contains(strings.ToLower(r.Header.Get("Accept")), "text/html")
}

func newPanelNonce() string {
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		return fmt.Sprintf("%x", time.Now().UnixNano())
	}
	return hex.EncodeToString(b[:])
}

func writePanelHTML(w http.ResponseWriter, code int, body, nonce string) {
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Content-Length", strconv.Itoa(len(body)))
	w.Header().Set("Vary", "Accept")
	harden(w)
	if nonce != "" {
		w.Header().Set("Content-Security-Policy",
			"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-"+nonce+"'; connect-src 'self'; form-action 'self'")
	}
	w.WriteHeader(code)
	io.WriteString(w, body)
}

func writePanelMarkdown(w http.ResponseWriter, body string) {
	w.Header().Set("Vary", "Accept")
	writeStr(w, http.StatusOK, "text/markdown; charset=utf-8", body)
}

func panelHome(w http.ResponseWriter, r *http.Request) {
	if panelKeyLogin(w, r, r.URL.Query().Get("key")) {
		return
	}
	md := wantsMarkdown(r)
	if !adminOK(r) {
		w.Header().Set("Vary", "Accept")
		if md {
			writeStr(w, http.StatusUnauthorized, "text/plain; charset=utf-8",
				"Unauthorized: send Authorization: Bearer <admin key>\n")
			return
		}
		panelLoginForm(w, "")
		return
	}
	sortBy, order := normalizeSort(r.URL.Query().Get("sort"), r.URL.Query().Get("order"))
	rows := panelTasksSorted(sortBy, order)
	counts := panelStateCounts(rows)
	if md {
		writePanelMarkdown(w, renderListMarkdown(rows, counts, sortBy, order))
		return
	}
	nonce := newPanelNonce()
	data := panelListData{
		CSS:    panelCSS,
		Nonce:  nonce,
		Total:  len(rows),
		Counts: counts,
		Sort:   sortBy,
		Order:  order,
		Rows:   rows,
	}
	var b strings.Builder
	if err := panelListPage.Execute(&b, data); err != nil {
		writeStr(w, 500, "text/plain; charset=utf-8", "panel render failed\n")
		return
	}
	writePanelHTML(w, http.StatusOK, b.String(), nonce)
}

const panelLoginTmpl = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>botlink panel</title>
<style>{{.CSS}}</style>
</head>
<body>
{{template "icons"}}
<div class="login-shell">
  <div class="login-wrap">
    <div class="login-card">
      <div class="login-head">
        <span class="login-badge" aria-hidden="true"><svg class="ico ico-lg" aria-hidden="true"><use href="#i-lock"/></svg></span>
        <div>
          <h1>botlink panel</h1>
          <p class="login-sub">Enter the admin key to view tasks.</p>
        </div>
      </div>
      {{if .Error}}<p class="alert" role="alert"><span class="alert-title"><svg class="ico" aria-hidden="true"><use href="#i-alert"/></svg><span>{{.Error}}</span></span></p>{{end}}
      <form method="post" action="/panel">
        <label class="field-label" for="admin-key">Admin key</label>
        <input id="admin-key" type="password" name="key" autocomplete="current-password" required autofocus>
        <button class="btn btn-primary login-submit" type="submit"><svg class="ico" aria-hidden="true"><use href="#i-lock"/></svg><span>Open panel</span></button>
      </form>
      <div class="login-foot">
        <a class="link-btn" href="/help"><svg class="ico" aria-hidden="true"><use href="#i-help"/></svg><span>Help</span></a>
      </div>
    </div>
  </div>
</div>
</body>
</html>`

// panelLoginForm is what an unauthenticated HTML /panel shows: a key form that
// POSTs back to /panel (keeping the key out of URLs and proxy logs). 401, not 404.
func panelLoginForm(w http.ResponseWriter, msg string) {
	w.Header().Set("Vary", "Accept")
	var b strings.Builder
	err := panelLoginPage.Execute(&b, struct {
		CSS   template.CSS
		Error string
	}{CSS: panelCSS, Error: msg})
	if err != nil {
		harden(w)
		writeStr(w, http.StatusUnauthorized, "text/html; charset=utf-8", "unauthorized\n")
		return
	}
	writeStr(w, http.StatusUnauthorized, "text/html; charset=utf-8", b.String())
}

// panelLoginPost answers the form: right key → cookie + 303 to /panel.
func panelLoginPost(w http.ResponseWriter, r *http.Request) {
	r.Body = http.MaxBytesReader(w, r.Body, 4096)
	if err := r.ParseForm(); err == nil && panelKeyLogin(w, r, r.PostFormValue("key")) {
		return
	}
	panelLoginForm(w, "Wrong key.")
}

type panelStateCount struct {
	State string
	Count int
	Class string
}

type panelListData struct {
	CSS    template.CSS
	Nonce  string
	Total  int
	Counts []panelStateCount
	Sort   string
	Order  string
	Rows   []panelRow
}

// panelRow is one line of the list page and one object of /panel/api/tasks.
// Link carries the task token: with the admin key off, the panel is public.
type panelRow struct {
	ID             string `json:"id"`
	Title          string `json:"title"`
	Description    string `json:"description,omitempty"`
	Created        string `json:"created"`
	GithubRepo     string `json:"github_repo,omitempty"`
	State          string `json:"state"`
	Pct            int    `json:"pct"`
	SourceSession  string `json:"source_session,omitempty"`
	RootDir        string `json:"root_dir,omitempty"`
	ModelHint      string `json:"model_hint,omitempty"`
	LastEvent      string `json:"last_event,omitempty"`
	LastEventState string `json:"last_event_state,omitempty"`
	LastEventWho   string `json:"last_event_who,omitempty"`
	LastEventNote  string `json:"last_event_note,omitempty"`

	Link string `json:"link"`

	createdTs      string // list ordering key: created event ts, else task.json Created
	CreatedRel     string `json:"-"`
	CreatedUTC     string `json:"-"`
	LastEventRel   string `json:"-"`
	LastEventUTC   string `json:"-"`
	LastEventShort string `json:"-"`
	ShortLink      string `json:"-"`
	ShortGithub    string `json:"-"`
}

func panelStateCounts(rows []panelRow) []panelStateCount {
	countsMap := make(map[string]int, len(panelStatesOrder))
	for _, r := range rows {
		countsMap[r.State]++
	}
	out := make([]panelStateCount, 0, len(panelStatesOrder))
	for _, st := range panelStatesOrder {
		out = append(out, panelStateCount{
			State: st,
			Count: countsMap[st],
			Class: panelStateClass(st),
		})
	}
	return out
}

func normalizeSort(sortBy, order string) (string, string) {
	if sortBy != "status" {
		sortBy = "created"
	}
	if order != "asc" {
		order = "desc"
	}
	return sortBy, order
}

func statusSortRank(state string) int {
	switch state {
	case "progress":
		return 0
	case "started":
		return 1
	case "delivered":
		return 2
	case "created":
		return 3
	case "completed":
		return 4
	case "failed":
		return 5
	case "picked_up":
		return 6
	default:
		return 7
	}
}

func parsePanelTime(s string) (time.Time, bool) {
	s = strings.TrimSpace(s)
	if s == "" {
		return time.Time{}, false
	}
	for _, layout := range []string{time.RFC3339Nano, time.RFC3339, "2006-01-02 15:04 MST", "2006-01-02 15:04 UTC"} {
		if t, err := time.Parse(layout, s); err == nil {
			return t, true
		}
	}
	return time.Time{}, false
}

func formatUTCTime(s string) string {
	if t, ok := parsePanelTime(s); ok {
		return t.UTC().Format("2006-01-02 15:04:05 UTC")
	}
	return s
}

func formatRelTime(s string, now time.Time) string {
	t, ok := parsePanelTime(s)
	if !ok {
		return s
	}
	d := now.Sub(t)
	if d < time.Minute {
		return "just now"
	}
	if d < time.Hour {
		return fmt.Sprintf("%d min ago", int(d.Minutes()))
	}
	if d < 24*time.Hour {
		return fmt.Sprintf("%d hr ago", int(d.Hours()))
	}
	if d < 30*24*time.Hour {
		return fmt.Sprintf("%d d ago", int(d.Hours()/24))
	}
	return t.UTC().Format("2006-01-02")
}

func truncEllipsis(s string, max int) string {
	r := []rune(s)
	if len(r) <= max {
		return s
	}
	return string(r[:max]) + "…"
}

func collapseSpaces(s string) string {
	return strings.Join(strings.Fields(s), " ")
}

func shortenTaskLink(id, token string) string {
	return "…/t/" + truncEllipsis(id, 16) + "/" + truncEllipsis(token, 6)
}

func shortenGithub(repo string) string {
	if len([]rune(repo)) <= 28 {
		return repo
	}
	if owner, name, ok := strings.Cut(repo, "/"); ok {
		return owner + "/" + truncEllipsis(name, 16)
	}
	return truncEllipsis(repo, 28)
}

func newerCreated(a, b panelRow) bool {
	ta, oka := parsePanelTime(a.createdTs)
	tb, okb := parsePanelTime(b.createdTs)
	if oka && okb && !ta.Equal(tb) {
		return ta.After(tb)
	}
	if a.createdTs != b.createdTs {
		return a.createdTs > b.createdTs
	}
	return a.ID > b.ID
}

func sortPanelRows(rows []panelRow, sortBy, order string) {
	sortBy, order = normalizeSort(sortBy, order)
	sort.SliceStable(rows, func(i, j int) bool {
		if sortBy == "status" {
			ri, rj := statusSortRank(rows[i].State), statusSortRank(rows[j].State)
			if ri != rj {
				if order == "asc" {
					return ri > rj
				}
				return ri < rj
			}
			return newerCreated(rows[i], rows[j])
		}
		if order == "asc" {
			return newerCreated(rows[j], rows[i])
		}
		return newerCreated(rows[i], rows[j])
	})
}

// panelTasks lists every locally readable task the same way index() does
// (skip unreadable/unparsable task.json; no per-task remote pull), newest created first.
func panelTasks() []panelRow {
	return panelTasksSorted("created", "desc")
}

func panelTasksSorted(sortBy, order string) []panelRow {
	entries, _ := os.ReadDir(filepath.Join(dir, "tasks"))
	rows := []panelRow{}
	now := time.Now().UTC()
	for _, e := range entries {
		raw, err := os.ReadFile(filepath.Join(dir, "tasks", e.Name(), "task.json"))
		if err != nil {
			continue
		}
		var t task
		if json.Unmarshal(raw, &t) != nil {
			continue
		}
		rows = append(rows, panelRowForAt(&t, now))
	}
	sortPanelRows(rows, sortBy, order)
	return rows
}

func panelRowFor(t *task) panelRow {
	return panelRowForAt(t, time.Now().UTC())
}

func panelRowForAt(t *task, now time.Time) panelRow {
	row := panelRow{
		ID: t.ID, Title: t.Title, Description: t.Description,
		Created: t.Created, GithubRepo: t.GithubRepo,
		State: "created", Pct: -1,
		Link:        publicURL + "/t/" + t.ID + "/" + t.Token + "/",
		ShortLink:   shortenTaskLink(t.ID, t.Token),
		ShortGithub: shortenGithub(t.GithubRepo),
	}
	if m, err := readMeta(t.ID); err == nil {
		row.SourceSession, row.RootDir, row.ModelHint = m["source_session"], m["root_dir"], m["model_hint"]
	}
	evs, _ := readEvents(t.ID)
	row.State, row.Pct = deriveState(evs)
	if len(evs) > 0 { // events are chronological: the last one is the newest
		last := evs[len(evs)-1]
		row.LastEvent = last.TS
		row.LastEventState = last.State
		row.LastEventWho = last.Who
		row.LastEventNote = last.Note
		row.LastEventRel = formatRelTime(last.TS, now)
		row.LastEventUTC = formatUTCTime(last.TS)
		row.LastEventShort = truncEllipsis(collapseSpaces(last.Note), 120)
		row.createdTs = evs[0].TS // the created event comes first
	}
	if row.createdTs == "" {
		row.createdTs = t.Created // pre-lifecycle task without events: fall back to task.json
	}
	row.CreatedRel = formatRelTime(row.createdTs, now)
	row.CreatedUTC = formatUTCTime(row.createdTs)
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

// pullRemoteTasks copies tasks that exist only on the storage box (created on
// another host) into the local data dir, so listings include them.
func pullRemoteTasks() error {
	if remote == "" {
		return nil
	}
	out, err := exec.Command("rclone", append([]string{"lsf", "--dirs-only", remote + "/tasks/"}, rcFlags...)...).Output()
	if err != nil {
		return err
	}
	for _, id := range strings.Fields(string(out)) {
		loadTaskByID(strings.TrimSuffix(id, "/")) // validates the id and pulls it if missing
	}
	return nil
}

func panelAPITasks(w http.ResponseWriter, r *http.Request) {
	if !adminOK(r) {
		notFound(w)
		return
	}
	if r.URL.Query().Get("pull") == "1" {
		if err := pullRemoteTasks(); err != nil {
			log.Printf("pull remote tasks: %v", err)
			w.Header().Set("X-Botlink-Pull", "failed")
		}
	}
	sortBy, order := normalizeSort(r.URL.Query().Get("sort"), r.URL.Query().Get("order"))
	raw, _ := json.MarshalIndent(panelTasksSorted(sortBy, order), "", " ")
	writeBytes(w, 200, "application/json", append(raw, '\n'))
}

type panelDeleteFailure struct {
	ID    string `json:"id"`
	Error string `json:"error"`
}

func panelAPIDelete(w http.ResponseWriter, r *http.Request) {
	if !adminOK(r) {
		notFound(w)
		return
	}
	if r.Header.Get("X-Botlink-Panel") != "1" {
		writeJSON(w, http.StatusForbidden, map[string]string{"error": "missing X-Botlink-Panel header"})
		return
	}
	ct, _, _ := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if ct != "application/json" {
		writeJSON(w, http.StatusForbidden, map[string]string{"error": "Content-Type must be application/json"})
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, 64*1024)
	var req struct {
		IDs []string `json:"ids"`
	}
	dec := json.NewDecoder(r.Body)
	if err := dec.Decode(&req); err != nil {
		code := http.StatusBadRequest
		if strings.Contains(err.Error(), "request body too large") {
			code = http.StatusRequestEntityTooLarge
		}
		writeJSON(w, code, map[string]string{"error": "invalid JSON body"})
		return
	}
	if req.IDs == nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "missing ids"})
		return
	}
	if len(req.IDs) > 200 {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "too many ids (max 200)"})
		return
	}
	deleted := []string{}
	failed := []panelDeleteFailure{}
	seen := make(map[string]bool, len(req.IDs))
	for _, id := range req.IDs {
		if seen[id] {
			continue
		}
		seen[id] = true
		t, err := loadTaskByID(id)
		if err != nil {
			failed = append(failed, panelDeleteFailure{ID: id, Error: err.Error()})
			continue
		}
		if t.GithubRepo != "" {
			if err := cleanupTask(t); err != nil {
				failed = append(failed, panelDeleteFailure{ID: id, Error: err.Error()})
				continue
			}
		}
		if err := deleteTask(id); err != nil {
			failed = append(failed, panelDeleteFailure{ID: id, Error: err.Error()})
			continue
		}
		deleted = append(deleted, id)
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"deleted": deleted,
		"failed":  failed,
	})
}

// panelDraft is one draft overlay shown on the detail page.
type panelDraft struct {
	Who   string
	Count int
	URL   string
}

type panelEvent struct {
	TS    string
	Rel   string
	UTC   string
	State string
	Who   string
	Note  string
	Pct   int
}

type panelDetailData struct {
	CSS         template.CSS
	Nonce       string
	Row         panelRow
	Token       string
	Meta        map[string]string
	Prompt      string
	PromptLines int
	Events      []panelEvent
	Drafts      []panelDraft
	Diffs       []string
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
	now := time.Now().UTC()
	d := panelDetailData{Row: panelRowForAt(t, now), Token: t.Token, Meta: map[string]string{}}
	if m, err := readMeta(t.ID); err == nil {
		d.Meta = m
	}
	if p, err := readTaskFile(t.ID, "prompt.md"); err == nil {
		d.Prompt = string(p)
	} else {
		d.Prompt = "(prompt.md missing)"
	}
	if d.Prompt != "" {
		d.PromptLines = strings.Count(strings.TrimSuffix(d.Prompt, "\n"), "\n") + 1
	}
	evs, _ := readEvents(t.ID)
	for _, ev := range panelNewestFirst(evs) {
		d.Events = append(d.Events, panelEvent{
			TS:    ev.TS,
			Rel:   formatRelTime(ev.TS, now),
			UTC:   formatUTCTime(ev.TS),
			State: ev.State,
			Who:   ev.Who,
			Note:  ev.Note,
			Pct:   ev.Pct,
		})
	}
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
	if wantsMarkdown(r) {
		writePanelMarkdown(w, renderDetailMarkdown(d))
		return
	}
	d.CSS = panelCSS
	d.Nonce = newPanelNonce()
	var b strings.Builder
	if err := panelDetailPage.Execute(&b, d); err != nil {
		writeStr(w, 500, "text/plain; charset=utf-8", "panel render failed\n")
		return
	}
	writePanelHTML(w, http.StatusOK, b.String(), d.Nonce)
}

// mdInline sanitizes user-controlled text so it cannot break markdown tables,
// headings, lists, or links.
func mdInline(s string) string {
	s = strings.ReplaceAll(s, "\r\n", " ")
	s = strings.ReplaceAll(s, "\r", " ")
	s = strings.ReplaceAll(s, "\n", " ")
	s = strings.ReplaceAll(s, "\t", " ")
	var b strings.Builder
	b.Grow(len(s))
	for _, r := range s {
		switch r {
		case '\\', '|', '`', '[', ']', '<', '>':
			b.WriteByte('\\')
		}
		b.WriteRune(r)
	}
	return b.String()
}

func mdOrDash(s string) string {
	if strings.TrimSpace(s) == "" {
		return "—"
	}
	return mdInline(s)
}

func mdCodeFence(s string) string {
	maxRun, cur := 0, 0
	for _, r := range s {
		if r == '`' {
			cur++
			if cur > maxRun {
				maxRun = cur
			}
		} else {
			cur = 0
		}
	}
	n := maxRun + 1
	if n < 3 {
		n = 3
	}
	fence := strings.Repeat("`", n)
	body := strings.ReplaceAll(s, "\r\n", "\n")
	if body != "" && !strings.HasSuffix(body, "\n") {
		body += "\n"
	}
	return fence + "\n" + body + fence + "\n"
}

func renderListMarkdown(rows []panelRow, counts []panelStateCount, sortBy, order string) string {
	var b strings.Builder
	fmt.Fprintf(&b, "# botlink tasks\n\nTotal: %d", len(rows))
	for _, c := range counts {
		fmt.Fprintf(&b, " | %s: %d", c.State, c.Count)
	}
	fmt.Fprintf(&b, "\nSort: %s %s\n\n", sortBy, order)
	if len(rows) == 0 {
		b.WriteString("_No tasks._\n")
		return b.String()
	}
	b.WriteString("| id | title | state | pct | source | model | created | last event | model link | github code (optional) |\n")
	b.WriteString("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n")
	for _, r := range rows {
		pct := "—"
		if r.Pct >= 0 {
			pct = fmt.Sprintf("%d%%", r.Pct)
		}
		created := mdInline(r.CreatedRel)
		if r.CreatedUTC != "" && r.CreatedUTC != r.CreatedRel {
			created += " (" + mdInline(r.CreatedUTC) + ")"
		}
		lastEv := "—"
		if r.LastEvent != "" {
			parts := []string{mdInline(r.LastEventRel)}
			if r.LastEventUTC != "" && r.LastEventUTC != r.LastEventRel {
				parts[0] += " (" + mdInline(r.LastEventUTC) + ")"
			}
			if r.LastEventState != "" {
				parts = append(parts, mdInline(r.LastEventState))
			}
			if r.LastEventWho != "" {
				parts = append(parts, mdInline(r.LastEventWho))
			}
			if r.LastEventShort != "" {
				parts = append(parts, mdInline(r.LastEventShort))
			}
			lastEv = strings.Join(parts, " · ")
		}
		gh := "—"
		if r.GithubRepo != "" {
			gh = "https://github.com/" + mdInline(r.GithubRepo)
		}
		fmt.Fprintf(&b, "| `%s` | %s | %s | %s | %s | %s | %s | %s | %s | %s |\n",
			mdInline(r.ID),
			mdOrDash(r.Title),
			mdInline(r.State),
			pct,
			mdOrDash(r.SourceSession),
			mdOrDash(r.ModelHint),
			created,
			lastEv,
			mdInline(r.Link),
			gh,
		)
	}
	return b.String()
}

func renderDetailMarkdown(d panelDetailData) string {
	var b strings.Builder
	fmt.Fprintf(&b, "# %s\n\n", mdOrDash(d.Row.Title))
	fmt.Fprintf(&b, "- **ID:** `%s`\n", mdInline(d.Row.ID))
	if d.Row.Pct >= 0 {
		fmt.Fprintf(&b, "- **State:** %s (%d%%)\n", mdInline(d.Row.State), d.Row.Pct)
	} else {
		fmt.Fprintf(&b, "- **State:** %s\n", mdInline(d.Row.State))
	}
	created := mdInline(d.Row.CreatedRel)
	if d.Row.CreatedUTC != "" && d.Row.CreatedUTC != d.Row.CreatedRel {
		created += " (" + mdInline(d.Row.CreatedUTC) + ")"
	}
	fmt.Fprintf(&b, "- **Created:** %s\n", created)
	fmt.Fprintf(&b, "- **Model link:** %s\n", mdInline(d.Row.Link))
	if d.Row.GithubRepo != "" {
		fmt.Fprintf(&b, "- **GitHub:** https://github.com/%s\n", mdInline(d.Row.GithubRepo))
	}
	if d.Row.Description != "" {
		fmt.Fprintf(&b, "- **Description:** %s\n", mdInline(d.Row.Description))
	}

	b.WriteString("\n## Meta\n\n")
	if len(d.Meta) == 0 {
		b.WriteString("_none_\n")
	} else {
		keys := make([]string, 0, len(d.Meta))
		for k := range d.Meta {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		b.WriteString("| key | value |\n| --- | --- |\n")
		for _, k := range keys {
			fmt.Fprintf(&b, "| `%s` | %s |\n", mdInline(k), mdOrDash(d.Meta[k]))
		}
	}

	b.WriteString("\n## Drafts\n\n")
	if len(d.Drafts) == 0 {
		b.WriteString("_none yet_\n")
	} else {
		b.WriteString("| who | files changed | url |\n| --- | --- | --- |\n")
		for _, dr := range d.Drafts {
			fmt.Fprintf(&b, "| %s | %d | %s |\n", mdInline(dr.Who), dr.Count, mdInline(publicURL+dr.URL))
		}
	}

	b.WriteString("\n## Posted diffs (")
	b.WriteString(strconv.Itoa(len(d.Diffs)))
	b.WriteString(")\n\n")
	if len(d.Diffs) == 0 {
		b.WriteString("_none yet_\n")
	} else {
		for _, name := range d.Diffs {
			fmt.Fprintf(&b, "- `%s`: %s/t/%s/%s/diff/%s\n",
				mdInline(name), mdInline(publicURL), mdInline(d.Row.ID), mdInline(d.Token), url.PathEscape(name))
		}
	}

	b.WriteString("\n## Events (newest first)\n\n")
	if len(d.Events) == 0 {
		b.WriteString("_no events yet_\n")
	} else {
		b.WriteString("| time | state | who | pct | note |\n| --- | --- | --- | --- | --- |\n")
		for _, ev := range d.Events {
			pct := "—"
			if ev.Pct >= 0 {
				pct = fmt.Sprintf("%d%%", ev.Pct)
			}
			ts := mdInline(ev.Rel)
			if ev.UTC != "" && ev.UTC != ev.Rel {
				ts += " (" + mdInline(ev.UTC) + ")"
			}
			fmt.Fprintf(&b, "| %s | %s | %s | %s | %s |\n",
				ts, mdInline(ev.State), mdOrDash(ev.Who), pct, mdOrDash(ev.Note))
		}
	}

	b.WriteString("\n## Prompt\n\n")
	b.WriteString(mdCodeFence(d.Prompt))
	return b.String()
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

// panelStateIcon maps a lifecycle state to an SVG sprite symbol id.
func panelStateIcon(state string) string {
	switch state {
	case "created", "delivered", "started", "progress", "completed", "failed", "picked_up":
		return "i-state-" + state
	default:
		return "i-state-unknown"
	}
}
