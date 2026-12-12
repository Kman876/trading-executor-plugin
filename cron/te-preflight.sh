#!/bin/bash
# Component-by-component readiness check, run by te-session.sh right after Wolf is down and the tunnel is up, BEFORE the status gate and the
# Opus operator. Prints PASS/WARN/FAIL lines; exit 1 if any FAIL (the session then retries instead of trading on a dirty system).
# MT5-side checks (connection, Algo Trading, order_check, tick/bar freshness, pending orders, deal history) live in `te.py status`, the same
# gate start-runner.sh uses, so this script covers everything around it: laptop, PS4, Wine/MT5 processes, tunnel, schedule, Opus.
# TE_SKIP_PS4=1 skips the PS4 section (tests). TE_SKIP_OPUS=1 skips the live Opus call. TE_SKIP_TESTS=1 skips the offline unit tests.
. "$(dirname "$0")/lib.sh"
FAILS=0
pass() { printf 'PASS  %s\n' "$*"; }
warn() { printf 'WARN  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS+1)); }
chk()  { if eval "$2"; then pass "$1"; else fail "$1"; fi; }    # chk "message" "shell test"

echo "== laptop"
chk "cron daemon active" '[ "$(systemctl is-active cron 2>/dev/null)" = active ]'
N=$(crontab -l 2>/dev/null | grep -c '# te-cron'); chk "crontab has the 12 te-cron entries ($N found)" '[ "$N" -ge 12 ]'
chk "laptop clock synchronized (NTP)" 'timedatectl 2>/dev/null | grep -q "System clock synchronized: yes"'
FREE_KB=$(df -Pk "$HOME" | awk 'NR==2{print $4}'); chk "laptop disk has >= 3 GB free ($((FREE_KB/1048576)) GB)" '[ "$FREE_KB" -ge 3145728 ]'
[ "$FREE_KB" -ge 10485760 ] || warn "laptop disk is under 10 GB free"
chk "state dir writable ($TE_HOME)" 'T="$TE_HOME/.preflight-w"; touch "$T" 2>/dev/null && rm -f "$T"'
# 2026-11-12: a transient empty read of sleep.target killed the whole session; retry once and accept any sleep unit being masked
nosuspend() { local u v; for u in sleep.target suspend.target hibernate.target; do v=$(systemctl is-enabled "$u" 2>/dev/null); [ "$v" = masked ] && return 0; done; sleep 2; for u in sleep.target suspend.target hibernate.target; do v=$(systemctl is-enabled "$u" 2>/dev/null); [ "$v" = masked ] && return 0; done; return 1; }
chk "machine cannot suspend (sleep/suspend/hibernate target masked)" 'nosuspend'
chk "python venv imports mt5linux, rpyc, pandas, numpy" '"$PY" -c "import mt5linux, rpyc, pandas, numpy" 2>/dev/null'
chk "login file mode 0600" '[ "$(stat -c %a "$HOME/.trading-executor-login" 2>/dev/null)" = 600 ]'
chk "ssh key to the PS4 mode 0600" '[ "$(stat -c %a "$HOME/.ssh/ps4_ed25519" 2>/dev/null)" = 600 ]'
chk "strategy is frozen ($TE_HOME/strategy.json)" '[ -s "$TE_HOME/strategy.json" ]'
chk "schedule not expired (until $EXPIRES)" '! expired'
chk "kill switch (STOP file) is off" '! stop_file'
chk "claude CLI found ($CLAUDE_BIN)" 'command -v "$CLAUDE_BIN" >/dev/null'
if [ "${TE_SKIP_OPUS:-0}" != 1 ]; then
  O="$(timeout 90 "$CLAUDE_BIN" -p "Reply with exactly: OK" --model "$MODEL" --no-session-persistence < /dev/null 2>&1)"
  case "$O" in *OK*) pass "Opus 5.5 operator answers ($MODEL)" ;; *) warn "Opus operator did not answer (auth expired?): the shell gate still decides, but there is no AI repair: ${O:0:80}" ;; esac
fi
if [ "${TE_SKIP_TESTS:-0}" != 1 ] && [ -d "$PLUG/tests" ]; then
  # keep each failing test's output: a thrown-away failure cannot be diagnosed the next morning
  TLOG="$CRON_DIR/testfail-$(date +%F).log"
  BAD=""; for t in "$PLUG"/tests/test_*.py; do
    TOUT="$(cd "$PLUG" && TE_HOME="$(mktemp -d)" timeout 120 "$PY" "$t" 2>&1)" || {
      BAD="$BAD $(basename "$t")"
      { echo "=== $(date +%FT%T) $(basename "$t") rc=nonzero"; echo "$TOUT" | tail -40; } >> "$TLOG"
    }
  done
  [ -z "$BAD" ] && pass "offline unit tests (broker, engine, journal, risk, parity) all pass" || fail "unit tests failing:$BAD (code edited and broken?)"
fi

if [ "${TE_SKIP_PS4:-0}" != 1 ]; then
  echo "== PS4 / MT5 / tunnel"
  R="$(DRY_RUN=0; . "$WOLF/lib.sh"; P <<'REMOTE' 2>/dev/null
export XDG_RUNTIME_DIR=/run/user/$(id -u)
echo "now=$(date +%s)"
echo "disk_kb=$(df -Pk / | awk 'NR==2{print $4}')"
echo "mem_mb=$(free -m | awk '/^Mem:/{print $7}')"
echo "ntp=$(timedatectl 2>/dev/null | grep -c 'System clock synchronized: yes')"
echo "containers=$(docker ps --format '{{.Names}}' 2>/dev/null | grep -E '^(wolf|tvbox|Wolf|sysbox)' | tr '\n' ' ')"
echo "sddm=$(systemctl is-active sddm 2>/dev/null)"
echo "dmesg_errs=$(dmesg 2>/dev/null | grep -ciE 'ring gfx|GPU Recovery|amdgpu.*reset|ring.*timeout|I/O error|ata[0-9].*(fail|error)|nvme.*(reset|timeout)')"
systemctl --user show te-mt5 -p ActiveState,SubState,NRestarts,MemoryCurrent 2>/dev/null
echo "xvfb=$(pgrep -fc 'Xvfb :99')"; echo "terminal=$(pgrep -fc 'terminal64.exe.*/portable')"; echo "rpyc=$(pgrep -fc 'rpyc_classic')"; echo "wineserver=$(pgrep -fc wineserver)"
echo "listen_local=$(ss -ltn 2>/dev/null | grep -c '127.0.0.1:18812')"; echo "listen_any=$(ss -ltn 2>/dev/null | grep -cE '(0.0.0.0|\[::\]|\*):18812')"
CI="$HOME/.mt5/prefix/drive_c/Program Files/MetaTrader 5/Config/common.ini"
echo "experts=$(iconv -f UTF-16 -t UTF-8 "$CI" 2>/dev/null | tr -d '\r' | awk '/^\[Experts\]/{s=1;next} /^\[/{s=0} s' | grep -cE '^(Enabled|AllowLiveTrading)=1')"
REMOTE
)"
  g() { printf '%s\n' "$R" | sed -n "s/^$1=//p" | head -1; }
  if [ -z "$R" ]; then fail "PS4 unreachable over ssh (cause unknown: 2026-10-27 was not an SSD drop; see cron/heartbeat.log for which layer is down)"; else
    pass "PS4 reachable over ssh"
    SKEW=$(( $(g now) - $(date +%s) )); SKEW=${SKEW#-}; chk "PS4 clock within 3 s of the laptop (skew ${SKEW}s)" '[ "$SKEW" -le 3 ]'
    chk "PS4 clock synchronized (NTP)" '[ "$(g ntp)" = 1 ]'
    chk "PS4 disk has >= 5 GB free ($(( $(g disk_kb)/1048576 )) GB)" '[ "$(g disk_kb)" -ge 5242880 ]'
    chk "PS4 has >= 1500 MB RAM available ($(g mem_mb) MB; MT5 limit is 1500 MB)" '[ "$(g mem_mb)" -ge 1500 ]'
    C="$(g containers)"; chk "Wolf, tvbox, Wolf apps and sysbox are all stopped${C:+ (running: $C)}" '[ -z "${C// /}" ]'
    [ "$(g sddm)" = active ] && pass "desktop (sddm) is back on the TV" || warn "sddm is '$(g sddm)' (TV not on the desktop)"
    chk "te-mt5 unit active (running)" '[ "$(g ActiveState)/$(g SubState)" = active/running ]'
    [ "$(g NRestarts)" = 0 ] && pass "te-mt5 has not restarted since it started" || warn "te-mt5 restarted $(g NRestarts) time(s): something killed it (RAM?)"
    MC="$(g MemoryCurrent)"; case "$MC" in ""|*[!0-9]*) MC=0 ;; esac   # systemd prints "[not set]" while te-mt5 is dead
    MB=$(( MC / 1048576 )); [ "$MB" -lt 1400 ] && pass "te-mt5 memory ${MB} MB (cap 1500)" || warn "te-mt5 memory ${MB} MB, close to the 1500 MB cap"
    chk "Xvfb, terminal64.exe, rpyc server and wineserver are all running" '[ "$(g xvfb)" -ge 1 ] && [ "$(g terminal)" -ge 1 ] && [ "$(g rpyc)" -ge 1 ] && [ "$(g wineserver)" -ge 1 ]'
    chk "bridge listens on the PS4's 127.0.0.1:18812 only (never 0.0.0.0, it has no auth)" '[ "$(g listen_local)" -ge 1 ] && [ "$(g listen_any)" = 0 ]'
    chk "MT5 common.ini has [Experts] Enabled=1 and AllowLiveTrading=1 (Algo Trading on)" '[ "$(g experts)" = 2 ]'
    BASE="$CRON_DIR/ps4-dmesg-baseline"; E=$(g dmesg_errs); B=$(cat "$BASE" 2>/dev/null || echo "$E")
    chk "no new GPU/SSD errors in the PS4 kernel log since the last check ($E now, $B before)" '[ "$E" -le "$B" ]'; echo "$E" > "$BASE"
  fi
  chk "tunnel: laptop 127.0.0.1:18812 reaches the bridge" 'bash "$PLUG/scripts/tunnel.sh" --check >/dev/null 2>&1'
fi

echo "== result: $FAILS failure(s)"
[ "$FAILS" = 0 ]
