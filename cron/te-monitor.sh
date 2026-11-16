#!/bin/bash
# Monitor of the OTHER cron jobs. Cron every 10 min Mon-Fri 02:00-16:50 local. Each job already alerts about its own failure; this checks that the
# jobs RAN and PRODUCED their output, which nothing else does (a stopped heartbeat, a dead quote logger, a missing shadow file, a Traceback, a dead push
# bridge, a lost crontab line, a full disk). Local files only: NO ssh, NO MT5 call, so it never competes with the runner's :03 order step.
# Fixes (exactly two, both existing read-only idempotent starters): te-quotes.sh when the quote log has gone stale, te-shadow.sh when the day's shadow file is
# missing. It NEVER starts the runner, resumes, stops, edits the crontab, touches wolf, restarts MT5 or calls Opus: that is the watchdog's job and the user's.
# Every run appends one line to $CRON_DIR/monitor.log. Each problem alerts ONCE (a flag file per check and day, or per distinct content).
# Test overrides: TE_HM (fake HHMM clock), TE_MON_DELAY, TE_MON_SYSTEMCTL, TE_MON_MIN_ENTRIES, TE_MON_MIN_KB.
. "$(dirname "$0")/lib.sh"
expired && exit 0
sleep "${TE_MON_DELAY:-20}"                      # cron fires on the 5-minute boundary where the runner steps/orders (:03): look 20 s later
hm="${TE_HM:-$(date +%H%M)}"; NOW=$(date +%s); NALERT=0; NHEAL=0
in_win() { [ "$((10#$hm))" -ge "$((10#$1))" ] && [ "$((10#$hm))" -le "$((10#$2))" ]; }
age_s() { echo $(( NOW - $1 )); }                 # seconds since epoch $1
# once <key> <text>: ONE alert per check and day
once() { [ -e "$CRON_DIR/mon-$1-$TODAY" ] && return 0; touch "$CRON_DIR/mon-$1-$TODAY"; NALERT=$((NALERT+1)); alert "monitor: $2"; }
# new_tb <file>: true when bytes added since the last look contain a Traceback (an offset file per log, so an old Traceback never repeats)
new_tb() {                                        # offset files end in .off, not .log: the job-log glob below must never pick them up (it chained mon-off-mon-off-... until names hit 255 chars)
  local f="$1" off sz o; [ -f "$f" ] || return 1
  o="$CRON_DIR/mon-off-$(basename "$f").off"; off=$(cat "$o" 2>/dev/null || echo 0); sz=$(stat -c %s "$f")
  [ -n "$off" ] || off=0; [ -n "$sz" ] || sz=0    # an empty/half-written .off made [ ] abort the Traceback check
  [ "$sz" -lt "$off" ] && off=0                   # truncated or rotated
  echo "$sz" > "$o"; [ "$sz" -gt "$off" ] || return 1
  # te-close.sh stops the runner with SIGINT at 08:10 every day: that Traceback ends in KeyboardInterrupt and is expected, not a break
  tail -c +$((off+1)) "$f" | awk '/^Traceback/{t++} /^KeyboardInterrupt/{k++} END{exit !(t>k)}'
}

# M1/M2: the schedule itself
N=$(crontab -l 2>/dev/null | grep -c '# te-cron' || true)
[ "$N" -ge "${TE_MON_MIN_ENTRIES:-11}" ] || once cronlines "crontab has only $N te-cron entries (expected ${TE_MON_MIN_ENTRIES:-11}); run: bash $PLUG/cron/install_cron.sh"
"${TE_MON_SYSTEMCTL:-systemctl}" is-active --quiet cron 2>/dev/null || once crondown "the cron service is not active"
date -d "$EXPIRES" +%s >/dev/null 2>&1 || once expires "EXPIRES file does not hold a valid date ($EXPIRES)"
if [ -e "$TE_HOME/notify" ]; then [ "$(stat -c %a "$TE_HOME/notify")" = 600 ] || once notifymode "notify file is not mode 0600"
else once notifymissing "no notify file: alerts are logged but never pushed to WhatsApp"; fi
[ "$(df --output=avail -k "$HOME" | tail -1 | tr -d ' ')" -ge "${TE_MON_MIN_KB:-1048576}" ] || once disk "less than 1 GB free on $HOME"

# M3: heartbeat still writing (it runs every 5 min through the window)
if in_win 0220 0755; then
  last="$(tail -1 "$CRON_DIR/heartbeat.log" 2>/dev/null | cut -c1-19)"
  t=$(date -d "$last" +%s 2>/dev/null) || t=0
  [ "$(age_s "$t")" -le 720 ] || once heartbeat "heartbeat.log has no line in the last 12 min (last: ${last:-none}); cron or the script is not running"
fi

# M4: quote logger still writing (one row a minute, 5 min of slack); FIX = the idempotent starter, at most once per 30 min
if in_win 0225 0755; then
  q="$TE_HOME/quotes-$(date -u +%F).csv"; last="$(tail -1 "$q" 2>/dev/null | cut -c1-19)"
  t=$(date -u -d "$last" +%s 2>/dev/null) || t=0
  if [ "$(age_s "$t")" -gt 300 ]; then
    H="$CRON_DIR/mon-qheal-$TODAY"; first=$(sed -n 1p "$H" 2>/dev/null); lastheal=$(sed -n 2p "$H" 2>/dev/null)
    if [ -z "$lastheal" ] || [ "$(age_s "$lastheal")" -ge 1800 ]; then
      NHEAL=$((NHEAL+1)); log "monitor: quote log stale (last: ${last:-none}); starting te-quotes.sh" >> "$CRON_DIR/monitor.log"
      printf '%s\n%s\n' "${first:-$NOW}" "$NOW" > "$H"
      TE_QUOTES_DELAY=0 run setsid nohup bash "$PLUG/cron/te-quotes.sh" >>"$CRON_DIR/quotes-run-$TODAY.log" 2>&1 8>&- 9>&- &
    fi
    [ -n "$first" ] && [ "$(age_s "$first")" -ge 900 ] && once quotes "the quote log is still stale 15+ min after the monitor restarted the logger (last row: ${last:-none}); check the tunnel and heartbeat.log"
  fi
fi

# M5: the morning outputs exist once their cron slot has passed
in_win 0815 1650 && [ ! -e "$CRON_DIR/close-$TODAY.log" ] && once close "te-close.sh left no close-$TODAY.log (flat check not run)"
in_win 0830 1650 && { [ -s "$TE_HOME/digests/$TODAY.txt" ] && [ -s "$TE_HOME/digests/report-$TODAY.txt" ] || once digest "no digest/report for $TODAY in digests/"; }
if in_win 0845 1650 && [ ! -s "$TE_HOME/shadow-$TODAY.csv" ]; then
  H="$CRON_DIR/mon-sheal-$TODAY"
  if [ ! -e "$H" ]; then
    NHEAL=$((NHEAL+1)); touch "$H"; log "monitor: no shadow-$TODAY.csv; starting te-shadow.sh" >> "$CRON_DIR/monitor.log"
    run setsid nohup bash "$PLUG/cron/te-shadow.sh" >>"$CRON_DIR/shadow-run-$TODAY.log" 2>&1 8>&- 9>&- &
  elif [ -n "$(find "$H" -mmin +15 2>/dev/null)" ]; then
    once shadow "shadow-$TODAY.csv is still missing 15+ min after the monitor ran te-shadow.sh (see shadow-run-$TODAY.log)"
  fi
fi

# M6: a Traceback in the cron log or any of today's job logs (a FAIL-only grep missed one once); the daily SIGINT stop of the runner is not one
for f in "$CRON_DIR/cron.log" "$CRON_DIR"/*"$TODAY".log; do
  new_tb "$f" && { NALERT=$((NALERT+1)); alert "monitor: Traceback in $(basename "$f")"; }
done

# M7: the push bridge answered badly. Logged only, never pushed (a push would append another bad line and loop)
pl="$(tail -1 "$CRON_DIR/push.log" 2>/dev/null)"
if [ -n "$pl" ] && [ "$pl" != "$(cat "$CRON_DIR/mon-pushlast" 2>/dev/null)" ]; then
  echo "$pl" > "$CRON_DIR/mon-pushlast"
  case "$pl" in *"push rc=0 "*"http=200"*) ;; *) NALERT=$((NALERT+1)); log "ALERT monitor: last WhatsApp push did not succeed: $pl" | tee -a "$ALERTS" ;; esac
fi

# M9: a kill switch that cron did not raise (hands off; informational, once per STOP file)
if stop_file && [ ! -e "$CRON_DIR/auto-stop" ]; then
  k="stop$(stat -c %Y "$TE_HOME/STOP")"; once "$k" "the STOP file is on (raised by hand, not by cron); nothing will trade until you run: te.py resume"
fi

printf '%s mon hm=%s alerts=%s heals=%s\n' "$(date '+%F %T')" "$hm" "$NALERT" "$NHEAL" >> "$CRON_DIR/monitor.log"
exit 0
