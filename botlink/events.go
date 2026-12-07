// Task lifecycle (LIFECYCLE.md, parcel P1): the append-only events.jsonl
// status log, the create-time meta.json, and the token-gated status/wait
// routes. States: created → delivered → started → (progress)* →
// completed | failed → picked_up.

package main

import (
	"encoding/json"
	"errors"
	"io/fs"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

// event is one line of events.jsonl:
// {"ts":"<RFC3339 UTC>","state":"<state>","who":"<name>","note":"<text>","pct":<0-100 or -1>}
type event struct {
	TS    string `json:"ts"`
	State string `json:"state"`
	Who   string `json:"who"`
	Note  string `json:"note"`
	Pct   int    `json:"pct"`
}

// stateRank orders the lifecycle for wait's "until <state> or later" match.
// completed and failed are alternatives at the same step.
var stateRank = map[string]int{
	"created": 0, "delivered": 1, "started": 2, "progress": 3,
	"completed": 4, "failed": 4, "picked_up": 5,
}

func validState(s string) bool {
	_, ok := stateRank[s]
	return ok
}

// terminalState is what waitTask long-polls for.
func terminalState(s string) bool {
	return s == "completed" || s == "failed" || s == "picked_up"
}

var whoRe = regexp.MustCompile(`^[a-z0-9._-]{1,40}$`)

// validWho lowercases s and checks the contract's [a-z0-9._-]{1,40} shape.
func validWho(s string) (string, bool) {
	s = strings.ToLower(s)
	return s, whoRe.MatchString(s)
}

// clampPct keeps pct inside -1..100.
func clampPct(p int) int {
	switch {
	case p < -1:
		return -1
	case p > 100:
		return 100
	}
	return p
}

// truncNote caps a note at 4000 characters (runes, not bytes).
func truncNote(s string) string {
	if len(s) <= 4000 { // <=4000 bytes can never exceed 4000 runes
		return s
	}
	n := 0
	for i := range s {
		if n == 4000 {
			return s[:i]
		}
		n++
	}
	return s
}

// ---- events.jsonl ----

// One append mutex per task: concurrent status posts must never interleave
// bytes inside one line of the append-only file.
var (
	evMu    sync.Mutex
	evLocks = map[string]*sync.Mutex{}
)

func eventLock(id string) *sync.Mutex {
	evMu.Lock()
	defer evMu.Unlock()
	m := evLocks[id]
	if m == nil {
		m = &sync.Mutex{}
		evLocks[id] = m
	}
	return m
}

func eventsPath(id string) string { return filepath.Join(dir, "tasks", id, "events.jsonl") }

// appendEvent appends one JSON line to the task's events.jsonl (O_APPEND under
// the task's mutex) and syncs the file to the storage box. An empty TS is
// stamped here as RFC3339 UTC.
func appendEvent(id string, e event) error {
	if e.TS == "" {
		e.TS = time.Now().UTC().Format(time.RFC3339)
	}
	line, err := json.Marshal(e)
	if err != nil {
		return err
	}
	mu := eventLock(id)
	mu.Lock()
	defer mu.Unlock()
	os.MkdirAll(filepath.Dir(eventsPath(id)), 0o755)
	f, err := os.OpenFile(eventsPath(id), os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644)
	if err != nil {
		return err
	}
	if _, err := f.Write(append(line, '\n')); err != nil {
		f.Close()
		return err
	}
	if err := f.Close(); err != nil {
		return err
	}
	syncUp(id, "events.jsonl")
	return nil
}

// readEvents parses events.jsonl; a missing file is an empty list and
// malformed lines are skipped (the file may also be read mid-append).
func readEvents(id string) ([]event, error) {
	b, err := os.ReadFile(eventsPath(id))
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return []event{}, nil
		}
		return nil, err
	}
	evs := []event{}
	for _, line := range strings.Split(string(b), "\n") {
		line = strings.TrimSpace(line)
		if line == "" {
			continue
		}
		var e event
		if json.Unmarshal([]byte(line), &e) != nil {
			continue
		}
		evs = append(evs, e)
	}
	return evs, nil
}

// deriveState implements the contract's States section: the state of the last
// non-progress event, or progress if a progress event came after it; the pct
// of the last event with pct >= 0, else -1. No events → created, -1.
// Completion always reads as 100 (and stays 100 after picked_up): completion
// paths post no pct, so a task last reported at 60 must not look 60% done
// after it finishes. A failed task keeps its last reported pct.
func deriveState(evs []event) (string, int) {
	if len(evs) == 0 {
		return "created", -1
	}
	last := -1 // index of the last non-progress event
	sawCompleted := false
	for i, e := range evs {
		if e.State != "progress" {
			last = i
		}
		if e.State == "completed" {
			sawCompleted = true
		}
	}
	state := "created"
	if last >= 0 {
		state = evs[last].State
	}
	for _, e := range evs[last+1:] {
		if e.State == "progress" {
			state = "progress"
			break
		}
	}
	pct := -1
	for _, e := range evs {
		if e.Pct >= 0 {
			pct = e.Pct
		}
	}
	if state == "completed" || (state == "picked_up" && sawCompleted) {
		pct = 100
	}
	return state, pct
}

// ---- meta.json ----

func metaPath(id string) string { return filepath.Join(dir, "tasks", id, "meta.json") }

// readMeta reads meta.json; a missing file is an empty map (tasks created
// before the lifecycle fields exist).
func readMeta(id string) (map[string]string, error) {
	b, err := os.ReadFile(metaPath(id))
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return map[string]string{}, nil
		}
		return nil, err
	}
	m := map[string]string{}
	if err := json.Unmarshal(b, &m); err != nil {
		return nil, err
	}
	return m, nil
}

// writeMeta writes meta.json (once, at create) and syncs it up.
func writeMeta(id string, m map[string]string) error {
	raw, err := json.MarshalIndent(m, "", " ")
	if err != nil {
		return err
	}
	if err := os.WriteFile(metaPath(id), raw, 0o644); err != nil {
		return err
	}
	syncUp(id, "meta.json")
	return nil
}

// ---- drafts overview for GET status ----

// countDrafts: who → files changed in that draft (every file under
// drafts/<who>/files plus the non-empty lines of drafts/<who>/deleted.txt).
// No drafts directory → empty map.
func countDrafts(id string) map[string]int {
	m := map[string]int{}
	root := filepath.Join(dir, "tasks", id, "drafts")
	whos, err := os.ReadDir(root)
	if err != nil {
		return m
	}
	for _, e := range whos {
		if !e.IsDir() {
			continue
		}
		who, n := e.Name(), 0
		filepath.WalkDir(filepath.Join(root, who, "files"),
			func(p string, d fs.DirEntry, err error) error {
				if err == nil && d != nil && !d.IsDir() {
					n++
				}
				return nil // a missing files/ dir just means zero files
			})
		if b, err := os.ReadFile(filepath.Join(root, who, "deleted.txt")); err == nil {
			for _, line := range strings.Split(string(b), "\n") {
				if strings.TrimSpace(line) != "" {
					n++
				}
			}
		}
		m[who] = n
	}
	return m
}

// ---- HTTP handlers (token-gated exactly like the other /t/{id}/{token}/ routes) ----

// statusReq is the POST status body: {"state","who","note","pct"} with pct
// optional (default -1).
type statusReq struct {
	State string `json:"state"`
	Who   string `json:"who"`
	Note  string `json:"note"`
	Pct   *int   `json:"pct"`
}

// statusResp answers POST status and the GET form: {"ok":true,"state":…,"pct":…}.
type statusResp struct {
	OK    bool   `json:"ok"`
	State string `json:"state"`
	Pct   int    `json:"pct"`
}

// statusFull is the GET status and wait body.
type statusFull struct {
	State  string            `json:"state"`
	Pct    int               `json:"pct"`
	Meta   map[string]string `json:"meta"`
	Events []event           `json:"events"`
	Drafts map[string]int    `json:"drafts"`
}

// statusEvent validates and appends one status event, then answers with the
// current state/pct. viaPost is false for the crawler-style GET form, which
// rejects picked_up.
func statusEvent(w http.ResponseWriter, t *task, viaPost bool, state, who, note string, pct int) {
	who, ok := validWho(who)
	if !ok {
		writeStr(w, 400, "text/plain; charset=utf-8", "bad who (want [a-z0-9._-]{1,40})\n")
		return
	}
	if !validState(state) {
		writeStr(w, 400, "text/plain; charset=utf-8", "bad state\n")
		return
	}
	if state == "picked_up" && !viaPost {
		writeStr(w, 400, "text/plain; charset=utf-8", "picked_up must be set via POST\n")
		return
	}
	e := event{State: state, Who: who, Note: truncNote(note), Pct: clampPct(pct)}
	if err := appendEvent(t.ID, e); err != nil {
		http.Error(w, "write failed", 500)
		return
	}
	evs, err := readEvents(t.ID)
	if err != nil {
		http.Error(w, "read failed", 500)
		return
	}
	st, p := deriveState(evs)
	raw, _ := json.Marshal(statusResp{OK: true, State: st, Pct: p})
	writeBytes(w, 200, "application/json", append(raw, '\n'))
}

func statusPost(w http.ResponseWriter, r *http.Request) {
	t := loadTask(r.PathValue("id"), r.PathValue("token"))
	if t == nil {
		notFound(w)
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, 1<<20) // notes are capped at 4000 chars anyway
	var req statusReq
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeStr(w, 400, "text/plain; charset=utf-8", "bad json\n")
		return
	}
	pct := -1
	if req.Pct != nil {
		pct = *req.Pct
	}
	statusEvent(w, t, true, req.State, req.Who, req.Note, pct)
}

// statusSet is the GET form of POST status for crawler-style fetchers.
func statusSet(w http.ResponseWriter, r *http.Request) {
	t := loadTask(r.PathValue("id"), r.PathValue("token"))
	if t == nil {
		notFound(w)
		return
	}
	q := r.URL.Query()
	pct := -1
	if s := q.Get("pct"); s != "" {
		v, err := strconv.Atoi(s)
		if err != nil {
			writeStr(w, 400, "text/plain; charset=utf-8", "bad pct\n")
			return
		}
		pct = v
	}
	statusEvent(w, t, false, q.Get("state"), q.Get("who"), q.Get("note"), pct)
}

// writeStatusBody answers with the GET-status JSON (also the wait body).
func writeStatusBody(w http.ResponseWriter, code int, t *task) {
	evs, err := readEvents(t.ID)
	if err != nil {
		http.Error(w, "read failed", 500)
		return
	}
	state, pct := deriveState(evs)
	meta, err := readMeta(t.ID)
	if err != nil {
		meta = map[string]string{} // tolerate unreadable meta over failing status
	}
	raw, err := json.MarshalIndent(statusFull{
		State: state, Pct: pct, Meta: meta, Events: evs, Drafts: countDrafts(t.ID),
	}, "", " ")
	if err != nil {
		http.Error(w, "encode failed", 500)
		return
	}
	writeBytes(w, code, "application/json", append(raw, '\n'))
}

func statusGet(w http.ResponseWriter, r *http.Request) {
	t := loadTask(r.PathValue("id"), r.PathValue("token"))
	if t == nil {
		notFound(w)
		return
	}
	writeStatusBody(w, 200, t)
}

// waitSem caps concurrent long-polls: each wait can hold a connection for up
// to 4 hours, so unbounded waits could exhaust the process. Above the cap the
// route answers 503 instead of queueing.
var waitSem = make(chan struct{}, 64)

func waitTask(w http.ResponseWriter, r *http.Request) {
	t := loadTask(r.PathValue("id"), r.PathValue("token"))
	if t == nil {
		notFound(w)
		return
	}
	q := r.URL.Query()
	until := q.Get("until")
	if until == "" {
		until = "completed"
	}
	if !validState(until) {
		writeStr(w, 400, "text/plain; charset=utf-8", "bad until\n")
		return
	}
	timeout := 600
	if s := q.Get("timeout"); s != "" {
		v, err := strconv.Atoi(s)
		if err != nil || v < 1 {
			writeStr(w, 400, "text/plain; charset=utf-8", "bad timeout\n")
			return
		}
		if v > 14400 {
			v = 14400
		}
		timeout = v
	}
	select {
	case waitSem <- struct{}{}:
		defer func() { <-waitSem }()
	default:
		writeStr(w, 503, "text/plain; charset=utf-8", "too many waiters\n")
		return
	}
	// The server's WriteTimeout (5 min) would cut a long poll (up to 4 h)
	// mid-wait; clear the write deadline for this response only.
	if err := http.NewResponseController(w).SetWriteDeadline(time.Time{}); err != nil {
		log.Printf("wait %s: clear write deadline: %v", t.ID, err)
	}
	deadline := time.Now().Add(time.Duration(timeout) * time.Second)
	for {
		evs, err := readEvents(t.ID)
		if err != nil {
			http.Error(w, "read failed", 500)
			return
		}
		state, _ := deriveState(evs)
		if terminalState(state) && stateRank[state] >= stateRank[until] {
			writeStatusBody(w, 200, t)
			return
		}
		remain := time.Until(deadline)
		if remain <= 0 {
			writeStatusBody(w, 408, t)
			return
		}
		pause := 2 * time.Second
		if pause > remain {
			pause = remain
		}
		timer := time.NewTimer(pause)
		select {
		case <-r.Context().Done(): // the polling client went away
			timer.Stop()
			return
		case <-timer.C: // re-read the events every 2 s
		}
	}
}
