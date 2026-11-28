#!/bin/bash
# 01:30 EST weekdays: pre-flight an hour before te-session (02:00) and ninety minutes before the 03:00 London open. Wolf down -> MT5 up -> tunnel -> te-preflight.sh -> te.py status.
# Never starts the runner and never touches the attempt counter; te-session.sh (02:00) stays the only starter. Any failure = one alert (push) so there is time to fix it before 02:00.
# TE_DRY=1 prints side-effecting steps without doing them. TE_SKIP_PS4=1 skips the PS4/Wolf/tunnel steps (tests only).
. "$(dirname "$0")/lib.sh"
exec 9>"$CRON_DIR/prep.lock"; flock -n 9 || { log "another te-prep is running"; exit 0; }
exec >>"$CRON_DIR/prep-$TODAY.log" 2>&1
fail() { alert "PREP 01:30 FAILED, fix before 02:00: $*"; exit 1; }
expired && { log "expired ($EXPIRES), nothing to do"; exit 0; }
[ -n "$(runner_pids)" ] && { log "runner already running, prep not needed"; exit 0; }
log "== te-prep (dry=${TE_DRY:-0})"
if [ "${TE_SKIP_PS4:-0}" != 1 ]; then
  W="$(wolf_state)"; rc=$?
  case $rc in
    2) fail "PS4 unreachable over ssh (heartbeat.log shows which layer)" ;;
  esac
  # MT5 needs the broker, not just the PS4: pick the working path to the internet (router, or the laptop tether) before starting it
  WAN="$(bash "${TE_WAN:-$PLUG/cron/te-wan.sh}" 2>&1 | tail -1)"; log "wan: $WAN"
  case "$WAN" in WAN_ROUTER|WAN_TETHER) ;; *) fail "PS4 has no route to the internet, so MT5 cannot reach the broker: $WAN" ;; esac
  case $rc in
    0) log "Wolf is up ($W): wolf-down (also starts te-mt5)"; run bash "$WOLF/wolf-down.sh" || fail "wolf-down failed" ;;
    *) log "Wolf is down; making sure te-mt5 is up"
       M="$(DRY_RUN=0; . "$WOLF/lib.sh"; if [ "${TE_DRY:-0}" = 1 ]; then echo MT5_DRY; else mt5_start; fi)"
       case "$M" in *MT5_UP*|MT5_DRY) log "te-mt5: $M" ;; *) fail "te-mt5 not ready: $M" ;; esac ;;
  esac
  ensure_tunnel || fail "tunnel to the PS4 bridge is down"
fi
PF="$(bash "${TE_PREFLIGHT:-$PLUG/cron/te-preflight.sh}" 2>&1)"; pfrc=$?
printf '%s\n' "$PF"
[ $pfrc -eq 0 ] || fail "preflight: $(printf '%s\n' "$PF" | grep '^FAIL' | head -3 | cut -c7-90 | tr '\n' ';')"
ST="$(te status 2>&1)"; src=$?
printf '%s\n' "$ST"
[ $src -eq 0 ] && printf '%s\n' "$ST" | grep -q '^PASS  demo account verified' || fail "te.py status exit $src or demo account not verified"
log "prep OK: MT5 up, bridge answers, preflight and status PASS"
