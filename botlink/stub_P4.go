package main

// STUB (parcel P4 build shim): minimal stand-ins for the parcel P1 helpers the
// panel reads, with the exact signatures the contract fixes. They parse
// events.jsonl / meta.json straight from the task dir. The orchestrator
// deletes this file at the merge; P1's real implementations replace it.

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
)

// event is one line of a task's events.jsonl (contract: ts,state,who,note,pct).
type event struct {
	TS    string `json:"ts"`
	State string `json:"state"`
	Who   string `json:"who"`
	Note  string `json:"note"`
	Pct   int    `json:"pct"`
}

// readEvents reads a task's events.jsonl; a missing file means no events.
func readEvents(id string) ([]event, error) {
	b, err := os.ReadFile(filepath.Join(dir, "tasks", id, "events.jsonl"))
	if err != nil {
		if os.IsNotExist(err) {
			return nil, nil
		}
		return nil, err
	}
	var evs []event
	for _, line := range strings.Split(string(b), "\n") {
		if line = strings.TrimSpace(line); line == "" {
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

// deriveState: current state = the state of the last event whose state is not
// progress, or progress if a progress event came after it (which is simply the
// last event's state; no events means the task was created); current pct =
// the pct of the last event with pct >= 0, else -1.
func deriveState(evs []event) (string, int) {
	state, pct := "created", -1
	for _, e := range evs {
		if e.Pct >= 0 {
			pct = e.Pct
		}
	}
	if n := len(evs); n > 0 {
		state = evs[n-1].State
	}
	return state, pct
}

// readMeta reads meta.json; a missing file means an empty map.
func readMeta(id string) (map[string]string, error) {
	b, err := os.ReadFile(filepath.Join(dir, "tasks", id, "meta.json"))
	if err != nil {
		if os.IsNotExist(err) {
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
