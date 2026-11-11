#!/bin/bash
# One-shot dated reminder: pushes ONE line to the user's own WhatsApp chat (same push() as alerts: notify file, daily cap, never sent in TE_DRY),
# records it in $CRON_DIR/reminders.log, then removes its own crontab line. Usage: te-remind.sh YYYY-MM-DD "text without % or quotes".
# Entries are tagged "# te-remind", NOT "# te-cron", so install_cron.sh --remove and the preflight entry count never touch them.
# It acts only on the named local date (a yearly cron line can never fire it again) and never touches the strategy, the ledger or the runner.
. "$(dirname "$0")/lib.sh"
DATE="${1:?usage: te-remind.sh YYYY-MM-DD text}"; MSG="${2:?usage: te-remind.sh YYYY-MM-DD text}"
[ "$(date +%F)" = "$DATE" ] || exit 0
log "REMIND $MSG" >> "$CRON_DIR/reminders.log"
TE_PUSH_MAX=999 push "REMINDER: $MSG" || true         # a dated reminder is rare and asked for: the daily alert cap must not swallow it
cur="$(crontab -l 2>/dev/null)" || exit 0
printf '%s\n' "$cur" | grep -vF "te-remind.sh $DATE \"$MSG\"" | crontab - 2>/dev/null || true   # only THIS reminder's line, not another one set for the same date
exit 0
