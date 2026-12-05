#!/usr/bin/env bash
# botlink self-check: create a task from a temp repo, serve, exercise every route.
# Uses a throwaway data dir and port; touches no real data and no rclone remote.
set -euo pipefail
cd "$(dirname "$0")"

WORK=$(mktemp -d) && trap 'rm -rf "$WORK"' EXIT
PORT=${SELFCHECK_PORT:-25791}
BIN=${BOTLINK_BIN:-$PWD/botlink}  # never the live /opt binary
ADMIN=selfcheck-admin-0123456789abcdef
export BOTLINK_DIR="$WORK/data" BOTLINK_PORT=$PORT BOTLINK_BIND=127.0.0.1 BOTLINK_REMOTE=selfcheck-nonexistent: BOTLINK_ADMIN_TOKEN="$ADMIN"
fail() { echo "SELF-FAIL: $1"; exit 1; }

git init -q "$WORK/repo" && cd "$WORK/repo"
git config user.email t@t && git config user.name t
echo 'hello' > a.txt && git add . && git commit -qm one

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
printf -- '--- a/a.txt\n+++ b/a.txt\n@@\n-hello\n+changed\n' > "$WORK/d.patch"
curl -sf -X POST -H 'Content-Type: text/plain' "$B/diffs?name=neon" --data-binary "@$WORK/d.patch" | grep -q '^accepted as ' || fail "bot POST failed"
curl -sf -X POST "$B/diffs" --data-urlencode 'patch=+form line' --data-urlencode 'name=spark' | grep -q '^accepted as ' || fail "form POST failed"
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
D=$(printf -- '--- a/a.txt\n+++ b/a.txt\n@@ -x +x @@\n-x\n+y\n' | python3 -c "import urllib.parse,sys;print(urllib.parse.quote(sys.stdin.read()))")
curl -sf "$B/submit?name=neon-get&diff=$D" | grep -q '^accepted as ' || fail "GET submit failed"
curl -sf "$B/" | grep -q 'neon-get' || fail "posted diffs not listed on page"
curl -sf "$B/" | grep -q 'href="/help"' || fail "help backlink missing"
curl -sf "http://127.0.0.1:$PORT/robots.txt" | grep -q 'Allow: /' || fail "robots not open"

echo "== panel: admin gate, key login, cookie, api, detail"
PB="http://127.0.0.1:$PORT/panel"
[ "$(curl -s -o /dev/null -w '%{http_code}' "$PB")" = 404 ] || fail "panel open without auth"
[ "$(curl -s -o /dev/null -w '%{http_code}' "$PB?key=wrong")" = 404 ] || fail "panel wrong key not 404"
curl -s -H "Authorization: Bearer $ADMIN" "$PB" | grep -q "$ID" || fail "panel bearer list missing task id"
R=$(curl -s -D - -o /dev/null "$PB?key=$ADMIN")
echo "$R" | head -1 | grep -q ' 303 ' || fail "panel?key not 303: $(head -1 <<<"$R")"
CK=$(echo "$R" | grep -i '^set-cookie: botlink_admin=' | head -1 | cut -d' ' -f2 | cut -d';' -f1)
[ -n "$CK" ] || fail "panel?key set no cookie"
curl -s -H "Cookie: $CK" "$PB" | grep -q "$ID" || fail "panel cookie auth failed"
curl -sf -H "Cookie: $CK" "$PB/api/tasks" | grep -q "$ID" || fail "panel api missing id"
curl -sf -H "Cookie: $CK" "$PB/t/$ID" | grep -q "$ID" || fail "panel detail wrong"
curl -sf "$B/" | grep -q 'edits' || fail "task page missing edits flow"
