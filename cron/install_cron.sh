#!/bin/bash
# Installs the trading-executor schedule into the USER crontab. Idempotent; only touches lines tagged "# te-cron".
#   bash install_cron.sh [--until YYYY-MM-DD] [--review YYYY-MM-DD]   install / refresh (defaults: until 2026-11-08, review 2026-11-07)
#   bash install_cron.sh --remove                                     remove every te-cron entry
# Local time = America/Jamaica (EST, no DST). London 08:00-12:55 = 03:00-07:55 while London is on GMT (until 2027-03-28).
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
TE_HOME="${TE_HOME:-$HOME/.trading-executor}"; CRON_DIR="$TE_HOME/cron"
TAG="# te-cron"
# No default expiry: a stale hardcoded date silently REWINDS $CRON_DIR/EXPIRES on a bare re-install, and every
# cron job starts with `expired && exit 0`, so a convenience default can disable the whole system without a word.
# Re-installing keeps the current expiry unless --until says otherwise.
UNTIL="$(cat "$CRON_DIR/EXPIRES" 2>/dev/null)"; REVIEW=""; REMOVE=0
while [ $# -gt 0 ]; do case "$1" in
  --remove) REMOVE=1 ;; --until) UNTIL="$2"; shift ;; --review) REVIEW="$2"; shift ;;
  *) echo "unknown arg $1" >&2; exit 2 ;; esac; shift; done
current="$(crontab -l 2>/dev/null | grep -v "$TAG" || true)"
if [ $REMOVE = 1 ]; then printf '%s\n' "$current" | sed '/./,$!d' | crontab -; echo "removed all te-cron entries"; exit 0; fi
[ -n "$UNTIL" ] || { echo "no expiry: pass --until YYYY-MM-DD (no EXPIRES file to keep)" >&2; exit 2; }
[ -n "$REVIEW" ] || REVIEW="$(date -d "$UNTIL + 14 days" +%F)"
date -d "$UNTIL" >/dev/null; date -d "$REVIEW" >/dev/null
mkdir -p "$CRON_DIR"; echo "$UNTIL" > "$CRON_DIR/EXPIRES"
job() { echo "$1 /bin/bash $DIR/$2 >>$CRON_DIR/cron.log 2>&1 $TAG"; }
{
  [ -n "$current" ] && printf '%s\n' "$current"
  job "0 1 * * 1-5"      te-canary.sh      # 01:00 canary: check ssh/wan/tunnel 30 min before prep, retry each layer, alert on failure
  job "30 1 * * 1-5"     te-prep.sh        # pre-flight an hour before the session: Wolf down, MT5 up, preflight + status; alerts on failure, never starts the runner
  job "45 1 * * 1-5"     te-prep.sh        # second pre-trade check 15 min before the session (idempotent; exits if a runner is up)
  job "0 2 * * 1-5"      te-session.sh
  job "*/15 2-7 * * 1-5" te-watchdog.sh
  job "*/5 22-23 * * 0-4" te-heartbeat.sh   # Sun-Thu evening: PS4 reachability the night before a trading day
  job "*/5 0-7 * * 1-5"  te-heartbeat.sh   # Mon-Fri overnight and through the London window
  job "*/15 2-7 * * 1-5" te-quotes.sh      # independent read-only quote logger (idempotent starter)
  job "10 8 * * 1-5"     te-close.sh
  job "25 8 * * 1-5"     te-shadow.sh      # hindsight shadow signal log, read-only
  job "5 12,16 * * 1-5"  te-shadow.sh      # retries (idempotent: the day file is rewritten)
  job "30 8 * * 1-5"     te-ensure-row.sh  # safety net: minimal learning-data row from fills+shadow; the improver enriches it
  job "35 8 * * 1-5"     te-opus-hindsight.sh  # Opus hindsight replay: what would Opus have decided the previous trading day? (Dukascopy bars, no bridge needed)
  job "0 9,13 * * 1-5"   te-bars.sh        # Dukascopy bar cache for the baseline comparison (feed is a day late; 13:00 retries). Without this `te.py advantage` is uncomputable every day.
  job "20 8 * * 1-5"     te-digest.sh
  job "*/10 2-16 * * 1-5" te-monitor.sh     # checks the OTHER jobs ran and produced output; heals only the quote logger and shadow file
  job "30-59/5 1 * * 1-5" te-assure.sh      # independent end-to-end assurance board (read-only, no Opus): 01:30 through the London window
  job "*/5 2-7 * * 1-5"   te-assure.sh
  job "0-25/5 8 * * 1-5"  te-assure.sh
  job "40 8-16 * * 1-5"  te-improve.sh     # unattended self-improver: blackbox analysis, research, <=1 gated change, deploy Mon-Thu (Fri analyze only)
  job "30 17 * * 1-5"    te-learncheck.sh  # independent check that the improver produced a verdict, learning and research; notifies daily, silence = failure
  job "0 17 * * 5"       te-weekly.sh      # Friday WhatsApp report to the user: W/L + areas of improvement
  job "0 9 $(date -d "$REVIEW" +%-d) $(date -d "$REVIEW" +%-m) *" te-review.sh
} | crontab -
echo "installed (expires $UNTIL, review $REVIEW). te-cron entries:"; crontab -l | grep "$TAG"
