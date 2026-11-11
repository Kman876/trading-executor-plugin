#!/bin/bash
# Writes the hindsight shadow signal log (`te.py shadow --days 2`: READ-ONLY, never an order; one row per entry-window bar to shadow-DATE.csv).
# Cron: 08:25 local on weekdays (after te-close 08:10) plus 12:05 and 16:05 as retries (the PS4 may have been busy or Wolf may have been up; the bars it
# needs stay in the broker's history for ~2.4 days and the file is rewritten from scratch each time, so a retry never duplicates anything).
. "$(dirname "$0")/lib.sh"
expired && exit 0
exec 8>"$CRON_DIR/shadow.lock"; flock -n 8 || exit 0
L="$CRON_DIR/shadow-run-$TODAY.log"
ensure_tunnel || { log "shadow: tunnel to the PS4 bridge is down, will retry at the next slot" >> "$L"; exit 0; }
{ log "== te.py shadow --days ${TE_SHADOW_DAYS:-2}"; timeout "${TE_SHADOW_SECS:-600}" "$PY" "$TE_PY" shadow --days "${TE_SHADOW_DAYS:-2}"; log "exit $?"; } >> "$L" 2>&1
exit 0
