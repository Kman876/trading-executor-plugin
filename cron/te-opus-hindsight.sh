#!/bin/bash
# 08:35 EST weekdays: Opus hindsight replay for the PREVIOUS trading day (Dukascopy publishes a day late).
# Asks the real Opus model what it would have decided, using Dukascopy bars.
# Stored apart from real fills and shadow rows, fed into the memory graph.
. "$(dirname "$0")/lib.sh"
expired && exit 0
exec >>"$CRON_DIR/opus-hindsight-$TODAY.log" 2>&1
log "== opus-hindsight $TODAY"
timeout "${TE_HINDSIGHT_SECS:-300}" "$PY" -I "$PLUG/scripts/opus-hindsight.py"
rc=$?
log "exit $rc"
[ $rc -ne 0 ] && { mkdir -p "$TE_HOME/improve"; echo "$TODAY opus-hindsight: failed (exit $rc)" >> "$TE_HOME/improve/incidents.md"; }
exit 0
