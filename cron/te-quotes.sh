#!/bin/bash
# Starts the independent quote logger (`te.py quotes`: read-only, one row a minute to ~/.trading-executor/quotes-DATE.csv, never an order).
# Cron every 15 min Mon-Fri 02:00-07:45 local; idempotent: a flock means a second call while it is running does nothing, and if it died
# (dead bridge for 10 minutes, PS4 not ready at 02:10) the next call restarts it. Runs whether or not the runner is up and even with the STOP file
# present (it only reads), so a bad day still produces spread evidence. It stops itself at 13:00 UTC (08:00 local).
. "$(dirname "$0")/lib.sh"
expired && exit 0
if [ "${TE_ANYTIME:-0}" != 1 ]; then
  dow=$(date +%u); hm=$(date +%H%M)
  [ "$dow" -le 5 ] && [ "$hm" -ge 0210 ] && [ "$hm" -le 0745 ] || exit 0
fi
exec 8>"$CRON_DIR/quotes.start.lock"; flock -n 8 || exit 0
flock -n "$CRON_DIR/quotes.lock" true || exit 0                      # already running
sleep "${TE_QUOTES_DELAY:-20}"                                          # cron fires on the 5-minute boundary, the runner steps and orders at :03: connect 20 s later
ensure_tunnel || { log "quotes: tunnel to the PS4 bridge is down, will retry" >> "$CRON_DIR/quotes-run-$TODAY.log"; exit 0; }
run setsid nohup flock -n "$CRON_DIR/quotes.lock" timeout --signal=INT "${TE_QUOTES_SECS:-22000}s" "$PY" "$TE_PY" quotes --until "${TE_QUOTES_UNTIL:-13:00}" >>"$CRON_DIR/quotes-run-$TODAY.log" 2>&1 8>&- 9>&- &
exit 0
