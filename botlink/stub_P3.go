// stub_P3.go — TEMPORARY, parcel P3 only. parseSnapshot's real home is
// botlink/snapshot.go (written by another parcel against the same signature).
// The orchestrator deletes this file at merge.
package main

import (
	"fmt"
	"strings"
)

const p3Delim = "================"

// parseSnapshot parses the repomix plain format: blocks of
// "================\nFile: <path>\n================\n<content>" (see
// botlink-mcp/src/repomix-index.ts for the reference parser). Minimal stub:
// content runs to the next delimiter line, enough for the P3 tests.
func parseSnapshot(b []byte) (map[string]string, error) {
	files := map[string]string{}
	lines := strings.Split(strings.ReplaceAll(string(b), "\r\n", "\n"), "\n")
	for i := 0; i+2 < len(lines); i++ {
		if lines[i] != p3Delim || lines[i+2] != p3Delim || !strings.HasPrefix(lines[i+1], "File: ") {
			continue
		}
		p := strings.TrimSpace(strings.TrimPrefix(lines[i+1], "File: "))
		var body []string
		for j := i + 3; j < len(lines) && lines[j] != p3Delim; j++ {
			body = append(body, lines[j])
			i = j
		}
		if p != "" {
			files[p] = strings.Join(body, "\n")
		}
	}
	if len(files) == 0 {
		return nil, fmt.Errorf("no File: blocks found in snapshot")
	}
	return files, nil
}
