#!/bin/sh
# botlink-keys status | show | enable|disable access|admin|both
set -eu
ENV=${BOTLINK_ENV:-/opt/botlink/botlink.env}
MENV=${BOTLINK_MCP_ENV:-/opt/botlink-mcp/botlink-mcp.env}
SYSTEMCTL=${SYSTEMCTL:-systemctl}

get() { sed -n "s/^$2=//p" "$1" | tail -1; }
put() { # file name value; rewrites in place so owner and mode stay
  new=$( { grep -v "^$2=" "$1" || true; echo "$2=$3"; } ); printf '%s\n' "$new" >"$1"; }
ensure_keys() {
  [ -n "$(get "$MENV" BOTLINK_MCP_BEARER_TOKEN)" ] || put "$MENV" BOTLINK_MCP_BEARER_TOKEN "$(openssl rand -hex 16)"
  a=$(get "$ENV" BOTLINK_ADMIN_TOKEN); [ -n "$a" ] || a=$(openssl rand -hex 16)
  put "$ENV" BOTLINK_ADMIN_TOKEN "$a"; put "$MENV" BOTLINK_ADMIN_TOKEN "$a"
}
state() { [ "$(get "$1" "$2")" = on ] && echo enabled || echo disabled; }
status() { echo "access key: $(state "$MENV" BOTLINK_MCP_AUTH)"; echo "admin key:  $(state "$ENV" BOTLINK_ADMIN_AUTH)"; }

case "${1:-status}" in
  status) status ;;
  show) ensure_keys; status
    echo "access key: $(get "$MENV" BOTLINK_MCP_BEARER_TOKEN)"; echo "admin key:  $(get "$ENV" BOTLINK_ADMIN_TOKEN)" ;;
  enable|disable)
    v=off; [ "$1" = enable ] && v=on
    case "${2:-}" in access|admin|both) ;; *) echo "usage: $0 $1 access|admin|both" >&2; exit 2 ;; esac
    ensure_keys
    [ "$2" = admin ] || put "$MENV" BOTLINK_MCP_AUTH "$v"
    [ "$2" = access ] || put "$ENV" BOTLINK_ADMIN_AUTH "$v"
    $SYSTEMCTL restart botlink botlink-mcp
    status ;;
  *) echo "usage: $0 status | show | enable|disable access|admin|both" >&2; exit 2 ;;
esac
