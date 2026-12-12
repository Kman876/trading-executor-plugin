#!/bin/bash
# 08:30 EST weekdays (after te-shadow 08:25): ensure today has a learning-data.jsonl row.
# If none exists, writes a minimal one from fills and shadow data so the scorer always
# has the day's mechanical data, even if the nightly improver fails.
# The improver can overwrite it with a richer version; this is a safety net.
. "$(dirname "$0")/lib.sh"
expired && exit 0
exec >>"$CRON_DIR/ensure-row-$TODAY.log" 2>&1
log "== ensure-row $TODAY"
timeout 120 "$PY" -I "$PLUG/scripts/ensure-row.py" "$TODAY"
log "exit $?"
