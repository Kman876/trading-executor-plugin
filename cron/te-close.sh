#!/bin/bash
# 08:10 EST weekdays: after the 07:55 flat bar. If a position is somehow still open, raise the kill switch (the live runner flattens on
# its next tick), wait for flat, then stop the runner. A STOP left behind blocks tomorrow's session until you run te.py resume.
. "$(dirname "$0")/lib.sh"
exec >>"$CRON_DIR/close-$TODAY.log" 2>&1
expired && exit 0
[ "$(cat "$STATE" 2>/dev/null)" = started ] || { log "no session was started today, nothing to close"; exit 0; }
log "== te-close"
position() { te status 2>&1 | sed -n 's/^PASS  position: //p'; }
P="$(position)"
if [ -z "$P" ]; then
  alert "cannot read the position after the session (bridge down?); a server-side stop is in place but verify by hand"
elif [ "$P" != none ] && [ "${TE_RR:-}" != legacy ]; then
  # 2026-11-17: an open position is meant to outlive the session (Limits.for_opus hold_to_exit); the broker-side stop and target end it.
  # Report it and leave both the position and the runner alone, so breakeven and the trail keep ratcheting.
  alert "position still open and being HELD past the session by design: $P; broker-side stop and target manage it, runner left running"
  log "hold-to-exit: nothing closed, runner not stopped"
  exit 0
elif [ "$P" != none ]; then
  alert "position still open after the 07:55 flat bar: $P; kill switch raised"
  run te stop
  echo "position-open $TODAY" > "$CRON_DIR/auto-stop"      # lets tomorrow's session auto-resume once the account is confirmed flat
  for _ in $(seq 1 "${TE_FLAT_POLLS:-14}"); do [ "$(position)" = none ] && { log "flat now"; break; }; sleep "${TE_FLAT_SLEEP:-30}"; done
  [ "$(position)" = none ] || alert "STILL NOT FLAT after 7 min: close it by hand in MT5 on the PS4"
else
  log "flat"
fi
P2="$(runner_pids)"
[ -n "$P2" ] && { log "stopping runner $P2"; run pkill -INT -f "$RUN_PAT"; }
log "close done"
