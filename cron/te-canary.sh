#!/bin/bash
# 01:00 EST weekdays: early canary that checks every infrastructure layer 30 min before te-prep.
# Each layer is retried independently; if a retry succeeds the session proceeds as normal.
# On final failure the alert names the broken layer so the user knows exactly what to fix.
# Read-only except for the WAN failover and tunnel restart (both idempotent and safe to run early).
# Does NOT touch Wolf, MT5, te.py or the runner.
. "$(dirname "$0")/lib.sh"
exec 9>"$CRON_DIR/canary.lock"; flock -n 9 || { log "another canary running"; exit 0; }
exec >>"$CRON_DIR/canary-$TODAY.log" 2>&1
expired && exit 0
[ -n "$(runner_pids)" ] && { log "runner already running, canary not needed"; exit 0; }
log "== canary $TODAY"

RETRIES="${TE_CANARY_RETRIES:-3}"
WAIT="${TE_CANARY_WAIT:-20}"
BROKEN=""

# Layer 1: PS4 reachable over SSH (Tailscale)
layer_ssh() {
  (DRY_RUN=0; . "$WOLF/lib.sh"; reachable)
}
SSH_OK=0
for i in $(seq 1 "$RETRIES"); do
  if layer_ssh; then SSH_OK=1; break; fi
  log "ssh attempt $i/$RETRIES failed, waiting ${WAIT}s"
  sleep "$WAIT"
done
[ "$SSH_OK" = 1 ] && log "layer ssh: OK" || { log "layer ssh: FAILED after $RETRIES attempts"; BROKEN="${BROKEN}ssh "; }

# Layer 2: WAN (PS4 can reach the internet / broker)
WAN_OK=0
if [ "$SSH_OK" = 1 ]; then
  for i in $(seq 1 "$RETRIES"); do
    WAN="$(bash "${TE_WAN:-$PLUG/cron/te-wan.sh}" 2>&1 | tail -1)"
    case "$WAN" in WAN_ROUTER|WAN_TETHER) WAN_OK=1; break ;; esac
    log "wan attempt $i/$RETRIES: $WAN, waiting ${WAIT}s"
    sleep "$WAIT"
  done
  [ "$WAN_OK" = 1 ] && log "layer wan: OK ($WAN)" || { log "layer wan: FAILED after $RETRIES attempts ($WAN)"; BROKEN="${BROKEN}wan "; }
else
  log "layer wan: SKIPPED (ssh down)"; BROKEN="${BROKEN}wan(skipped) "
fi

# Layer 3: SSH tunnel to the MT5 bridge
TUNNEL_OK=0
if [ "$SSH_OK" = 1 ]; then
  for i in $(seq 1 "$RETRIES"); do
    if ensure_tunnel 2>/dev/null; then TUNNEL_OK=1; break; fi
    log "tunnel attempt $i/$RETRIES failed, waiting ${WAIT}s"
    sleep "$WAIT"
  done
  [ "$TUNNEL_OK" = 1 ] && log "layer tunnel: OK" || { log "layer tunnel: FAILED after $RETRIES attempts"; BROKEN="${BROKEN}tunnel "; }
else
  log "layer tunnel: SKIPPED (ssh down)"; BROKEN="${BROKEN}tunnel(skipped) "
fi

# Layer 4: stale locks / STOP files that would block te-prep
LOCK_OK=1
if [ -f "$CRON_DIR/session.lock" ]; then
  LOCK_AGE=$(( $(date +%s) - $(stat -c %Y "$CRON_DIR/session.lock" 2>/dev/null || echo 0) ))
  if [ "$LOCK_AGE" -gt 7200 ]; then
    log "stale session.lock (${LOCK_AGE}s old), removing"
    rm -f "$CRON_DIR/session.lock"
  else
    log "session.lock exists (${LOCK_AGE}s old), leaving it"
  fi
fi
if [ -f "$TE_HOME/STOP" ]; then
  LOCK_OK=0; log "STOP file present"; BROKEN="${BROKEN}stop-file "
fi

# verdict
if [ -z "$BROKEN" ]; then
  log "canary PASS: all layers OK"
else
  BROKEN="${BROKEN% }"
  log "canary FAIL: broken layers: $BROKEN"
  alert "CANARY 01:00 FAILED [$BROKEN]: fix before 01:30 prep. SSH=${SSH_OK} WAN=${WAN_OK} TUNNEL=${TUNNEL_OK}"
fi
