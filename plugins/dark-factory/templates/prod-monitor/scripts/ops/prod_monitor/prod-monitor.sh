#!/usr/bin/env bash
# Prod monitoring loop (factory module prod-monitor):
# watchdog (cron, no model) → monitor (Claude Agent SDK) → monitor channel → On-call → group and developer.
# Runs from a copy in $PM_HOME, not from the repo checkout: switching branches does not break the loop.
#
#   prod-monitor.sh install   code copy, venv (uv), channel dependencies (bun), channel secret, mcp.json, desk.env, cron line
#   prod-monitor.sh up        config.env check + install + restart of the On-call agent with the monitor channel (group ~1 min without it)
#   prod-monitor.sh status    what works and what does not
#   prod-monitor.sh cron      the crontab lines install writes (WATCHDOG_EVERY_S), nothing changed
#   prod-monitor.sh test      test event all the way to the group (the On-call agent posts it as is)
#   prod-monitor.sh run       one monitor pass now (~40 s, uses the subscription)
#   prod-monitor.sh down      remove from cron (the On-call agent and the channel stay)
#
# Subscription token: `setup-token.sh` → CLAUDE_CODE_OAUTH_TOKEN=… in $PM_TOKEN_ENV (0600, outside the repo).
# No file — the monitor runs on the current Claude Code login. The script never reads or prints the value.
# Channel secret: $PM_STATE/channel.token (0600), generated once; server.ts gets it via mcp.json (0600),
# deliver.py reads the file. Neither value is printed.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# From the repo checkout — its root; from the installed copy — the path remembered at install.
REPO="$(git -C "$SRC" rev-parse --show-toplevel 2>/dev/null || cat "$SRC/.repo_path")"
PM_ROOT="${PM_ROOT:-$HOME/<pfx>-monitor}"
PM_HOME="$PM_ROOT/prod_monitor"
PM_VENV="${PM_VENV:-$PM_ROOT/.venv-prod-monitor}"
PM_STATE="${PROD_MONITOR_STATE:-$PM_ROOT/state/prod_monitor}"
PM_CONFIG="${PROD_MONITOR_CONFIG:-$HOME/.config/<project>}"
PM_TOKEN_ENV="$PM_CONFIG/monitor.env"
PM_ACCESS_ENV="$PM_CONFIG/prod-watch.env"
# Channel port: one per project on the machine (8790, 8791, …) — otherwise two channels will not start.
MONITOR_CHANNEL_PORT="${MONITOR_CHANNEL_PORT:-<channel port>}"
BUN="${BUN_BIN:-$HOME/.bun/bin}/bun"
CHANNEL_URL="http://127.0.0.1:$MONITOR_CHANNEL_PORT"
PM_CHANNEL_TOKEN="$PM_STATE/channel.token"
CRON_TAG="# prod-monitor $PM_ROOT"
# How often the watchdog runs, in seconds: 60 (one cron line), or 30, 20, 15, 10 — one line per offset with a
# `sleep` in front; flock keeps two passes from overlapping. Shorter = an incident reaches the monitor sooner.
WATCHDOG_EVERY_S="${WATCHDOG_EVERY_S:-60}"
DESK="$REPO/scripts/feedback-desk.sh"
DESK_CONFIG="$REPO/.claude/feedback-desk/config.env"

# The crontab without our line. Only "no crontab for <user>" counts as an empty crontab; any other failure of
# `crontab -l` (permissions, a broken cron daemon) fails here, so nothing is written over the owner's crontab.
cron_without_ours() {
  local out rc=0
  out="$(crontab -l 2>&1)" || rc=$?
  if [ "$rc" -ne 0 ]; then
    case "$out" in
      *"no crontab for"*) return 0 ;;
      *) say "crontab -l failed, crontab left as it is: $out" >&2; return 1 ;;
    esac
  fi
  printf '%s\n' "$out" | grep -vF "$CRON_TAG" || true
}

say() { echo "prod-monitor: $*"; }
mark() { if eval "$2"; then echo "  ✓ $1"; else echo "  ✗ $1"; fi; }

cron_line() {
  case "$WATCHDOG_EVERY_S" in
    60|30|20|15|10) ;;
    *) say "WATCHDOG_EVERY_S=$WATCHDOG_EVERY_S: use 60, 30, 20, 15 or 10" >&2; return 1 ;;
  esac
  local off pre
  for ((off = 0; off < 60; off += WATCHDOG_EVERY_S)); do
    pre=""; [ "$off" -eq 0 ] || pre="sleep $off; "
    echo "* * * * * ${pre}PATH=/usr/local/bin:/usr/bin:/bin flock -n $PM_STATE/watchdog.lock env -C $PM_ROOT PM_ROOT=$PM_ROOT PROD_MONITOR_STATE=$PM_STATE PROD_MONITOR_CONFIG=$PM_CONFIG $PM_VENV/bin/python -m prod_monitor.watchdog >> $PM_STATE/watchdog.log 2>&1 $CRON_TAG"
  done
}

install() {
  local lines
  lines="$(cron_line)" || exit 1  # a bad WATCHDOG_EVERY_S stops here, before anything is written
  # Only the code of project.py is searched: its comments name the paths as `~/.config/<project>` for documentation,
  # and they stay so in a filled-in file. (A here-string, not a pipe: grep -q exits early and pipefail would read the
  # writer's SIGPIPE as "not found".)
  local code
  code="$(sed -e 's/^[[:space:]]*#.*//' -e 's/[[:space:]]#[[:space:]].*//' "$SRC/project.py")"
  if grep -qF -e '<project>' -e '<pfx>' -e '<abs path' -e '<https://' <<< "$code" ||
      case "$PM_ROOT$PM_CONFIG$MONITOR_CHANNEL_PORT" in *'<'*) true ;; *) false ;; esac; then
    say "placeholders <…> remain in project.py or the prod-monitor.sh header — fill them in (MANIFEST §Setup)"; exit 1
  fi
  # A project with its own snapshot source (`def snapshot(` in project.py) reads no database: no access file needed.
  grep -q '^def snapshot(' "$SRC/project.py" || [ -f "$PM_ACCESS_ENV" ] ||
    { say "no prod DB access: $PM_ACCESS_ENV (PROD_RO_DATABASE_URL, read-only role)"; exit 1; }
  [ -x "$BUN" ] || { say "no Bun ($BUN): install it from https://bun.sh/docs/installation (a release zip checked against its SHASUMS256.txt, or your package manager)"; exit 1; }
  [ -f "$DESK_CONFIG" ] || { say "no On-call agent ($DESK_CONFIG) — set up the feedback-desk module first"; exit 1; }
  mkdir -p "$PM_HOME" "$PM_STATE"
  rsync -a --delete --exclude node_modules --exclude mcp.json --exclude desk.env --exclude .repo_path \
    --exclude __pycache__ --exclude 'test_*.py' "$SRC/" "$PM_HOME/"
  echo "$REPO" > "$PM_HOME/.repo_path"
  [ -x "$PM_VENV/bin/python" ] || uv venv -q -p 3.12 "$PM_VENV"
  uv pip install -q -p "$PM_VENV/bin/python" -r "$PM_HOME/requirements.txt"
  # exactly the versions in bun.lock: a dependency bump never reaches the channel without a reviewed lockfile
  env -C "$PM_HOME/channel" "$BUN" install --frozen-lockfile --no-summary >/dev/null
  if [ ! -s "$PM_CHANNEL_TOKEN" ]; then
    (umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > "$PM_CHANNEL_TOKEN")
  fi
  chmod 600 "$PM_CHANNEL_TOKEN"
  # The On-call config is the source of truth for the group, the plugin directory and the development session.
  (
    set +u
    # shellcheck disable=SC1090
    . "$DESK_CONFIG"
    umask 077
    printf 'DESK_GROUP_ID=%s\nDESK_STATE_DIR=%s\nDESK_DEV_SESSION=%s\nMONITOR_CHANNEL_PORT=%s\n' \
      "$DESK_GROUP_ID" "$DESK_STATE_DIR" "$DESK_DEV_SESSION" "$MONITOR_CHANNEL_PORT" > "$PM_HOME/desk.env"
    python3 - "$PM_HOME/channel/mcp.json" "$BUN" "$PM_HOME/channel/server.ts" "$MONITOR_CHANNEL_PORT" \
      "$(basename "$REPO")" "$DESK_DEV_SESSION" "$PM_CHANNEL_TOKEN" <<'PY'
import json, os, sys
path, bun, server, port, project, dev, token_file = sys.argv[1:]
token = open(token_file).read().strip()
env = {"MONITOR_CHANNEL_PORT": port, "MONITOR_PROJECT": project, "DESK_DEV_SESSION": dev,
       "MONITOR_CHANNEL_TOKEN": token}
fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump({"mcpServers": {"monitor": {"command": bun, "args": [server], "env": env}}}, f)
os.chmod(path + ".tmp", 0o600)
os.replace(path + ".tmp", path)
PY
  )
  rest="$(cron_without_ours)" || exit 1
  { [ -z "$rest" ] || printf '%s\n' "$rest"; printf '%s\n' "$lines"; } | crontab -
  say "installed in $PM_HOME, watchdog in cron every ${WATCHDOG_EVERY_S}s; channel $CHANNEL_URL"
  [ -f "$PM_TOKEN_ENV" ] || say "no $PM_TOKEN_ENV — the monitor will run on the current Claude Code login (it expires; better run setup-token.sh)"
}

# The On-call loads the channel from config.env at every start: this restart, a revive after a crash, a reboot.
# `up` starts it the same way and passes nothing of its own, so a channel that works after `up` works after a revive.
loads_channel() { ( set +u; . "$DESK_CONFIG"; [ "${DESK_MONITOR_MCP:-}" = "$PM_HOME/channel/mcp.json" ] ); }
accepts_channel() { ( set +u; . "$DESK_CONFIG"; [ "${DESK_ACCEPT_DEV_CHANNEL:-0}" = 1 ] ); }

up() {
  loads_channel || { say "$DESK_CONFIG does not load this channel: set DESK_MONITOR_MCP=\"\${DESK_MONITOR_MCP:-$PM_HOME/channel/mcp.json}\" there, then up again" >&2; exit 1; }
  accepts_channel || { say "$DESK_CONFIG: DESK_ACCEPT_DEV_CHANNEL is not 1 — the On-call would start without the channel; set it on the owner's yes (skill prod-monitor), then up again" >&2; exit 1; }
  install
  "$DESK" restart
  for _ in $(seq 1 30); do curl -sf -m 2 "$CHANNEL_URL/health" >/dev/null && break; sleep 1; done
  status
}

status() {
  echo "prod-monitor:"
  mark "code in $PM_HOME" "[ -f $PM_HOME/watchdog.py ]"
  mark "venv with SDK" "$PM_VENV/bin/python -c 'import claude_agent_sdk' 2>/dev/null"
  mark "subscription token ($PM_TOKEN_ENV)" "[ -f $PM_TOKEN_ENV ]"
  # a line commented out (by hand, or by a pause) is in the crontab but runs nothing
  mark "watchdog in cron" "crontab -l 2>/dev/null | grep -v '^[[:space:]]*#' | grep -qF '$CRON_TAG'"
  mark "On-call agent alive" "$DESK status >/dev/null 2>&1"
  mark "owner accepted the monitor development channel (DESK_ACCEPT_DEV_CHANNEL=1)" accepts_channel
  mark "channel secret ($PM_CHANNEL_TOKEN, 0600)" "[ \"\$(stat -c %a $PM_CHANNEL_TOKEN 2>/dev/null)\" = 600 ]"
  mark "monitor channel listening on $CHANNEL_URL" "curl -sf -m 2 $CHANNEL_URL/health >/dev/null"
  # A config edited after `up` drops the channel at the next start of the On-call, whatever runs it.
  mark "On-call config.env loads this channel at every start (DESK_MONITOR_MCP=$PM_HOME/channel/mcp.json)" loads_channel
  if [ -f "$PM_STATE/watchdog.log" ]; then
    # Where the last event went: channel — the On-call got it; direct — straight to the group, the session did not
    # see it; dropped/failed — nobody did. The time is the watchdog entry that started that run.
    awk '/^[0-9]{4}-[0-9][0-9]-[0-9][0-9]T/ {at=$1} /^delivery: / {to=$2; when=at} END {if (to) print "  last delivery: " to " at " when}' \
      "$PM_STATE/watchdog.log" 2>/dev/null || true
    # grep finds nothing in a log of a broken watchdog; that must not end the status under pipefail
    entries="$(grep -E "quiet|wake|fallback" "$PM_STATE/watchdog.log" | tail -3 | sed 's/^/    /')" || entries=""
    if [ -n "$entries" ]; then echo "  latest watchdog entries:"; echo "$entries"
    else echo "  ✗ watchdog.log has no quiet/wake/fallback entry — the watchdog has not run, or fails (see $PM_STATE/watchdog.log)"; fi
  else
    echo "  ✗ no $PM_STATE/watchdog.log yet — the watchdog has not run"
  fi
  project_checks
}

# The project's own checks: status.d/<name>.sh next to this script, so a project adds lines to `status` without
# forking it and still takes the canon's script on upgrade. Each prints `✓ <text>` / `✗ <text>` lines; a check that
# exits non-zero with no ✗ line, or runs past 20 s, is a ✗ too. They print last, under their own header, so
# fleet.py tells them from the watchdog and the channel.
project_checks() {
  local check name out rc
  for check in "$SRC"/status.d/*.sh; do
    [ -f "$check" ] || continue
    name="$(basename "$check" .sh)"
    rc=0
    out="$(PM_ROOT="$PM_ROOT" PM_HOME="$PM_HOME" PM_STATE="$PM_STATE" PM_CONFIG="$PM_CONFIG" REPO="$REPO" \
      timeout 20 bash "$check" 2>&1)" || rc=$?
    echo "  project check $name:"
    [ -n "$out" ] && printf '%s\n' "$out" | sed 's/^[[:space:]]*/    /'
    if [ "$rc" -ne 0 ] && ! printf '%s\n' "$out" | grep -q "✗"; then
      echo "    ✗ exited $rc"
    fi
  done
}

py() { env -C "$PM_ROOT" PM_ROOT="$PM_ROOT" PROD_MONITOR_STATE="$PM_STATE" PROD_MONITOR_CONFIG="$PM_CONFIG" "$PM_VENV/bin/python" -m "$@"; }

case "${1:-status}" in
  install) install ;;
  up) up ;;
  status) status ;;
  cron) cron_line ;;
  test) py prod_monitor.monitor --test-delivery ;;
  run) py prod_monitor.monitor ;;
  down) rest="$(cron_without_ours)" || exit 1
        printf '%s\n' "$rest" | crontab -; say "watchdog removed from cron" ;;
  *) echo "usage: $0 install|up|status|cron|test|run|down" >&2; exit 2 ;;
esac
