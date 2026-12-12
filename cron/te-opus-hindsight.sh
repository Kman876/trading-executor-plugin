#!/bin/bash
# 08:35 EST weekdays: Opus hindsight replay for today's session.
# Asks the real Opus model what it would have decided, using Dukascopy bars.
# Stored apart from real fills and shadow rows, fed into the memory graph.
. "$(dirname "$0")/lib.sh"
expired && exit 0
exec >>"$CRON_DIR/opus-hindsight-$TODAY.log" 2>&1
log "== opus-hindsight $TODAY"
timeout "${TE_HINDSIGHT_SECS:-300}" "$PY" -I "$PLUG/scripts/opus-hindsight.py" "$TODAY"
rc=$?
log "exit $rc"
[ $rc -ne 0 ] && inc "opus-hindsight failed for $TODAY (exit $rc)"
exit 0
