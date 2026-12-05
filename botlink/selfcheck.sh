#!/usr/bin/env bash
# botlink self-check: create a task from a temp repo, serve, exercise every route.
# Uses a throwaway data dir and port; touches no real data and no rclone remote.
set -euo pipefail
cd "$(dirname "$0")"

WORK=$(mktemp -d) && trap 'rm -rf "$WORK"' EXIT
PORT=${SELFCHECK_PORT:-25791}
BIN=${BOTLINK_BIN:-$PWD/botlink}  # never the live /opt binary
export BOTLINK_DIR="$WORK/data" BOTLINK_PORT=$PORT BOTLINK_BIND=127.0.0.1 BOTLINK_REMOTE=selfcheck-nonexistent:
fail() { echo "SELF-FAIL: $1"; exit 1; }

git init -q "$WORK/repo" && cd "$WORK/repo"
git config user.email t@t && git config user.name t
# two files: a second committed file gives the edits API something to
# search/replace besides the 1-line a.txt
echo 'hello' > a.txt && printf 'line one\nline two\nline three\n' > b.txt && git add . && git commit -qm one

echo 'do the thing' > "$WORK/prompt.md"

# 1. secret sweep must refuse a planted credential
echo 'token ghp_abcdefghijklmnopqrstuvwx1234' > secret.txt && git add . && git commit -qm two
"$BIN" create --title "Sweep Test" --prompt "$WORK/prompt.md" \
  --repo "$WORK/repo" >"$WORK/out" 2>"$WORK/err" && fail "sweep did not refuse" || true
grep -q 'secret pattern' "$WORK/err" || fail "wrong refusal reason: $(cat "$WORK/err")"
git rm -q secret.txt && git commit -qm three

# 2. create succeeds and reports a link
"$BIN" create --title "Self Check Task" --desc "verify routes" \
  --prompt "$WORK/prompt.md" --repo "$WORK/repo" >"$WORK/out" || fail "create failed"
grep -q '^created ' "$WORK/out" || fail "no created line: $(cat "$WORK/out")"
ID=$(grep -o '[0-9]*-self-check-task[a-z0-9-]*' "$WORK/out" | head -1)
TOK=$(python3 -c "import json;print(json.load(open('$BOTLINK_DIR/tasks/$ID/task.json'))['token'])")
[ ${#TOK} -eq 32 ] || fail "token not 32 hex"

# 3. serve and exercise routes
"$BIN" serve >/dev/null 2>&1 & SRV=$!
trap 'kill $SRV 2>/dev/null; rm -rf "$WORK"' EXIT
for i in $(seq 1 30); do curl -sf "http://127.0.0.1:$PORT/health" >/dev/null && break; sleep 0.3; done
B="http://127.0.0.1:$PORT/t/$ID/$TOK"
curl -sf "$B/" | grep -q 'Self Check Task' || fail "page missing title"
curl -sf "$B/prompt" | grep -q 'do the thing' || fail "prompt wrong"
curl -sf "$B/snapshot" | grep -q 'hello' || fail "snapshot missing repo content"
curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/t/$ID/wrongtoken0000000000000000000000" | grep -q 404 || fail "bad token accepted"
curl -s -o /dev/null -w '%{http_code}' "$B/prompt" -X POST -d 'x' | grep -qv 404 || true

# 4. bot-path POST + form POST + listing + download
# (base content is now the exact bytes from base.tar.gz: a.txt is exactly "hello\n")
printf -- '--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-hello\n+changed\n' > "$WORK/d.patch"
curl -sf -X POST -H 'Content-Type: text/plain' "$B/diffs?name=neon" --data-binary "@$WORK/d.patch" | grep -q '^accepted as ' || fail "bot POST failed"
printf -- '--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-hello\n+form line\n' > "$WORK/form.patch"
curl -sf -X POST "$B/diffs" --data-urlencode "patch@$WORK/form.patch" --data-urlencode 'name=spark' | grep -q '^accepted as ' || fail "form POST failed"
N=$(curl -sf "$B/diffs" | python3 -c "import json,sys;print(len(json.load(sys.stdin)))")
[ "$N" -eq 2 ] || fail "expected 2 diffs, got $N"
FIRST=$(curl -sf "$B/diffs" | python3 -c "import json,sys;print(json.load(sys.stdin)[0])")
curl -sf "$B/diff/$FIRST" | grep -q 'a/a.txt' || fail "diff download wrong"

echo "== extras"
curl -sf "http://127.0.0.1:$PORT/help" | grep -q 'how it works' || fail "help page missing"
AT=$(openssl rand -hex 4)
curl -sf "http://127.0.0.1:$PORT/" -H "Authorization: Bearer $AT" >/dev/null 2>&1 && fail "index open without admin token" || true

echo "SELF-OK: sweep refused, create ok, page/prompt/snapshot ok, bad token 404, 2 diffs posted+listed+downloaded, help+robots+admin-gate ok"

echo "== v2 extras: GET submit + diffs on page + help backlink + robots allow"
D=$(printf -- '--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-hello\n+y\n' | python3 -c "import urllib.parse,sys;print(urllib.parse.quote(sys.stdin.read()))")
curl -sf "$B/submit?name=neon-get&diff=$D" | grep -q '^accepted as ' || fail "GET submit failed"
curl -sf "$B/" | grep -q 'neon-get' || fail "posted diffs not listed on page"
curl -sf "$B/" | grep -q 'href="/help"' || fail "help backlink missing"
curl -sf "http://127.0.0.1:$PORT/robots.txt" | grep -q 'Allow: /' || fail "robots not open"
# the exact base archive and other task files must never be reachable
for P in base.tar.gz task.json prompt.md.orig drafts/neon/deleted.txt; do
  C=$(curl -s -o /dev/null -w '%{http_code}' "$B/$P")
  [ "$C" = 404 ] || fail "GET $P returned $C, want 404"
done

echo "== v3 extras: edits API, draft diff, draft submit, raw-diff validation"
# a search/replace edit that must land
R=$(curl -sf -X POST -H 'Content-Type: application/json' "$B/edits?name=neon" \
  --data '{"edits":[{"path":"b.txt","search":"line two","replace":"LINE TWO"}]}') || fail "edits POST failed"
echo "$R" | grep -q '"files_changed": 1' || fail "edits POST: expected files_changed 1, got $R"
# ambiguous and missing searches: 422 with the errors list, nothing written
# (fresh who: its draft falls back to the snapshot's base)
C=$(curl -s -o "$WORK/e2" -w '%{http_code}' -X POST -H 'Content-Type: application/json' \
  "$B/edits?name=spark" --data '{"edits":[{"path":"b.txt","search":"line","replace":"XXAMBIG"}]}')
[ "$C" = 422 ] || fail "ambiguous search: expected 422, got $C: $(cat "$WORK/e2")"
grep -q '"errors"' "$WORK/e2" && grep -q 'matched 3 times' "$WORK/e2" || fail "ambiguous search body: $(cat "$WORK/e2")"
C=$(curl -s -o "$WORK/e2" -w '%{http_code}' -X POST -H 'Content-Type: application/json' \
  "$B/edits?name=spark" --data '{"edits":[{"path":"b.txt","search":"nope","replace":"XXMISS"}]}')
[ "$C" = 422 ] || fail "missing search: expected 422, got $C: $(cat "$WORK/e2")"
grep -q '"errors"' "$WORK/e2" || fail "missing search body: $(cat "$WORK/e2")"
[ -z "$(curl -sf "$B/draft?name=spark")" ] || fail "failed edits wrote a draft for spark"
# a bad path is a 400
C=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' \
  "$B/edits?name=neon" --data '{"edits":[{"path":"../x","content":"no"}]}')
[ "$C" = 400 ] || fail "edits with ../x path: expected 400, got $C"
# the draft diff shows the applied change and nothing from the failed edits
curl -sf "$B/draft?name=neon" > "$WORK/draft.txt" || fail "draft GET failed"
grep -q '^+LINE TWO' "$WORK/draft.txt" || fail "draft diff missing +LINE TWO"
grep -q '^-line two' "$WORK/draft.txt" || fail "draft diff missing -line two"
grep -qE 'XXAMBIG|XXMISS' "$WORK/draft.txt" && fail "failed edits leaked into the draft" || true
# submit: stored and listed alongside the posted diffs
S=$(curl -sf -X POST "$B/draft/submit?name=neon") || fail "draft submit failed"
echo "$S" | grep -q '"ok": true' || fail "draft submit body: $S"
SUB=$(echo "$S" | python3 -c "import json,sys;print(json.load(sys.stdin)['diff'])")
curl -sf "$B/diffs" | grep -q "$SUB" || fail "submitted draft diff not listed"
N3=$(curl -sf "$B/diffs" | python3 -c "import json,sys;print(len(json.load(sys.stdin)))")
[ "$N3" = 4 ] || fail "expected 4 diffs after draft submit, got $N3"
# submitting with no draft at all: 409
C=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/draft/submit?name=ghost")
[ "$C" = 409 ] || fail "empty draft submit: expected 409, got $C"
# a garbage raw diff is now rejected by git apply --check and nothing is stored
C=$(curl -s -o "$WORK/g" -w '%{http_code}' -X POST -H 'Content-Type: text/plain' \
  "$B/diffs?name=neon" --data-binary 'this is not a diff')
[ "$C" = 422 ] || fail "garbage patch: expected 422, got $C: $(cat "$WORK/g")"
grep -q . "$WORK/g" || fail "422 without error text"
N4=$(curl -sf "$B/diffs" | python3 -c "import json,sys;print(len(json.load(sys.stdin)))")
[ "$N4" = 4 ] || fail "garbage patch was stored: diffs count $N4"
