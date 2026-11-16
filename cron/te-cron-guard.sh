#!/bin/bash
# Keeps the te-cron schedule alive. Run from a systemd user timer, NOT from cron: when the schedule
# expires it deletes itself, and then nothing inside crontab can ever put it back (this cost
# 2026-11-13 .. 2026-11-16). Rolls the window forward so a missed day never silently ends trading.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
TE_HOME="${TE_HOME:-$HOME/.trading-executor}"; CRON_DIR="$TE_HOME/cron"
LOG="$CRON_DIR/cron.log"; mkdir -p "$CRON_DIR"
WINDOW_DAYS="${TE_WINDOW_DAYS:-21}"              # how far ahead to (re)arm
MIN_DAYS="${TE_MIN_DAYS:-5}"                     # re-arm once the window is this close to the end

n=$(crontab -l 2>/dev/null | grep -c '# te-cron' || true)
exp="$(cat "$CRON_DIR/EXPIRES" 2>/dev/null || echo 1970-01-01)"
left=$(( ( $(date -d "$exp" +%s) - $(date +%s) ) / 86400 ))

if [ "$n" -ge 11 ] && [ "$left" -gt "$MIN_DAYS" ]; then exit 0; fi

until_new=$(date -d "+$WINDOW_DAYS days" +%F)
review_new=$(date -d "+$((WINDOW_DAYS - 1)) days" +%F)
bash "$DIR/install_cron.sh" --until "$until_new" --review "$review_new" >/dev/null
printf '%s cron-guard: re-armed schedule (had %s entries, expiry %s, %s days left) -> until %s\n' \
  "$(date '+%F %T')" "$n" "$exp" "$left" "$until_new" >>"$LOG"
