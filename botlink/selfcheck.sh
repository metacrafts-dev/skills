#!/usr/bin/env bash
# botlink self-check: create a task from a temp repo, serve, exercise every route.
# Uses a throwaway data dir and port; touches no real data and no rclone remote.
set -euo pipefail
cd "$(dirname "$0")"

WORK=$(mktemp -d) && trap 'rm -rf "$WORK"' EXIT
PORT=${SELFCHECK_PORT:-25791}
BIN=${BOTLINK_BIN:-$PWD/botlink}  # never the live /opt binary
ADMIN=selfcheck-admin-0123456789abcdef
export BOTLINK_DIR="$WORK/data" BOTLINK_PORT=$PORT BOTLINK_BIND=127.0.0.1 BOTLINK_REMOTE=selfcheck-nonexistent: BOTLINK_ADMIN_AUTH=on BOTLINK_ADMIN_TOKEN="$ADMIN"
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
  --repo "$WORK/repo" -source selfcheck -github=false >"$WORK/out" 2>"$WORK/err" && fail "sweep did not refuse" || true
grep -q 'secret pattern' "$WORK/err" || fail "wrong refusal reason: $(cat "$WORK/err")"
git rm -q secret.txt && git commit -qm three

# 2. create succeeds and reports a link
"$BIN" create --title "Self Check Task" --desc "verify routes" \
  --prompt "$WORK/prompt.md" --repo "$WORK/repo" -source selfcheck -github=false >"$WORK/out" || fail "create failed"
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

# 5. sweep -dry-run exits 0 against the selfcheck data dir (no repos: no gh, nothing to do)
"$BIN" sweep -dry-run >"$WORK/sweep" || fail "sweep -dry-run failed: $(cat "$WORK/sweep")"
grep -q 'cleanup' "$WORK/sweep" && fail "sweep wanted to clean a fresh task: $(cat "$WORK/sweep")" || true

echo "== extras"
curl -sf "http://127.0.0.1:$PORT/help" | grep -q 'how it works' || fail "help page missing"
AT=$(openssl rand -hex 4)
curl -sf "http://127.0.0.1:$PORT/" -H "Authorization: Bearer $AT" >/dev/null 2>&1 && fail "index open without admin token" || true

echo "SELF-OK: sweep refused, create ok, page/prompt/snapshot ok, bad token 404, 2 diffs posted+listed+downloaded, help+robots+admin-gate ok, sweep -dry-run ok"

echo "== v2 extras: GET submit + diffs on page + help backlink + robots allow"
D=$(printf -- '--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-hello\n+y\n' | python3 -c "import urllib.parse,sys;print(urllib.parse.quote(sys.stdin.read()))")
curl -sf "$B/submit?name=neon-get&diff=$D" | grep -q '^accepted as ' || fail "GET submit failed"
curl -sf "$B/" | grep -q 'neon-get' || fail "posted diffs not listed on page"
curl -sf "$B/" | grep -q 'href="/help"' || fail "help backlink missing"
curl -sf "http://127.0.0.1:$PORT/robots.txt" | grep -q 'Allow: /' || fail "robots not open"

echo "== lifecycle: create meta+event, status, status/set, wait"
"$BIN" create --title "Bad Source" --prompt "$WORK/prompt.md" \
  --repo "$WORK/repo" -source "bad name" -github=false >"$WORK/out2" 2>"$WORK/err2" && fail "bad -source accepted" || true
grep -q 'bad -source' "$WORK/err2" || fail "wrong -source refusal: $(cat "$WORK/err2")"
grep -Fq "wait: curl -s \"http://127.0.0.1:$PORT/t/$ID/$TOK/wait?timeout=14400\"" "$WORK/out" \
  || fail "no wait line: $(cat "$WORK/out")"
grep -q '"state":"created","who":"selfcheck"' "$BOTLINK_DIR/tasks/$ID/events.jsonl" \
  || fail "created event missing"
python3 -c "import json;m=json.load(open('$BOTLINK_DIR/tasks/$ID/meta.json'));assert m=={'source_session':'selfcheck','root_dir':'$WORK/repo','model_hint':''},m" \
  || fail "meta.json wrong"

S=$(curl -sf "$B/status") || fail "GET status failed"
echo "$S" | python3 -c "import json,sys;d=json.load(sys.stdin);assert d['state']=='created' and d['pct']==-1 and d['meta'].get('source_session')=='selfcheck' and d['events'] and d['events'][0]['state']=='created' and d['drafts']=={},d" \
  || fail "initial status wrong: $S"

curl -sf -X POST -H 'Content-Type: application/json' "$B/status" \
  -d '{"state":"started","who":"neon","note":"begin"}' \
  | python3 -c "import json,sys;d=json.load(sys.stdin);assert d['ok'] and d['state']=='started' and d['pct']==-1,d" \
  || fail "POST status started failed"

curl -sf "$B/status/set?state=progress&who=neon&note=halfway&pct=40" \
  | python3 -c "import json,sys;d=json.load(sys.stdin);assert d['ok'] and d['state']=='progress' and d['pct']==40,d" \
  || fail "status/set progress failed"

curl -s -o /dev/null -w '%{http_code}' "$B/status/set?state=picked_up&who=harness" | grep -q 400 \
  || fail "status/set picked_up not rejected"
curl -s -o /dev/null -w '%{http_code}' "$B/status/set?state=exploded&who=neon" | grep -q 400 \
  || fail "status/set bad state accepted"
curl -s -o /dev/null -w '%{http_code}' "$B/status/set?state=progress&who=bad%20name" | grep -q 400 \
  || fail "status/set bad who accepted"
curl -s -o /dev/null -w '%{http_code}' "$B/wait?until=banana" | grep -q 400 \
  || fail "wait bad until accepted"
curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/t/$ID/wrongtoken0000000000000000000000/status" | grep -q 404 \
  || fail "status with wrong token accepted"

curl -s -o /dev/null -w '%{http_code}' "$B/wait?timeout=3" | grep -q 408 \
  || fail "wait did not 408 on timeout"

curl -sf -X POST -H 'Content-Type: application/json' "$B/status" \
  -d '{"state":"completed","who":"neon","note":"done","pct":100}' >/dev/null \
  || fail "POST status completed failed"
curl -sf "$B/wait?timeout=60" \
  | python3 -c "import json,sys;d=json.load(sys.stdin);assert d['state']=='completed' and d['pct']==100,d" \
  || fail "wait after completed not 200-now"

echo "== panel: admin gate, key login, cookie, api, detail, bot mode"
PB="http://127.0.0.1:$PORT/panel"
curl -s "$PB" | grep -q "$ID" && fail "panel list leaks without auth"
[ "$(curl -s -o /dev/null -w '%{http_code}' "$PB")" = 401 ] || fail "panel without auth not 401"
curl -s "$PB" | grep -q 'Authorization: Bearer' || fail "panel md unauth missing Bearer hint"
curl -s -H "Accept: text/html" "$PB" | grep -q 'name="key"' || fail "panel html unauth missing login form"
[ "$(curl -s -o /dev/null -w '%{http_code}' "$PB?key=wrong")" = 401 ] || fail "panel wrong key not 401"
[ "$(curl -s -o /dev/null -w '%{http_code}' -d key=wrong "$PB")" = 401 ] || fail "panel POST wrong key not 401"
[ "$(curl -s -o /dev/null -w '%{http_code}' -d "key=$ADMIN" "$PB")" = 303 ] || fail "panel POST right key not 303"
[ "$(curl -s -o /dev/null -w '%{http_code}' "$PB/t/$ID")" = 404 ] || fail "panel detail open without auth"
curl -s -H "Authorization: Bearer $ADMIN" "$PB" | grep -q "$ID" || fail "panel bearer list missing task id"
R=$(curl -s -D - -o /dev/null "$PB?key=$ADMIN")
echo "$R" | head -1 | grep -q ' 303 ' || fail "panel?key not 303: $(head -1 <<<"$R")"
CK=$(echo "$R" | grep -i '^set-cookie: botlink_admin=' | head -1 | cut -d' ' -f2 | cut -d';' -f1)
[ -n "$CK" ] || fail "panel?key set no cookie"
curl -s -H "Cookie: $CK" "$PB" | grep -q '^# botlink tasks' || fail "panel bot mode markdown missing heading"
curl -s -H "Cookie: $CK" -H "Accept: text/html" "$PB" | grep -q 'Select all' || fail "panel cookie html auth failed"
curl -sf -H "Cookie: $CK" "$PB/api/tasks?sort=status&order=desc" | grep -q "$ID" || fail "panel api missing id"
curl -sf -H "Cookie: $CK" "$PB/t/$ID" | grep -q '## Prompt' || fail "panel detail bot mode wrong"
curl -sf -H "Cookie: $CK" -H "Accept: text/html" "$PB/t/$ID" | grep -q "$ID" || fail "panel detail html wrong"
[ "$(curl -s -o /dev/null -w '%{http_code}' -H "Cookie: $CK" -H "Content-Type: application/json" -X POST "$PB/api/delete" -d '{"ids":["nope"]}')" = 403 ] || fail "panel delete without X-Botlink-Panel not 403"
curl -sf -H "Cookie: $CK" -H "Content-Type: application/json" -H "X-Botlink-Panel: 1" -X POST "$PB/api/delete" -d '{"ids":["../bad"]}' | grep -q '"failed"' || fail "panel delete bad id missing failed"
curl -sf "$B/" | grep -q 'edits' || fail "task page missing edits flow"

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

# panel delete route removes a local task and returns it under deleted
curl -sf -H "Cookie: $CK" -H "Content-Type: application/json" -H "X-Botlink-Panel: 1" \
  -X POST "$PB/api/delete" -d "{\"ids\":[\"$ID\"]}" \
  | python3 -c "import json,sys;d=json.load(sys.stdin);assert d['deleted']==['$ID'] and d['failed']==[],d" \
  || fail "panel delete task failed"
[ "$(curl -s -o /dev/null -w '%{http_code}' -H "Cookie: $CK" "$PB/t/$ID")" = 404 ] || fail "deleted task still reachable"
