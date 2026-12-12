#!/bin/bash
# Shared helpers for the trading-executor cron jobs. Source it; do not run it.
# Times are LOCAL (America/Jamaica, EST, no DST). London 08:00-12:55 = 03:00-07:55 here while London is on GMT.
export PATH="$PATH:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
PLUG="${TE_PLUGIN:-$HOME/trading-executor-plugin}"
TE_HOME="${TE_HOME:-$HOME/.trading-executor}"; export TE_HOME
# policy memory max age for the trader (opus_trader.py default 48h, kept so the frozen prompt fingerprint holds): 72h so the Friday write still reaches the Monday 02:00 trade (~57-65h later)
export TE_POLICY_MAX_AGE_H="${TE_POLICY_MAX_AGE_H:-72}"
PY="${PY:-$HOME/trading-researcher/.venv/bin/python}"
TE_PY="${TE_PY:-$PLUG/scripts/te.py}"
WOLF="${WOLF_PLUGIN:-$HOME/wolf-plugin/scripts}"
CLAUDE_BIN="${CLAUDE_BIN:-claude}"
# cron has no login shell: put TE_MODEL=... in $TE_HOME/env to switch decider+operator. An env var already set wins over the file.
[ -z "${TE_MODEL:-}" ] && [ -r "$TE_HOME/env" ] && . "$TE_HOME/env"
MODEL="${TE_MODEL:-claude-fable-5-2}"; export TE_MODEL="$MODEL"   # exported so opus_trader.py in the runner uses the same one
# measured live spread: median 0.9 pips from 10021 London-window quote-log samples (Dukascopy raw 0.5 + 0.4 markup)
export TE_MARKUP_PIPS="${TE_MARKUP_PIPS:-0.4}"
CRON_DIR="$TE_HOME/cron"; DIGESTS="$TE_HOME/digests"; ALERTS="$CRON_DIR/ALERTS.txt"
TODAY="$(date +%F)"
mkdir -p "$CRON_DIR" "$DIGESTS"
EXPIRES="${TE_EXPIRES:-$(cat "$CRON_DIR/EXPIRES" 2>/dev/null || echo 2026-11-08)}"
STATE="$CRON_DIR/session-$TODAY.state"          # started | aborted
RUN_PAT="${RUN_PAT:-bin/python[0-9.]* [^ ]*scripts/te\.py run}"   # pgrep -f pattern for the runner; anchored to the interpreter so a shell whose text merely mentions it never matches. Overridable so tests can scope it to their own fake te.py and not see the machine's real runner.

log()   { printf '%s %s\n' "$(date '+%F %T')" "$*"; }
# push <text>: best-effort WhatsApp message to the user's OWN chat through the local bridge (127.0.0.1:8081). Off unless $TE_HOME/notify exists
# (WA_TO=<own jid>, optional WA_URL=). Never blocks or fails the caller. Not sent: TE_DRY=1, RESOLVED lines, the first "will retry" attempt of
# a session (the watchdog retries it before anyone could act), anything beyond TE_PUSH_MAX (default 5) a day.
push() {
  local msg="$1" f="$TE_HOME/notify" to url n body resp rc
  [ "${TE_DRY:-0}" = 1 ] && return 0
  [ -r "$f" ] || return 0
  case "$msg" in *"attempt 1, will retry"*|RESOLVED*) return 0 ;; esac
  to="$(sed -n 's/^WA_TO=//p' "$f" | head -1 | tr -d '\r ')"; url="$(sed -n 's/^WA_URL=//p' "$f" | head -1 | tr -d '\r ')"; : "${url:=http://127.0.0.1:8081/api/send}"   # CRLF/space-proof
  [ -n "$to" ] || return 0
  n=$(cat "$CRON_DIR/push-count-$TODAY" 2>/dev/null || echo 0); [ "$n" -lt "${TE_PUSH_MAX:-5}" ] || return 0
  echo $((n+1)) > "$CRON_DIR/push-count-$TODAY"
  # The old hardcoded 600 silently cut the 17:30 report mid-sentence (the verdict alone is ~480 chars), so the
  # Mode line and the revert/policy-memory safety flags fell off the end and the user never saw them. WhatsApp
  # accepts far longer bodies, so the limit is now configurable and a cut is made VISIBLE rather than silent:
  # a truncated safety message that LOOKS complete is worse than one that says it was cut.
  body="$("$PY" -c 'import json,sys
lim = int(sys.argv[3]); m = sys.argv[2]; tag = " ...[cut, see report file]"
if len(m) > lim: m = m[:max(0, lim - len(tag))].rstrip() + tag
print(json.dumps({"recipient": sys.argv[1], "message": m}))' "$to" "TE demo executor $(date +%H:%M) EST: $msg" "${TE_PUSH_CHARS:-3500}" 2>/dev/null)" || return 0
  resp="$(curl -s -m 8 -w ' http=%{http_code}' -X POST -H 'Content-Type: application/json' -d "$body" "$url" 2>&1)"; rc=$?
  printf '%s push rc=%s %s\n' "$(date '+%F %T')" "$rc" "$(printf '%s' "$resp" | tr -d '\n' | cut -c1-200)" >> "$CRON_DIR/push.log"   # a wrong recipient or dead bridge is visible here
  return 0
}
alert() { log "ALERT $*" | tee -a "$ALERTS"; push "$*" || true; }
expired() { [[ "$(date +%F)" > "$EXPIRES" ]]; }
# run <cmd...>: executes it, or only prints it when TE_DRY=1 (side-effecting steps only)
run()   { if [ "${TE_DRY:-0}" = 1 ]; then log "[dry] $*"; else "$@"; fi; }
te()    { "$PY" "$TE_PY" "$@"; }
runner_pids() { pgrep -f "$RUN_PAT" || true; }
stop_file() { [ -e "$TE_HOME/STOP" ]; }
# ensure_tunnel: the laptop->PS4 bridge tunnel must be up for anything that talks to MT5. Starts the self-restarting keeper if the local end is dead.
# Returns 0 once it answers, 1 if it never does. TE_SKIP_PS4=1 (tests) and TE_DRY=1 skip it.
ensure_tunnel() {
  [ "${TE_SKIP_PS4:-0}" = 1 ] && return 0
  bash "$PLUG/scripts/tunnel.sh" --check >/dev/null 2>&1 && return 0
  [ "${TE_DRY:-0}" = 1 ] && { log "[dry] start tunnel keeper"; return 0; }
  setsid nohup bash "$PLUG/scripts/tunnel.sh" >>"$CRON_DIR/tunnel.log" 2>&1 8>&- 9>&- &
  for _ in $(seq 1 "${TE_TUNNEL_WAIT:-20}"); do bash "$PLUG/scripts/tunnel.sh" --check >/dev/null 2>&1 && return 0; sleep 1; done
  return 1
}

# Read-only tools only. Opus never gets run/--orders/resume/stop, an editor, or wolf-up.
ALLOWED="Read Grep Glob Bash(tail:*) Bash(cat:*) Bash(ls:*) Bash(grep:*) Bash(date:*) Bash(wc:*)"
# opus <prompt>: headless Opus 5.5, read-only, 10 min cap. Prints its answer; prints OPUS_FAILED on error/timeout.
opus() {
  local out rc
  out="$(timeout 600 "$CLAUDE_BIN" -p "$1" --model "$MODEL" --no-session-persistence --allowedTools "$ALLOWED" < /dev/null 2>&1)"; rc=$?
  if [ $rc -ne 0 ] || [ -z "$out" ]; then echo "OPUS_FAILED rc=$rc"; return 1; fi
  printf '%s\n' "$out"
}
# Operator tools for the Opus agent: the same read-only set plus GUARDED actions. Start/restart go through start-runner.sh (it holds the guards),
# never `te.py run`. `te.py resume`, wolf-up, editors and any other Bash are absent, so unattended Opus cannot clear the kill switch,
# loosen a guardrail, or edit code. Anything not listed is auto-denied in headless mode.
TE_CMD="$PY $TE_PY"
OPS_ALLOWED="$ALLOWED Bash(bash $PLUG/cron/start-runner.sh:*) Bash(bash $PLUG/cron/mt5-restart.sh:*) Bash($TE_CMD status:*) Bash($TE_CMD report:*) Bash($TE_CMD stop:*) Bash(bash $PLUG/scripts/tunnel.sh --check:*) Bash(bash $WOLF/status.sh:*)"
# opus_ops <prompt>: headless Opus 5.5 as the session operator (guarded actions allowed), 15 min cap.
opus_ops() {
  local out rc
  out="$(timeout 900 "$CLAUDE_BIN" -p "$1" --model "$MODEL" --no-session-persistence --allowedTools "$OPS_ALLOWED" < /dev/null 2>&1)"; rc=$?
  if [ $rc -ne 0 ] || [ -z "$out" ]; then echo "OPUS_FAILED rc=$rc"; return 1; fi
  printf '%s\n' "$out"
}
# wolf_state: prints running Wolf container names. exit 0 = something running, 1 = nothing, 2 = PS4 unreachable. Always read-only.
wolf_state() (
  DRY_RUN=0; . "$WOLF/lib.sh"
  reachable || exit 2
  r="$(P <<'REMOTE'
docker ps --format '{{.Names}}' | grep -E '^(wolf|tvbox|Wolf|sysbox)' | tr '\n' ' '
REMOTE
)"
  printf '%s\n' "$r"; [ -n "${r// /}" ]
)
