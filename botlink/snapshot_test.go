package main

import (
	"os"
	"path/filepath"
	"reflect"
	"testing"
)

// The fixture is a real `npx -y repomix --style plain` output of a temp repo
// with: a file without a trailing newline (src/sub/c.txt), nested paths, a
// 1-line file (a.txt), a file whose own content contains lines of '=' that
// are NOT followed by a File: header (edge.txt), and the standard section
// headers and End-of-Codebase trailer. The expected contents were produced
// by running the reference TypeScript parser
// (botlink-mcp/src/repomix-index.ts, indexRepomixPlainBuffer) on the same
// file — except edge.txt: the Go parser now deliberately recognizes the
// 64-'=' "End of Codebase" trailer, so the last file no longer swallows it
// (the reference parser still does; that was the review finding).
func TestParseSnapshotRealRepomix(t *testing.T) {
	b, err := os.ReadFile(filepath.Join("testdata", "repomix-plain.txt"))
	if err != nil {
		t.Fatal(err)
	}
	got, err := parseSnapshot(b)
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]string{
		"src/sub/c.txt": "no trailing newline\n\n",
		"src/b.txt":     "line one\nline two\nline three\n\n",
		"a.txt":         "hello\n\n",
		"edge.txt":      "edge\n================\nnot a header\n================\ntail\n\n\n\n\n\n",
	}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("parsed snapshot mismatch:\n got %q\nwant %q", got, want)
	}
}

func TestParseSnapshot(t *testing.T) {
	cases := []struct {
		name string
		in   string
		want map[string]string
	}{
		{
			name: "two files; the blank separator line belongs to the content",
			in:   "================\nFile: a.txt\n================\nhello\n\n================\nFile: b.txt\n================\nworld\n\n",
			want: map[string]string{"a.txt": "hello\n\n", "b.txt": "world\n\n"},
		},
		{
			name: "last file runs to EOF",
			in:   "================\nFile: a.txt\n================\nhello\n",
			want: map[string]string{"a.txt": "hello\n"},
		},
		{
			name: "text before the first file block is ignored",
			in:   "preamble\n================\nFile Summary\n================\nsummary\n================\nFile: a.txt\n================\nbody\n",
			want: map[string]string{"a.txt": "body\n"},
		},
		{
			name: "known section closes the file before it",
			in:   "================\nFile: a.txt\n================\nbody\n\n================\nGit Logs\n================\nlogs\n",
			want: map[string]string{"a.txt": "body\n\n"},
		},
		{
			name: "header path is trimmed",
			in:   "================\nFile:   spaced.txt  \n================\nx\n",
			want: map[string]string{"spaced.txt": "x\n"},
		},
		{
			name: "duplicate path keeps the later entry",
			in:   "================\nFile: a.txt\n================\nfirst\n\n================\nFile: a.txt\n================\nsecond\n",
			want: map[string]string{"a.txt": "second\n"},
		},
		{
			// The required edge case: '=' lines inside a file's content that
			// are not followed by a File: header (and are not a known
			// section) are plain content.
			name: "equals lines without a File header stay content",
			in:   "================\nFile: a.txt\n================\nedge\n================\nnot a header\n================\ntail\n",
			want: map[string]string{"a.txt": "edge\n================\nnot a header\n================\ntail\n"},
		},
		{
			name: "delimiter must be exactly 16 equals",
			in:   "================\nFile: a.txt\n================\n===============\nFile: x\n===============\ntail\n", // 15 '='
			want: map[string]string{"a.txt": "===============\nFile: x\n===============\ntail\n"},
		},
		{
			name: "the 64-equals End of Codebase trailer ends the last file",
			in:   "================\nFile: a.txt\n================\nbody\n\n================================================================\nEnd of Codebase\n================================================================\n",
			want: map[string]string{"a.txt": "body\n\n"},
		},
		{
			name: "a 64-equals block with another middle line stays content",
			in:   "================\nFile: a.txt\n================\nbody\n\n================================================================\nFile Summary\n================================================================\n",
			want: map[string]string{"a.txt": "body\n\n================================================================\nFile Summary\n================================================================\n"},
		},
		{
			name: "crlf snapshot: delimiters detected, content keeps \\r",
			in:   "================\r\nFile: a.txt\r\n================\r\nhello\r\n\r\n",
			want: map[string]string{"a.txt": "hello\r\n\r\n"},
		},
		{
			// Port-exact: a "File: x" line between two 16-'=' lines inside a
			// file's content does split the file. The reference parser has
			// this behavior; this test documents it so the two parsers can
			// never silently diverge.
			name: "port-exact: content line File: between equals lines splits",
			in:   "================\nFile: a.txt\n================\nbefore\n================\nFile: b.txt\n================\nafter\n",
			want: map[string]string{"a.txt": "before\n", "b.txt": "after\n"},
		},
		{
			name: "no file blocks: empty map",
			in:   "just some text\n",
			want: map[string]string{},
		},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			got, err := parseSnapshot([]byte(c.in))
			if err != nil {
				t.Fatal(err)
			}
			if !reflect.DeepEqual(got, c.want) {
				t.Errorf("parse:\n got %q\nwant %q", got, c.want)
			}
		})
	}
}

func TestParseSnapshotEmptyInput(t *testing.T) {
	if _, err := parseSnapshot(nil); err == nil {
		t.Error("nil input: want error")
	}
	if _, err := parseSnapshot([]byte("")); err == nil {
		t.Error("empty input: want error")
	}
}
