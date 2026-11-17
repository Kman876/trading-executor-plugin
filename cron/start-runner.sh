#!/bin/bash
# The ONLY way a runner gets started (cron shell and Opus 5.5 both call this). The guards live here, not in the caller:
# refuses on expiry, STOP file, status != 0, no demo-verified account, outside 02:00-07:50 local on a weekday, or >3 starts today.
# Prints one line: STARTED | RUNNING | REFUSED <why> | FAILED <why>. Exit 0 for STARTED/RUNNING.
. "$(dirname "$0")/lib.sh"
exec 8>"$CRON_DIR/start.lock"; flock -n 8 || { echo "REFUSED another start is in progress"; exit 1; }
refuse() { log "start-runner REFUSED $*" >> "$CRON_DIR/start-runner.log"; echo "REFUSED $*"; exit 1; }
expired && refuse "schedule expired ($EXPIRES)"
stop_file && refuse "kill switch (STOP file) is on; only the user clears it with te.py resume"
[ -n "$(runner_pids)" ] && { echo RUNNING; exit 0; }
if [ "${TE_ANYTIME:-0}" != 1 ]; then
  dow=$(date +%u); hm=$(date +%H%M)
  [ "$dow" -le 5 ] && [ "$hm" -ge 0200 ] && [ "$hm" -le 0750 ] || refuse "outside the London session window (weekdays 02:00-07:50 local)"
fi
N=$(cat "$CRON_DIR/starts-$TODAY" 2>/dev/null || echo 0); [ "$N" -lt "${TE_MAX_STARTS:-3}" ] || refuse "already started $N times today"
ensure_tunnel || refuse "tunnel to the PS4 bridge is down and could not be restarted"
ST="$(te status 2>&1)"; src=$?
[ $src -eq 0 ] || refuse "te.py status exit $src (2 bridge unreachable, 3 not an allowed demo account, 1 failed check)"
printf '%s\n' "$ST" | grep -q '^PASS  demo account verified' || refuse "status did not verify a demo account"
echo $((N+1)) > "$CRON_DIR/starts-$TODAY"
# run until 08:30 local, no longer than 400 min (a 02:05 start must still reach the 07:55 flat bar).
# With the 2026-11-17 hold-to-exit rails a position can outlive the session, and the breakeven/trail need a live runner, so the
# cap runs to 08:30 TOMORROW instead (te-close still stops the runner at 08:10 whenever the account is flat).
if [ "${TE_RR:-}" = legacy ]; then
  SECS=$(( $(date -d "08:30" +%s) - $(date +%s) )); [ "$SECS" -gt 24000 ] && SECS=24000
else
  SECS=$(( $(date -d "tomorrow 08:30" +%s) - $(date +%s) )); [ "$SECS" -gt 115200 ] && SECS=115200
fi
[ "$SECS" -gt 60 ] || SECS=60
log "exec: te.py run --orders (timeout ${SECS}s, start #$((N+1)) today)" >> "$CRON_DIR/start-runner.log"
run setsid nohup flock -n "$CRON_DIR/runner.lock" timeout --signal=INT "${SECS}s" "$PY" "$TE_PY" run --orders >>"$CRON_DIR/run-$TODAY.log" 2>&1 8>&- 9>&- &
sleep 5
if [ "${TE_DRY:-0}" = 1 ] || [ -n "$(runner_pids)" ]; then echo started > "$STATE"; echo STARTED; else echo "FAILED runner exited right away (tail run-$TODAY.log)"; exit 1; fi
