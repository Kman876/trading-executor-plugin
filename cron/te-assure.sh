#!/bin/bash
# Independent end-to-end assurance board. Cron every 5 min Mon-Fri 01:30-08:25 local. Pure shell: NO Opus, NO ssh, NO MT5 call (except ONE `te.py status`
# at 01:55, the last gate before the 02:00 session, never beside the runner's :03 steps). READ-ONLY: it fixes nothing, starts nothing, stops nothing.
# te-monitor.sh (02:00+) checks that the other jobs produce output; this covers what it cannot: the 01:30-02:00 pre-trade window, the prep verdict,
# whether the session really STARTED (state file), a session.lock held by nothing (2026-11-12: watchdog retried 10x, every one answered
# "another te-session is running", no trade), runner alive, engine events fresh, black box up, PS4 layer (from heartbeat.log), tunnel, laptop.
# Every run appends one board line to $CRON_DIR/assure.log. A failing check alerts ONCE per check and day (and so pushes); a check that
# later passes logs RESOLVED. One green push at 02:15 when every check so far passed. Test overrides: TE_HM (fake HHMM), TE_ASSURE_DELAY.
. "$(dirname "$0")/lib.sh"
export CRON_DIR EXPIRES
expired && exit 0
sleep "${TE_ASSURE_DELAY:-30}"                  # clear of the :00/:05 cron burst (prep, session, heartbeat, monitor)
hm="${TE_HM:-$(date +%H%M)}"; NOW=$(date +%s); BAD=0; BOARD=""
in_win() { [ "$((10#$hm))" -ge "$((10#$1))" ] && [ "$((10#$hm))" -le "$((10#$2))" ]; }
# chk <key> <label> <test-cmd>: pass -> board "ok"; fail -> alert once a day
chk() {
  local k="$1" msg="$2"; shift 2
  if "$@" >/dev/null 2>&1; then BOARD="$BOARD $k=ok"; [ -e "$CRON_DIR/as-$k-$TODAY" ] && { rm -f "$CRON_DIR/as-$k-$TODAY"; log "RESOLVED assure: $msg" | tee -a "$ALERTS" >/dev/null; }
  else BOARD="$BOARD $k=FAIL"; BAD=$((BAD+1)); [ -e "$CRON_DIR/as-$k-$TODAY" ] || { touch "$CRON_DIR/as-$k-$TODAY"; alert "assure: $msg"; }; fi
}
age_of() { local t; t=$(date -d "$1" +%s 2>/dev/null) || { echo 999999; return; }; echo $((NOW - t)); }

# L: laptop
masked() { local u; for u in sleep.target suspend.target hibernate.target; do [ "$(systemctl is-enabled "$u" 2>/dev/null)" = masked ] && return 0; done; return 1; }
chk cron   "the cron service is not active"                                   systemctl is-active --quiet cron
chk lines  "crontab has fewer than 16 te-cron entries (run install_cron.sh)"  test "$(crontab -l 2>/dev/null | grep -c '# te-cron')" -ge 16
chk ntp    "laptop clock is not NTP-synchronized"                             bash -c 'timedatectl 2>/dev/null | grep -q "System clock synchronized: yes"'
chk disk   "laptop has under 3 GB free (preflight will refuse the session)"   test "$(df -Pk "$HOME" | awk 'NR==2{print $4}')" -ge 3145728
chk nosusp "no sleep/suspend/hibernate target is masked (laptop could sleep)" masked
chk stop   "the STOP file is on (nothing will trade)"                         bash -c '[ ! -e "$TE_HOME/STOP" ] || [ -e "$CRON_DIR/auto-stop" ]'
chk sched  "the authorised schedule has expired ($EXPIRES)"                   bash -c '! [[ "$(date +%F)" > "$EXPIRES" ]]'
chk notify "the WhatsApp notify file is missing or not mode 0600"             bash -c '[ "$(stat -c %a "$TE_HOME/notify" 2>/dev/null)" = 600 ]'

# P: PS4 layer and tunnel, from the heartbeat (every 5 min, 00:00-07:55): fresh, ssh ok, MT5 unit active, Wolf off once prep has run
hb="$(tail -1 "$CRON_DIR/heartbeat.log" 2>/dev/null)"
hb_ok() { [ "$(age_of "$(printf '%s' "$hb" | cut -c1-19)")" -le 720 ] && ! printf '%s' "$hb" | grep -q 'FAIL' && printf '%s' "$hb" | grep -q 'ssh='; }
in_win 0140 0755 && chk ps4 "PS4 heartbeat is stale or failing: ${hb:-no line} (see heartbeat.log)" hb_ok
hb_mt5() { printf '%s' "$hb" | grep -q 'mt5=active' && printf '%s' "$hb" | grep -q 'wolf=0'; }
in_win 0155 0755 && chk mt5 "PS4 reports te-mt5 not active or Wolf running: ${hb:-no line}" hb_mt5
in_win 0130 0755 && chk tunnel "laptop->PS4 bridge tunnel does not answer on 127.0.0.1:18812" bash "$PLUG/scripts/tunnel.sh" --check

# B: the 01:30/01:45 prep verdict (te-prep.sh alerts on its own failure; this proves it RAN and ended clean)
P="$CRON_DIR/prep-$TODAY.log"; pres() { grep '== result:' "$P" 2>/dev/null | tail -1; }
in_win 0140 0159 && chk prepran "te-prep.sh left no prep-$TODAY.log (01:30 cron did not run)" test -s "$P"
in_win 0152 0159 && chk prepok "final prep verdict is not '0 failure(s)': $(pres)" bash -c "grep '== result:' '$P' | tail -1 | grep -q ' 0 failure'"

# G: the last pre-session MT5 gate, exactly once (read-only te.py status; the runner is not up yet, so no :03 step to collide with)
st_gate() { local o; o="$(timeout 60 "$PY" "$TE_PY" status 2>&1)"; printf '%s\n' "$o" > "$CRON_DIR/assure-status-$TODAY.txt"; ! printf '%s' "$o" | grep -q '^FAIL'; }
if in_win 0155 0159 && [ ! -e "$CRON_DIR/as-status-ran-$TODAY" ] && [ "${TE_DRY:-0}" != 1 ]; then touch "$CRON_DIR/as-status-ran-$TODAY"; chk gate "te.py status shows a FAIL at 01:55 (see assure-status-$TODAY.txt)" st_gate; fi

# S: the session truly started, a runner is alive, the engine is writing, the black box is up
S="$(cat "$STATE" 2>/dev/null || echo none)"
sess_started() { [ "$S" = started ]; }
in_win 0205 0755 && ! stop_file && chk session "session state is '$S' (attempts: $(cat "$CRON_DIR/attempts-$TODAY" 2>/dev/null || echo 0)); last: $(tail -1 "$CRON_DIR/session-$TODAY.log" 2>/dev/null | cut -c1-140)" sess_started
# a retry that can never run: nobody is running te-session yet its lock is held (an inherited fd), so the watchdog just logs "another te-session is running"
lock_orphan() { [ -n "$(pgrep -f 'cron/te-session\.sh')" ] || flock -n "$CRON_DIR/session.lock" true; }
in_win 0215 0455 && [ "$S" != started ] && chk lock "session.lock is held but no te-session runs; every retry is refused: $(fuser -v "$CRON_DIR/session.lock" 2>&1 | tr -s ' \n' ' ' | cut -c1-160)" lock_orphan
in_win 0210 0755 && ! stop_file && chk runner "no runner process during the London window" bash -c "[ -n \"\$(pgrep -f '$RUN_PAT')\" ]"
ev_fresh() { local l; l="$(tail -1 "$TE_HOME/events.jsonl" 2>/dev/null | sed -n 's/.*"ts": "\([^"]*\)".*/\1/p')"; [ "$(age_of "${l/T/ }")" -le 780 ]; }
in_win 0305 0755 && [ "$S" = started ] && ! stop_file && chk events "no engine event for 13+ min (events.jsonl last: $(tail -1 "$TE_HOME/events.jsonl" 2>/dev/null | cut -c1-80))" ev_fresh
in_win 0210 0755 && chk bbox "black box recorder (blackbox.py watch) is not running" pgrep -f 'blackbox\.py watch'

printf '%s assure hm=%s bad=%s%s\n' "$(date '+%F %T')" "$hm" "$BAD" "$BOARD" >> "$CRON_DIR/assure.log"
# one green confirmation a day, after the session had every chance to come up
if [ "$BAD" = 0 ] && in_win 0215 0219 && [ ! -e "$CRON_DIR/as-green-$TODAY" ]; then
  touch "$CRON_DIR/as-green-$TODAY"; log "assure: ALL GREEN at $hm:$BOARD" | tee -a "$ALERTS" >/dev/null
  push "ASSURE 02:15: all green (laptop, PS4, tunnel, prep, session started, runner up, events flowing)"
fi
exit 0
