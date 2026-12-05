// snapshot.go — parses repomix plain-style snapshots (snapshot.txt) into the
// base map: repo-relative path -> file content.
//
// This is a 1:1 port of botlink-mcp/src/repomix-index.ts
// (indexRepomixPlainBuffer), so the Go and TypeScript sides always agree on
// what a file's content is:
//   - a file block is a line of exactly 16 '=', a "File: <path>" line, then
//     another 16-'=' line (real repomix output delimits the *sections* with
//     64 '=', which never match);
//   - <path> is the header text after "File: ", trimmed;
//   - the content starts right after the closing delimiter's newline and
//     ends right before the line that starts the next recognized block, so
//     it keeps the newline of its last line plus repomix's blank separator
//     line — a repo file "hello\n" parses as "hello\n\n";
//   - a 16-'=' / known-section-name / 16-'=' block closes the current file
//     and is skipped, and the 64-'=' "End of Codebase" block repomix appends
//     after the last file is likewise recognized, so the last file does not
//     swallow it;
//   - 16-'=' lines with any other middle line (a '=' line inside a file's
//     own content, not followed by a File: header) are plain content;
//   - the last file otherwise runs to EOF, and text before the first file
//     block is ignored;
//   - a duplicate path keeps the later entry.
//
// Known limit: a file's own content can still forge a "File: " header
// between two 16-'=' lines; diffs are generated from base.tar.gz, not the
// snapshot.
package main

import (
	"bytes"
	"errors"
	"strings"
)

const snapDelimiter = "================"

var snapDelimBytes = []byte(snapDelimiter)

// snapTrailer is the 64-'=' line that frames the "End of Codebase" block
// repomix appends after the last file.
var (
	snapTrailer     = strings.Repeat("=", 64)
	snapTrailerName = "End of Codebase"
)

// snapSections mirrors KNOWN_SECTIONS in the reference parser.
var snapSections = map[string]bool{
	"File Summary":         true,
	"Directory Structure":  true,
	"Files":                true,
	"Git Logs":             true,
	"End of Codebase":      true,
	"User Provided Header": true,
	"Instruction":          true,
}

// snapLine is one line of a snapshot. [start, end) is the line text without
// its terminator (a "\r" just before the "\n" is excluded from the text);
// next is where the following line starts, i.e. just after the "\n".
type snapLine struct{ start, end, next int }

// splitSnapLines splits b the way the reference parser does: a trailing
// "\n" produces no extra empty line, and "\r" is stripped from the line text
// only (the byte ranges keep it).
func splitSnapLines(b []byte) []snapLine {
	var lines []snapLine
	for pos := 0; pos < len(b); {
		rel := bytes.IndexByte(b[pos:], 0x0a)
		end, next := len(b), len(b)
		if rel >= 0 {
			end, next = pos+rel, pos+rel+1
		}
		if end > pos && b[end-1] == 0x0d {
			end--
		}
		lines = append(lines, snapLine{start: pos, end: end, next: next})
		pos = next
	}
	return lines
}

func isSnapDelim(b []byte, l snapLine) bool {
	return l.end-l.start == len(snapDelimiter) && bytes.Equal(b[l.start:l.end], snapDelimBytes)
}

func isSnapTrailer(b []byte, l snapLine) bool {
	return l.end-l.start == len(snapTrailer) && bytes.Equal(b[l.start:l.end], []byte(snapTrailer))
}

// parseSnapshot returns the snapshot's files as map[path]content. The only
// error is an empty input; anything else parses to a (possibly empty) map.
func parseSnapshot(b []byte) (map[string]string, error) {
	if len(b) == 0 {
		return nil, errors.New("empty snapshot")
	}
	lines := splitSnapLines(b)
	type block struct {
		path       string
		start, end int
	}
	var blocks []block
	path, start := "", 0
	open := false
	closeFile := func(endByte int) {
		if open {
			if endByte < start {
				endByte = start
			}
			blocks = append(blocks, block{path: path, start: start, end: endByte})
			open = false
		}
	}
	for i := 0; i < len(lines); i++ {
		if i+2 >= len(lines) {
			break // remaining lines can never start a block
		}
		l0, l1, l2 := lines[i], lines[i+1], lines[i+2]
		// the 64-'=' "End of Codebase" trailer ends the last file
		if isSnapTrailer(b, l0) && isSnapTrailer(b, l2) &&
			string(b[l1.start:l1.end]) == snapTrailerName {
			closeFile(l0.start)
			i += 2
			continue
		}
		if !isSnapDelim(b, l0) || !isSnapDelim(b, l2) {
			continue
		}
		header := string(b[l1.start:l1.end])
		switch {
		case strings.HasPrefix(header, "File: "):
			closeFile(l0.start)
			path = strings.TrimSpace(strings.TrimPrefix(header, "File: "))
			start = l2.next
			open = true
			i += 2
		case snapSections[header]:
			closeFile(l0.start)
			i += 2
		}
	}
	closeFile(len(b))
	files := make(map[string]string, len(blocks))
	for _, blk := range blocks {
		files[blk.path] = string(b[blk.start:blk.end])
	}
	return files, nil
}
