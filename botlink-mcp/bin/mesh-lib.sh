#!/bin/sh
# mesh-lib.sh — shared plumbing for harness hooks and pollers.
# NO poke text is ever interpolated into hook output (review finding): JSON is
# emitted only via jq -n --arg, and only sender names + counts travel here.
# All curls are bounded: --connect-timeout 3 --max-time <wait+10> (no half-open
# sockets on sleeping laptops, no SYN stalls on hub outages).

mesh_env() {
  # BOTLINK_MESH_URL     e.g. https://botlink.bitrails.dev  (no path)
  # BOTLINK_MESH_PATH    e.g. /mesh (must match the hub's configured path)
  # BOTLINK_MESH_AGENT   agent name
  # BOTLINK_MESH_TOKEN   32-hex token, OR BOTLINK_MESH_TOKEN_FILE (0600)
  : "${BOTLINK_MESH_PATH:=/mesh}"
  if [ -z "${BOTLINK_MESH_TOKEN:-}" ] && [ -n "${BOTLINK_MESH_TOKEN_FILE:-}" ] && [ -r "$BOTLINK_MESH_TOKEN_FILE" ]; then
    BOTLINK_MESH_TOKEN="$(tr -d '[:space:]' < "$BOTLINK_MESH_TOKEN_FILE")"
  fi
  [ -n "${BOTLINK_MESH_URL:-}" ] || { echo "mesh: BOTLINK_MESH_URL not set" >&2; return 1; }
  [ -n "${BOTLINK_MESH_TOKEN:-}" ] || { echo "mesh: BOTLINK_MESH_TOKEN(_FILE) not set" >&2; return 1; }
  [ -n "${BOTLINK_MESH_AGENT:-}" ] || { echo "mesh: BOTLINK_MESH_AGENT not set" >&2; return 1; }
  return 0
}

mesh_state_file() {
  printf '%s\n' "${MESH_STATE_DIR:-${TMPDIR:-/tmp}}/mesh-cursor-${BOTLINK_MESH_AGENT}"
}

# mesh_poll <after> <wait_s>  -> JSON on stdout; empty pokes array on timeout
mesh_poll() {
  _after="$1"; _wait="$2"
  _max=$(( _wait + 10 ))
  curl -fsS --connect-timeout 3 --max-time "$_max" -H "Authorization: Bearer $BOTLINK_MESH_TOKEN" \
    "$BOTLINK_MESH_URL$BOTLINK_MESH_PATH/poll?agent=$BOTLINK_MESH_AGENT&after=$_after&wait_s=$_wait" 2>/dev/null
}

# mesh_unread_count <json>  -> number of pokes in a poll response (jq, no eval)
mesh_unread_count() {
  printf '%s' "$1" | jq -r '(.pokes | length) // 0' 2>/dev/null || printf '0'
}

# mesh_senders <json> -> comma-joined sender names (display only)
mesh_senders() {
  printf '%s' "$1" | jq -r '[.pokes[].sender] | unique | join(", ")' 2>/dev/null || printf 'unknown'
}

# mesh_cursor_max <json> -> highest seq in response
mesh_cursor_max() {
  printf '%s' "$1" | jq -r '([.pokes[].seq] | max) // 0' 2>/dev/null || printf '0'
}
