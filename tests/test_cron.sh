#!/bin/bash
# G10: cron wrappers are safe. Uses a fake te.py / claude / crontab in a temp dir; never touches the real crontab, PS4 or MT5.
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"; CRON="$HERE/cron"
FAILS=0
chk() { if eval "$2"; then echo "PASS  $1"; else echo "FAIL  $1"; FAILS=$((FAILS+1)); fi; }
T="$(mktemp -d)"; [ -n "$T" ] && [ -d "$T" ] || { echo "no temp dir"; exit 1; }
trap 'pkill -f "bin/python[0-9.]* $T/scripts/te\.py run" 2>/dev/null; rm -rf "$T"' EXIT
mkdir -p "$T/scripts" "$T/bin"

cat > "$T/scripts/te.py" <<'PYEOF'
import os, sys
open(os.path.join(os.environ["TE_HOME"], "calls.log"), "a").write(" ".join(sys.argv[1:]) + "\n")
c = sys.argv[1]
if c == "status":
    if os.environ.get("FAKE_SKIP_DEMO") != "1":
        print("PASS  demo account verified (server Fake-Demo)")
    print("PASS  position: " + os.environ.get("FAKE_POS", "none"))
    sys.exit(int(os.environ.get("FAKE_STATUS_RC", "0")))
if c == "report":
    print("DECISION: " + os.environ.get("FAKE_DECISION", "plumbing OK, keep collecting."))
if c == "advantage" and os.environ.get("FAKE_ADV"):
    print(os.environ["FAKE_ADV"])
if c == "advantage-table" and os.environ.get("FAKE_ADVT"):
    print(os.environ["FAKE_ADVT"])
if c == "run":
    import time; time.sleep(12)
if c == "quotes":
    import time; time.sleep(4)
if c == "shadow":
    import time; time.sleep(2); print("PASS  fake shadow")
if c == "resume":
    try: os.unlink(os.path.join(os.environ["TE_HOME"], "STOP"))
    except FileNotFoundError: pass
PYEOF

cat > "$T/bin/claude" <<'SHEOF'
#!/bin/bash
[ -n "${FAKE_CLAUDE_LOG:-}" ] && printf '%s\n' "$*" >> "$FAKE_CLAUDE_LOG"
[ "${FAKE_OPUS:-GO}" = FAIL ] && exit 1
case "${FAKE_OPUS:-GO}" in NOGO) echo "VERDICT: NO-GO"; echo "bridge odd";; *) echo "VERDICT: GO"; echo "fine";; esac
SHEOF

cat > "$T/bin/crontab" <<'SHEOF'
#!/bin/bash
F="$TE_FAKE_CRON"
if [ "${1:-}" = -l ]; then [ -s "$F" ] && cat "$F" || { echo "no crontab" >&2; exit 1; }; else cat > "$F"; fi
SHEOF
cat > "$T/te-preflight-fake.sh" <<'SHEOF'
#!/bin/bash
echo "PASS  fake component"
[ "${FAKE_PREFLIGHT_RC:-0}" = 0 ] || { echo "FAIL  fake component broke"; exit 1; }
SHEOF
chmod +x "$T/bin/claude" "$T/bin/crontab" "$T/te-preflight-fake.sh"

ORIG_PATH="$PATH"
export TE_HB_DELAY=0 TE_QUOTES_DELAY=0            # production waits 20 s so probes never sit beside the runner's :03 order step; tests must not
new() {
  pkill -f "bin/python[0-9.]* $T/scripts/te\.py run" 2>/dev/null; sleep 0.3
  export TE_HOME="$T/home$1"; rm -rf "$TE_HOME"; mkdir -p "$TE_HOME/cron"
  echo 2999-12-31 > "$TE_HOME/cron/EXPIRES"   # lib.sh falls back to 2026-11-08 without this file, so every session test turned into "expired: nothing to do" after that date
  unset TE_RETRY_GAP_MIN TE_MAX_ATTEMPTS TE_OVERRIDE_AFTER TE_MAX_STARTS TE_MAX_REPAIRS TE_FLAT_POLLS TE_FLAT_SLEEP FAKE_SKIP_DEMO FAKE_POS FAKE_STATUS_RC FAKE_DECISION FAKE_OPUS TE_DRY TE_EXPIRES FAKE_PREFLIGHT_RC TE_PLUGIN TE_TUNNEL_WAIT FAKE_TUNNEL_STUCK FAKE_SSH_LOG FAKE_SSH_SLEEP FAKE_CLAUDE_LOG
  export RUN_PAT="bin/python[0-9.]* $T/scripts/te\.py run"   # scoped: a real runner on this machine must not be mistaken for the fixture's
  export TE_PREFLIGHT="$T/te-preflight-fake.sh" TE_PY="$T/scripts/te.py" CLAUDE_BIN="$T/bin/claude" TE_SKIP_PS4=1 TE_ANYTIME=1 TE_FAKE_CRON="$T/fakecron" PATH="$T/bin:$ORIG_PATH"
  : > "$T/fakecron"
}
calls() { cat "$TE_HOME/calls.log" 2>/dev/null; }
state() { cat "$TE_HOME/cron/session-$(date +%F).state" 2>/dev/null; }
sess() { bash "$CRON/te-session.sh" >/dev/null 2>&1; echo $?; }
mark_started() { echo started > "$TE_HOME/cron/session-$(date +%F).state"; }

new 1; touch "$TE_HOME/STOP"; rc=$(sess)
chk "STOP file: session aborts, nothing called" '[ "$rc" = 1 ] && [ "$(state)" = aborted ] && [ -z "$(calls)" ]'

new 2; export FAKE_STATUS_RC=3; rc=$(sess)
chk "status exit 3 (refused): no run, no --orders" '[ "$rc" = 1 ] && ! calls | grep -q "^run" && [ "$(state)" = aborted ]'
new 3; export FAKE_STATUS_RC=2; rc=$(sess)
chk "status exit 2 (bridge down): no run" '[ "$rc" = 1 ] && ! calls | grep -q "^run"'
new 4; export FAKE_SKIP_DEMO=1; rc=$(sess)
chk "status exit 0 but no demo-verified line: no run" '[ "$rc" = 1 ] && ! calls | grep -q "^run"'
new 5; export TE_EXPIRES=2000-01-01; rc=$(sess)
chk "expired: no-op" '[ "$rc" = 0 ] && [ -z "$(calls)" ]'
new 6; export FAKE_OPUS=NOGO; rc=$(sess)
chk "Opus NO-GO on attempt 1: no run, state retry" '[ "$rc" = 1 ] && ! calls | grep -q "^run" && [ "$(state)" = retry ]'
new 7; export TE_DRY=1; rc=$(sess)
chk "dry mode: reaches the start step but runs nothing" '[ "$rc" = 0 ] && [ "$(state)" = started ] && ! calls | grep -q "^run" && grep -q "exec: te.py run --orders" "$TE_HOME/cron/start-runner.log"'
new 8; export FAKE_OPUS=FAIL; rc=$(sess); sleep 1
chk "Opus failure + gate pass: runner starts, status call comes first" '[ "$rc" = 0 ] && [ "$(calls | head -1)" = status ] && calls | grep -q "^run --orders"'
new 9; rc=$(sess); sleep 1
chk "happy path: status first, then run --orders, state started" '[ "$rc" = 0 ] && [ "$(state)" = started ] && [ "$(calls | head -1)" = status ] && calls | grep -q "^run --orders"'

new 10; mark_started; export FAKE_POS="BUY 0.01" TE_FLAT_POLLS=2 TE_FLAT_SLEEP=0; bash "$CRON/te-close.sh" >/dev/null 2>&1
chk "close (hold-to-exit): an open position is reported, NOT closed, and the runner is left running" '! calls | grep -q "^stop" && grep -q "being HELD past the session" "$TE_HOME/cron/ALERTS.txt" && [ ! -e "$TE_HOME/cron/auto-stop" ]'
new 10b; mark_started; export FAKE_POS="BUY 0.01" TE_FLAT_POLLS=2 TE_FLAT_SLEEP=0 TE_RR=legacy; bash "$CRON/te-close.sh" >/dev/null 2>&1; unset TE_RR
chk "close (TE_RR=legacy): an open position still raises the kill switch and alerts" 'calls | grep -q "^stop" && grep -q "position still open after" "$TE_HOME/cron/ALERTS.txt"'
new 11; mark_started; bash "$CRON/te-close.sh" >/dev/null 2>&1
chk "close: flat position leaves the kill switch alone" '! calls | grep -q "^stop"'

new 12; export FAKE_DECISION="STOP. Do not extend the demo."; printf 'MAILTO=x\n0 1 * * * echo keep\n0 9 7 11 * x # te-cron\n' > "$T/fakecron"
bash "$CRON/te-review.sh" >/dev/null 2>&1
chk "review: DECISION STOP raises the kill switch" 'calls | grep -q "^stop"'
chk "review: removes te-cron entries but keeps foreign lines" '! grep -q te-cron "$T/fakecron" && grep -q "echo keep" "$T/fakecron" && grep -q MAILTO "$T/fakecron"'
new 13; bash "$CRON/te-review.sh" >/dev/null 2>&1
chk "review: a pass does not stop" '! calls | grep -q "^stop"'
new 83; export FAKE_DECISION="PAUSE. Re-run the backtest with the measured cost before any other change."; bash "$CRON/te-review.sh" >/dev/null 2>&1
chk "review: DECISION PAUSE (E1-scored marginal cost) does not raise the kill switch" '! calls | grep -q "^stop"'

# --- guarded starter (the only path to a runner) ---
new 15; touch "$TE_HOME/STOP"; out=$(bash "$CRON/start-runner.sh"); 
chk "start-runner: refuses on STOP" '[[ "$out" == REFUSED* ]] && ! calls | grep -q "^run"'
new 16; export FAKE_STATUS_RC=3; out=$(bash "$CRON/start-runner.sh")
chk "start-runner: refuses when status exit 3" '[[ "$out" == REFUSED* ]] && ! calls | grep -q "^run"'
new 17; export FAKE_SKIP_DEMO=1; out=$(bash "$CRON/start-runner.sh")
chk "start-runner: refuses without a demo-verified account" '[[ "$out" == REFUSED* ]] && ! calls | grep -q "^run"'
new 18; echo 3 > "$TE_HOME/cron/starts-$(date +%F)"; out=$(bash "$CRON/start-runner.sh")
chk "start-runner: daily start cap" '[[ "$out" == REFUSED* ]] && ! calls | grep -q "^run"'
new 19; unset TE_ANYTIME; hm=$(date +%H%M); dow=$(date +%u)
if [ "$dow" -le 5 ] && [ "$hm" -ge 0200 ] && [ "$hm" -le 0750 ]; then echo "SKIP  window test (now is inside the window)"; else out=$(bash "$CRON/start-runner.sh")
chk "start-runner: refuses outside the 02:00-07:50 weekday window" '[[ "$out" == REFUSED*window* ]] && ! calls | grep -q "^run"'; fi
new 20; out=$(bash "$CRON/start-runner.sh"); sleep 1; out2=$(bash "$CRON/start-runner.sh")
chk "start-runner: STARTED, then RUNNING (never two runners)" '[ "$out" = STARTED ] && [ "$out2" = RUNNING ] && [ "$(calls | grep -c "^run")" = 1 ]'

# --- watchdog repair (Opus operator + guarded starter) ---
new 21; mark_started; bash "$CRON/te-watchdog.sh" >/dev/null 2>&1; sleep 1
chk "watchdog: dead runner is restarted through the guarded starter, alert raised" 'calls | grep -q "^run --orders" && grep -q "repair attempt 1" "$TE_HOME/cron/ALERTS.txt"'
new 22; mark_started; touch "$TE_HOME/STOP"; bash "$CRON/te-watchdog.sh" >/dev/null 2>&1
chk "watchdog: STOP file means no repair at all" '! calls | grep -q "^run"'
new 23; mark_started; export TE_MAX_REPAIRS=0; bash "$CRON/te-watchdog.sh" >/dev/null 2>&1
chk "watchdog: repair cap reached -> alert, no restart" '! calls | grep -q "^run" && grep -q "repair attempts are used up" "$TE_HOME/cron/ALERTS.txt"'

# --- component preflight: a dirty system never trades ---
new 40; export FAKE_PREFLIGHT_RC=1; rc=$(sess)
chk "preflight FAIL: session retries, status gate and runner never reached" '[ "$rc" = 1 ] && [ "$(state)" = retry ] && [ -z "$(calls)" ] && grep -q "preflight found 1 failing" "$TE_HOME/cron/ALERTS.txt"'
new 41; rc=$(sess); sleep 1
chk "preflight PASS: it runs before the status gate (log order) and the session proceeds" '[ "$rc" = 0 ] && L="$TE_HOME/cron/session-$(date +%F).log" && [ "$(grep -n "== preflight" "$L" | head -1 | cut -d: -f1)" -lt "$(grep -n "== deterministic gate" "$L" | head -1 | cut -d: -f1)" ] && calls | grep -q "^run --orders"'
new 42; touch "$TE_HOME/STOP"; unset TE_PREFLIGHT; out=$(TE_SKIP_PS4=1 TE_SKIP_OPUS=1 TE_SKIP_TESTS=1 TE_PLUGIN="$T" bash "$CRON/te-preflight.sh" 2>&1); rc=$?
chk "real te-preflight.sh goes red on a STOP file and a missing frozen strategy" '[ $rc -eq 1 ] && grep -q "^FAIL  kill switch" <<<"$out" && grep -q "^FAIL  strategy is frozen" <<<"$out"'
new 43; export TE_EXPIRES=2000-01-01; unset TE_PREFLIGHT; out=$(TE_SKIP_PS4=1 TE_SKIP_OPUS=1 TE_SKIP_TESTS=1 bash "$CRON/te-preflight.sh" 2>&1)
chk "real te-preflight.sh goes red on an expired schedule and an empty crontab" 'grep -q "^FAIL  schedule not expired" <<<"$out" && grep -q "^FAIL  crontab has the 12" <<<"$out"'

# --- the python unit tests must never write into a real TE_HOME (2026-10-26: the preflight ran them with the live TE_HOME and they overwrote events.jsonl) ---
new 44; S="$T/sentinel-home"; mkdir -p "$S"; echo keep > "$S/events.jsonl"; HASH=$(md5sum "$S/events.jsonl" | cut -d' ' -f1)
for t in broker engine journal risk parity; do (cd "$HERE" && TE_HOME="$S" "${PY:-$HOME/trading-researcher/.venv/bin/python}" "tests/test_$t.py" >/dev/null 2>&1); done
chk "python unit tests leave an inherited TE_HOME untouched" '[ "$(ls "$S")" = events.jsonl ] && [ "$(md5sum "$S/events.jsonl" | cut -d" " -f1)" = "$HASH" ]'

# --- the tunnel keeps itself alive (ssh dies on any network blip; a runner mid-session must be able to reconnect) ---
cat > "$T/bin/ssh" <<'SHEOF'
#!/bin/bash
echo x >> "$FAKE_SSH_LOG"; [ -n "${FAKE_SSH_ERR:-}" ] && echo "$FAKE_SSH_ERR" >&2; [ -n "${FAKE_SSH_SLEEP:-}" ] && sleep "$FAKE_SSH_SLEEP"; exit 255
SHEOF
chmod +x "$T/bin/ssh"
new 50; export FAKE_SSH_LOG="$T/ssh50.log"; : > "$FAKE_SSH_LOG"
TE_TUNNEL_MAX=3 TE_TUNNEL_PAUSE=0 bash "$HERE/scripts/tunnel.sh" >/dev/null 2>&1; rc=$?
chk "tunnel.sh restarts ssh after it exits (3 starts, then the test cap stops it)" '[ $rc -eq 1 ] && [ "$(wc -l < "$FAKE_SSH_LOG")" = 3 ]'
FAKE_SSH_ERR="ssh: connect to host x port 22: Connection timed out" TE_TUNNEL_MAX=2 TE_TUNNEL_PAUSE=0 bash "$HERE/scripts/tunnel.sh" >/dev/null 2>"$T/tunnel-err.txt"; sleep 0.5
chk "tunnel.sh: every ssh message and every restart is timestamped (so an outage can be placed in time)" 'grep -qE "^20[0-9-]+ [0-9:]+ tunnel ssh: ssh: connect to host x port 22: Connection timed out" "$T/tunnel-err.txt" && grep -qE "^20[0-9-]+ [0-9:]+ tunnel: ssh exited rc=255 \(restart #[12]\)" "$T/tunnel-err.txt"'
new 51; export FAKE_SSH_LOG="$T/ssh51.log"; : > "$FAKE_SSH_LOG"
FAKE_SSH_SLEEP=3 TE_TUNNEL_MAX=1 bash "$HERE/scripts/tunnel.sh" >/dev/null 2>&1 & KP=$!; sleep 1
bash "$HERE/scripts/tunnel.sh" >/dev/null 2>&1; rc2=$?; wait $KP 2>/dev/null
chk "tunnel.sh: a second keeper exits at once (single instance), no extra ssh" '[ $rc2 -eq 0 ] && [ "$(wc -l < "$FAKE_SSH_LOG")" = 1 ]'

mkdir -p "$T/fp/scripts"
cat > "$T/fp/scripts/tunnel.sh" <<'SHEOF'
#!/bin/bash
# fake tunnel: --check passes once $TE_HOME/tunnel-up exists; the main mode "brings it up" unless FAKE_TUNNEL_STUCK=1
if [ "${1:-}" = "--check" ]; then [ -e "$TE_HOME/tunnel-up" ]; exit $?; fi
echo started >> "$TE_HOME/tunnel-starts"; [ "${FAKE_TUNNEL_STUCK:-0}" = 1 ] || touch "$TE_HOME/tunnel-up"; sleep 5
SHEOF
chmod +x "$T/fp/scripts/tunnel.sh"
new 52; export TE_PLUGIN="$T/fp" TE_TUNNEL_WAIT=3; unset TE_SKIP_PS4
r1=$( . "$CRON/lib.sh"; ensure_tunnel; echo $? ); sleep 0.5
chk "ensure_tunnel: tunnel down -> starts the keeper and waits until it is up" '[ "$r1" = 0 ] && [ -e "$TE_HOME/tunnel-up" ] && [ "$(wc -l < "$TE_HOME/tunnel-starts")" = 1 ]'
r2=$( . "$CRON/lib.sh"; ensure_tunnel; echo $? )
chk "ensure_tunnel: tunnel already up -> does nothing" '[ "$r2" = 0 ] && [ "$(wc -l < "$TE_HOME/tunnel-starts")" = 1 ]'
new 53; export TE_PLUGIN="$T/fp" TE_TUNNEL_WAIT=2 FAKE_TUNNEL_STUCK=1; unset TE_SKIP_PS4
r3=$( . "$CRON/lib.sh"; ensure_tunnel; echo $? )
chk "ensure_tunnel: a tunnel that never comes up returns failure" '[ "$r3" = 1 ]'
new 54; export TE_PLUGIN="$T/fp" TE_TUNNEL_WAIT=3; unset TE_SKIP_PS4; out=$(bash "$CRON/start-runner.sh"); sleep 1
chk "start-runner: heals a dead tunnel first (so the Opus operator's restart works too), then starts" '[ "$out" = STARTED ] && [ -e "$TE_HOME/tunnel-up" ] && calls | grep -q "^run --orders"'
new 55; export TE_PLUGIN="$T/fp" TE_TUNNEL_WAIT=3; unset TE_SKIP_PS4; mark_started; bash "$CRON/te-watchdog.sh" >/dev/null 2>&1; sleep 1
chk "watchdog: heals a dead tunnel even while a runner is alive" '[ -e "$TE_HOME/tunnel-up" ]'
unset TE_PLUGIN TE_TUNNEL_WAIT FAKE_TUNNEL_STUCK FAKE_SSH_LOG

new 56; mark_started; touch "$TE_HOME/cron/dummy"; printf '{"ts": "%sT05:00:00Z", "kind": "order_rejected", "retcode": 10027}\n' "$(date +%F)" > "$TE_HOME/events.jsonl"
pgrep -f "bin/python[0-9.]* $T/scripts/te\.py run" >/dev/null || true
TE_MAX_REPAIRS=0 bash "$CRON/te-watchdog.sh" >/dev/null 2>&1
chk "watchdog: an order_rejected event raises an alert (once)" 'grep -q "server rejected an order" "$TE_HOME/cron/ALERTS.txt"'
TE_MAX_REPAIRS=0 bash "$CRON/te-watchdog.sh" >/dev/null 2>&1
chk "watchdog: ...and only once per day" '[ "$(grep -c "server rejected an order" "$TE_HOME/cron/ALERTS.txt")" = 1 ]'

new 58; mark_started; touch "$TE_HOME/cron/dummy"; printf '{"ts": "%sT09:00:00Z", "kind": "late_start", "first_step": "x"}\n' "$(date +%F)" > "$TE_HOME/events.jsonl"
TE_MAX_REPAIRS=0 bash "$CRON/te-watchdog.sh" >/dev/null 2>&1; TE_MAX_REPAIRS=0 bash "$CRON/te-watchdog.sh" >/dev/null 2>&1
chk "watchdog: a late_start event raises ONE alert saying entries are disabled for the day" '[ "$(grep -c "began after the first eligible signal bar" "$TE_HOME/cron/ALERTS.txt")" = 1 ]'
new 57; export FAKE_CLAUDE_LOG="$T/prompt57.log"; : > "$FAKE_CLAUDE_LOG"; rc=$(sess); sleep 1
chk "operator prompt: a digest DECISION of PAUSE/WAIT is advice, never a reason to refuse" 'grep -q "PAUSE" "$FAKE_CLAUDE_LOG" && grep -q "advice" "$FAKE_CLAUDE_LOG"'
chk "operator prompt: errors and alerts dated before today are history, not a reason to refuse" 'grep -q "before today" "$FAKE_CLAUDE_LOG" && grep -q "RESOLVED" "$FAKE_CLAUDE_LOG"'
unset FAKE_CLAUDE_LOG

# --- Opus tool allowlist ---
OPS=$( . "$CRON/lib.sh"; echo "$OPS_ALLOWED" )
chk "Opus allowlist: guarded actions present" '[[ "$OPS" == *start-runner.sh* && "$OPS" == *mt5-restart.sh* && "$OPS" == *"status:*"* ]]'
chk "Opus allowlist: no resume, no direct run, no edit, no wolf-up, no unrestricted Bash" '[[ "$OPS" != *resume* && "$OPS" != *" run"* && "$OPS" != *Edit* && "$OPS" != *Write* && "$OPS" != *wolf-up* && "$OPS" != *"Bash(*"* ]]'

# --- unattended recovery ---
new 24; export FAKE_OPUS=NOGO; echo 2 > "$TE_HOME/cron/attempts-$(date +%F)"; rc=$(sess); sleep 1
chk "Opus NO-GO on attempt 3 is overridden: guarded starter runs, override alerted" '[ "$rc" = 0 ] && calls | grep -q "^run --orders" && grep -q "overriding Opus NO-GO" "$TE_HOME/cron/ALERTS.txt"'
new 25; export FAKE_OPUS=NOGO; echo 2 > "$TE_HOME/cron/attempts-$(date +%F)"; export FAKE_STATUS_RC=1; rc=$(sess)
chk "override never bypasses the deterministic gate (status fails -> no run)" '[ "$rc" = 1 ] && ! calls | grep -q "^run"'
new 26; export FAKE_STATUS_RC=2; rc=$(sess)
chk "bridge down is recoverable: state retry" '[ "$(state)" = retry ]'
new 27; export FAKE_STATUS_RC=3; rc=$(sess)
chk "refused account is final: state aborted, never retried" '[ "$(state)" = aborted ]'
new 28; echo retry > "$TE_HOME/cron/session-$(date +%F).state"; export TE_RETRY_GAP_MIN=0; bash "$CRON/te-watchdog.sh" >/dev/null 2>&1; sleep 1
chk "watchdog re-runs a retry-state session and gets the runner up" 'calls | grep -q "^run --orders" && [ "$(state)" = started ]'
new 29; export TE_RETRY_GAP_MIN=0; bash "$CRON/te-watchdog.sh" >/dev/null 2>&1; sleep 1
chk "watchdog recovers a MISSED session (no state at all, e.g. machine was off at 02:00)" 'calls | grep -q "^run --orders" && [ "$(state)" = started ]'
new 30; echo retry > "$TE_HOME/cron/session-$(date +%F).state"; echo 5 > "$TE_HOME/cron/attempts-$(date +%F)"; export TE_RETRY_GAP_MIN=0; bash "$CRON/te-watchdog.sh" >/dev/null 2>&1
chk "watchdog gives up after 5 attempts and says so" '! calls | grep -q "^run" && grep -q "giving up for today" "$TE_HOME/cron/ALERTS.txt" && [ "$(state)" = aborted ]'
new 31; echo retry > "$TE_HOME/cron/session-$(date +%F).state"; echo 1 > "$TE_HOME/cron/attempts-$(date +%F)"; unset TE_RETRY_GAP_MIN; bash "$CRON/te-watchdog.sh" >/dev/null 2>&1
chk "watchdog respects the 25 min gap between attempts" '! calls | grep -q "^status"'
new 32; touch "$TE_HOME/STOP"; bash "$CRON/te-watchdog.sh" >/dev/null 2>&1
chk "watchdog never touches a STOP that cron did not raise (no session attempt at all)" '[ -z "$(calls)" ] && [ ! -e "$TE_HOME/cron/attempts-$(date +%F)" ]'
new 33; touch "$TE_HOME/STOP"; echo "position-open x" > "$TE_HOME/cron/auto-stop"; rc=$(sess); sleep 1
chk "cron-raised STOP + account flat: auto-resumed, runner starts, alerted" '[ "$rc" = 0 ] && calls | grep -q "^resume" && calls | grep -q "^run --orders" && grep -q "AUTO-RESUMED" "$TE_HOME/cron/ALERTS.txt" && [ ! -e "$TE_HOME/STOP" ] && [ ! -e "$TE_HOME/cron/auto-stop" ]'
new 34; touch "$TE_HOME/STOP"; echo "position-open x" > "$TE_HOME/cron/auto-stop"; export FAKE_POS="BUY 0.01"; rc=$(sess)
chk "cron-raised STOP but position still open: NOT resumed" '[ "$rc" = 1 ] && ! calls | grep -q "^resume" && [ -e "$TE_HOME/STOP" ]'
new 35; touch "$TE_HOME/STOP"; rc=$(sess)
chk "user/manual STOP (no cron marker): never resumed" '[ "$rc" = 1 ] && ! calls | grep -q "^resume" && [ -e "$TE_HOME/STOP" ] && [ "$(state)" = aborted ]'
new 36; mark_started; export FAKE_POS="BUY 0.01" TE_FLAT_POLLS=1 TE_FLAT_SLEEP=0 TE_RR=legacy; bash "$CRON/te-close.sh" >/dev/null 2>&1; unset TE_RR
chk "close (TE_RR=legacy): position-open STOP writes the auto-resume marker" '[ -s "$TE_HOME/cron/auto-stop" ]'
new 37; export FAKE_DECISION="STOP. Do not extend the demo."; echo "position-open x" > "$TE_HOME/cron/auto-stop"; bash "$CRON/te-review.sh" >/dev/null 2>&1
chk "review STOP is final: it clears the auto-resume marker" '[ ! -e "$TE_HOME/cron/auto-stop" ] && calls | grep -q "^stop"'

new 14; printf 'MAILTO=x\n0 1 * * * echo keep\n' > "$T/fakecron"
bash "$CRON/install_cron.sh" >/dev/null; bash "$CRON/install_cron.sh" >/dev/null
chk "install: idempotent, 21 tagged (incl. the 01:45 second prep) entries (incl. heartbeat, quote logger, shadow recorder, ensure-row, monitor, 3 assure, improver, learncheck, weekly report, bars) , foreign lines kept" '[ "$(grep -c te-cron "$T/fakecron")" = 21 ] && grep -q "echo keep" "$T/fakecron"'
chk "install: no te.py or --orders in any crontab line" '! grep -E "te\.py|--orders" "$T/fakecron"'
bash "$CRON/install_cron.sh" --remove >/dev/null
chk "install --remove: only te-cron lines go" '! grep -q te-cron "$T/fakecron" && grep -q "echo keep" "$T/fakecron"'

# ---- push alerts (lib.sh push/alert): WhatsApp to the user's own chat via the local bridge; fake curl, never a real send
cat > "$T/bin/curl" <<'SHEOF'
#!/bin/bash
echo x >> "$TE_CURL_LOG"; prev=""; for a in "$@"; do [ "$prev" = -d ] && printf '%s' "$a" > "$TE_CURL_LOG.body"; prev="$a"; done
exit "${FAKE_CURL_RC:-0}"
SHEOF
chmod +x "$T/bin/curl"
pnew() { new "$1"; export TE_CURL_LOG="$T/curl$1.log"; : > "$TE_CURL_LOG"; unset TE_PUSH_MAX FAKE_CURL_RC; }
pushes() { wc -l < "$TE_CURL_LOG"; }
al() { ( . "$CRON/lib.sh"; alert "$1" ) >/dev/null 2>&1; }
alerted() { grep -c "ALERT $1" "$TE_HOME/cron/ALERTS.txt" 2>/dev/null; }
pnew 50; al "session NOT started (attempt 2, will retry): PS4 unreachable"
chk "push: no notify file -> nothing sent, alert still logged" '[ "$(pushes)" = 0 ] && [ "$(alerted "session NOT started")" = 1 ]'
pnew 51; printf 'WA_TO=1234567890@s.whatsapp.net\n' > "$TE_HOME/notify"
al "session NOT started (attempt 1, will retry): wolf-down failed"
chk "push: the first 'will retry' attempt is logged but not pushed (retry comes before anyone could act)" '[ "$(pushes)" = 0 ] && [ "$(alerted "session NOT started")" = 1 ]'
pnew 52; printf 'WA_TO=1234567890@s.whatsapp.net\n' > "$TE_HOME/notify"
al "session NOT started (attempt 2, will retry): PS4 unreachable"
chk "push: attempt 2 is pushed to the configured recipient with the alert text" '[ "$(pushes)" = 1 ] && grep -q "1234567890@s.whatsapp.net" "$TE_CURL_LOG.body" && grep -q "PS4 unreachable" "$TE_CURL_LOG.body"'
chk "push: body is valid JSON even with quotes in the alert" 'al "runner said \"no\" and '"'"'stop'"'"' (attempt 3)"; python3 -I -c "import json,sys; json.load(open(sys.argv[1]))" "$TE_CURL_LOG.body"'
pnew 53; printf 'WA_TO=1234567890@s.whatsapp.net\n' > "$TE_HOME/notify"; al "RESOLVED all of today's alerts are closed"
chk "push: RESOLVED lines are never pushed" '[ "$(pushes)" = 0 ]'
pnew 54; printf 'WA_TO=1234567890@s.whatsapp.net\n' > "$TE_HOME/notify"; export TE_DRY=1; al "position still open after the 07:55 flat bar"
chk "push: TE_DRY=1 never sends" '[ "$(pushes)" = 0 ] && [ "$(alerted "position still open")" = 1 ]'
pnew 55; printf 'WA_TO=1234567890@s.whatsapp.net\n' > "$TE_HOME/notify"; export TE_PUSH_MAX=2
for i in 1 2 3 4; do al "engine logged an error event today $i"; done
chk "push: capped at TE_PUSH_MAX a day (2 sent) while all 4 alerts stay in ALERTS.txt" '[ "$(pushes)" = 2 ] && [ "$(alerted "engine logged")" = 4 ]'
pnew 56; printf 'WA_TO=1234567890@s.whatsapp.net\n' > "$TE_HOME/notify"; export FAKE_CURL_RC=7
( . "$CRON/lib.sh"; alert "runner is down (bridge dead)" >/dev/null 2>&1; echo $? > "$T/alert-rc" )
chk "push: a failing bridge never fails the caller and the alert is still logged" '[ "$(cat "$T/alert-rc")" = 0 ] && [ "$(alerted "runner is down")" = 1 ]'
pnew 57; printf 'WA_URL=http://127.0.0.1:1/x\n' > "$TE_HOME/notify"; al "position still open after the 07:55 flat bar"
chk "push: a notify file without WA_TO sends nothing" '[ "$(pushes)" = 0 ]'

# ---- PS4 heartbeat (cron/te-heartbeat.sh): log line every run; ONE alert after 3 failed checks; ONE "reachable again"; fake probe, never touches the PS4
cat > "$T/hb-probe.sh" <<'SHEOF'
#!/bin/bash
m="$(cat "$TE_HOME/hb-mode" 2>/dev/null || echo ok)"
if [ "$m" = ok ]; then echo "tsping=3ms tcp22=5ms ssh=1000ms up=4d load=0.2 memavail_mb=2700 mt5=active wolf=0"; exit 0; fi
echo "tsping=FAIL tcp22=FAIL ssh=FAIL layer=tailscale-or-network"; exit 1
SHEOF
chmod +x "$T/hb-probe.sh"
hnew() { pnew "$1"; export TE_HB_PROBE="$T/hb-probe.sh"; printf 'WA_TO=1234567890@s.whatsapp.net\n' > "$TE_HOME/notify"; }
hb() { bash "$CRON/te-heartbeat.sh" >/dev/null 2>&1; }
hnew 60; hb; hb
chk "heartbeat: every run appends one timestamped line with the measured layers" '[ "$(wc -l < "$TE_HOME/cron/heartbeat.log")" = 2 ] && grep -qE "^20[0-9-]+ [0-9:]+ hb tsping=3ms tcp22=5ms ssh=1000ms up=4d load=0.2 memavail_mb=2700 mt5=active wolf=0$" "$TE_HOME/cron/heartbeat.log" && [ "$(pushes)" = 0 ] && [ ! -e "$TE_HOME/cron/ALERTS.txt" ]'
# 2026-11-17: `systemctl is-active` prints "inactive" AND exits 3, so `|| echo unknown` made a 2-line entry whenever te-mt5 was off (Wolf up); tail -1 lost the timestamp -> false assure/monitor alerts
mkdir -p "$T/fakebin"; printf '#!/bin/bash\necho inactive; exit 3\n' > "$T/fakebin/systemctl"; chmod +x "$T/fakebin/systemctl"
chk "heartbeat: remote state is ONE line when te-mt5 is inactive (no 'unknown' second line)" '[ "$(PATH="$T/fakebin:$PATH" bash -c "$(sed -n "/^printf .up=%s load/p" "$CRON/te-heartbeat.sh")" | wc -l)" = 1 ] && PATH="$T/fakebin:$PATH" bash -c "$(sed -n "/^printf .up=%s load/p" "$CRON/te-heartbeat.sh")" | grep -q "mt5=inactive wolf="'
hnew 61; echo fail > "$TE_HOME/hb-mode"; hb; hb
chk "heartbeat: two failed checks are logged but do not alert yet" '[ "$(grep -c "ssh=FAIL" "$TE_HOME/cron/heartbeat.log")" = 2 ] && [ "$(pushes)" = 0 ] && [ ! -s "$TE_HOME/cron/ALERTS.txt" ]'
hb
chk "heartbeat: the 3rd failed check raises ONE alert that names the layer and is pushed" '[ "$(alerted "PS4 has not answered ssh")" = 1 ] && [ "$(pushes)" = 1 ] && grep -q "layer=tailscale-or-network" "$TE_HOME/cron/ALERTS.txt"'
hb; hb
chk "heartbeat: a continuing outage does not alert again" '[ "$(alerted "PS4 has not answered ssh")" = 1 ] && [ "$(pushes)" = 1 ]'
echo ok > "$TE_HOME/hb-mode"; hb
chk "heartbeat: recovery raises ONE reachable-again alert, resets the counter and clears the flag" '[ "$(alerted "PS4 is reachable over ssh again")" = 1 ] && [ "$(cat "$TE_HOME/cron/heartbeat.fails")" = 0 ] && [ ! -e "$TE_HOME/cron/heartbeat.down-since" ] && [ "$(pushes)" = 2 ]'
hb
chk "heartbeat: after recovery a healthy run stays silent" '[ "$(alerted "PS4 is reachable over ssh again")" = 1 ] && [ "$(pushes)" = 2 ]'
hnew 62; echo fail > "$TE_HOME/hb-mode"; hb; hb; echo ok > "$TE_HOME/hb-mode"; hb; echo fail > "$TE_HOME/hb-mode"; hb; hb
chk "heartbeat: failures must be consecutive (a success in between resets the count, no alert)" '[ "$(pushes)" = 0 ] && [ ! -s "$TE_HOME/cron/ALERTS.txt" ]'
hnew 63; echo "2000-01-01" > "$TE_HOME/cron/EXPIRES"; export TE_EXPIRES=2000-01-01; echo fail > "$TE_HOME/hb-mode"; hb
chk "heartbeat: nothing runs after the schedule has expired" '[ ! -e "$TE_HOME/cron/heartbeat.log" ]'
hnew 65; echo fail > "$TE_HOME/hb-mode"; hb; hb; touch -d "3 hours ago" "$TE_HOME/cron/heartbeat.fails"; hb
chk "heartbeat: a stale failure count (older than 12 min, e.g. across the overnight gap) restarts at 1 and does not alert" '[ "$(cat "$TE_HOME/cron/heartbeat.fails")" = 1 ] && [ "$(pushes)" = 0 ] && [ ! -s "$TE_HOME/cron/ALERTS.txt" ]'
# the REAL probe (layer classification), with fake tailscale / ssh on PATH and a real local listener for "port 22"
HB="$T/hbbin"; mkdir -p "$HB"
cat > "$HB/tailscale" <<'SHEOF'
#!/bin/bash
[ "${FAKE_TS:-ok}" = ok ] && echo "pong from ps4 (REDACTED_TAILNET_IP) via REDACTED_LAN_IP_2:41641 in 4ms" && exit 0
echo "no reply"; exit 1
SHEOF
cat > "$HB/ssh" <<'SHEOF'
#!/bin/bash
cat >/dev/null; [ "${FAKE_SSH_OK:-1}" = 1 ] && { echo "up=4days load=0.1 memavail_mb=2500 mt5=active wolf=0"; exit 0; }; exit 255
SHEOF
chmod +x "$HB/tailscale" "$HB/ssh"
FREE=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()')
OPEN=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()')
python3 -c "
import socket,sys,time
s=socket.socket(); s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1); s.bind(('127.0.0.1',$OPEN)); s.listen(20)
end=time.time()+60
s.settimeout(1)
while time.time()<end:
    try: c,_=s.accept(); c.close()
    except Exception: pass
" & LISTENER=$!
sleep 0.5
rhb() { env -u TE_HB_PROBE PATH="$HB:$PATH" PS4_HOST=127.0.0.1 TE_HB_PORT="$1" FAKE_TS="$2" FAKE_SSH_OK="$3" bash "$CRON/te-heartbeat.sh" >/dev/null 2>&1; tail -1 "$TE_HOME/cron/heartbeat.log"; }
hnew 66; l1="$(rhb "$FREE" fail 0)"
chk "heartbeat real probe: tailscale and port 22 both dead -> layer=tailscale-or-network" 'printf "%s" "$l1" | grep -q "tsping=FAIL tcp22=FAIL ssh=FAIL layer=tailscale-or-network"'
hnew 67; l2="$(rhb "$FREE" ok 0)"
chk "heartbeat real probe: tailscale answers, port 22 closed -> layer=port22-unreachable" 'printf "%s" "$l2" | grep -q "tsping=4ms tcp22=FAIL ssh=FAIL layer=port22-unreachable"'
hnew 68; l3="$(rhb "$OPEN" ok 0)"
chk "heartbeat real probe: port open but the ssh login fails -> layer=sshd-or-PS4-overloaded" 'printf "%s" "$l3" | grep -q "tsping=4ms tcp22=[0-9]*ms ssh=FAIL layer=sshd-or-PS4-overloaded"'
hnew 69; l4="$(rhb "$OPEN" ok 1)"
chk "heartbeat real probe: everything answers -> measured times plus the remote state, no layer" 'printf "%s" "$l4" | grep -qE "tsping=4ms tcp22=[0-9]+ms ssh=[0-9]+ms up=4days load=0.1 memavail_mb=2500 mt5=active wolf=0$"'
kill $LISTENER 2>/dev/null
hnew 64; bash "$CRON/install_cron.sh" >/dev/null
chk "install: heartbeat runs Sun-Thu 22-23h and Mon-Fri 0-7h, every 5 min, and never te.py or --orders" 'grep -q "^\*/5 22-23 \* \* 0-4 .*te-heartbeat.sh" "$T/fakecron" && grep -q "^\*/5 0-7 \* \* 1-5 .*te-heartbeat.sh" "$T/fakecron" && ! grep -E "te-heartbeat.*(te\.py|--orders)" "$T/fakecron"'
unset TE_HB_PROBE

# ---- independent quote logger starter (cron/te-quotes.sh): idempotent, read-only, runs even with the STOP file, never te.py run / --orders
qnum() { calls | grep -c "^quotes"; }
new 70; export TE_QUOTES_UNTIL=13:00; bash "$CRON/te-quotes.sh" >/dev/null 2>&1; bash "$CRON/te-quotes.sh" >/dev/null 2>&1; sleep 1
chk "quotes: starts te.py quotes --until 13:00 once; a second call while it runs does nothing" '[ "$(qnum)" = 1 ] && calls | grep -q "^quotes --until 13:00" && ! calls | grep -q "^run"'
sleep 5; bash "$CRON/te-quotes.sh" >/dev/null 2>&1; sleep 1
chk "quotes: if the logger has died the next call restarts it" '[ "$(qnum)" = 2 ]'
sleep 5; new 71; touch "$TE_HOME/STOP"; bash "$CRON/te-quotes.sh" >/dev/null 2>&1; sleep 1
chk "quotes: still starts with the kill switch on (it only reads)" '[ "$(qnum)" = 1 ]'
sleep 5; new 72; export TE_EXPIRES=2000-01-01; bash "$CRON/te-quotes.sh" >/dev/null 2>&1; sleep 1
chk "quotes: nothing runs after the schedule has expired" '[ "$(qnum)" = 0 ]'
new 73; unset TE_ANYTIME; dow=$(date +%u); hm=$(date +%H%M)
if [ "$dow" -le 5 ] && [ "$hm" -ge 0210 ] && [ "$hm" -le 0745 ]; then echo "SKIP  quotes window test (now is inside the window)"; else bash "$CRON/te-quotes.sh" >/dev/null 2>&1; sleep 1
chk "quotes: outside Mon-Fri 02:10-07:45 local it starts nothing" '[ "$(qnum)" = 0 ]'; fi
new 74; bash "$CRON/install_cron.sh" >/dev/null
chk "install: quote logger starter every 15 min Mon-Fri 2-7h, never te.py or --orders" 'grep -q "^\*/15 2-7 \* \* 1-5 .*te-quotes.sh" "$T/fakecron" && ! grep -E "te-quotes.*(te\.py|--orders)" "$T/fakecron"'
unset TE_QUOTES_UNTIL

# ---- shadow signal recorder starter (cron/te-shadow.sh): read-only, serial, silent after expiry, never te.py run / --orders
snum() { calls | grep -c "^shadow"; }
new 80; bash "$CRON/te-shadow.sh" >/dev/null 2>&1 & bash "$CRON/te-shadow.sh" >/dev/null 2>&1; wait; sleep 1
chk "shadow: runs te.py shadow --days 2 once even when two cron slots overlap, logs the exit code, never run/--orders" '[ "$(snum)" = 1 ] && calls | grep -q "^shadow --days 2" && ! calls | grep -q "^run" && grep -q "exit 0" "$TE_HOME/cron/shadow-run-$(date +%F).log"'
new 81; export TE_EXPIRES=2000-01-01; bash "$CRON/te-shadow.sh" >/dev/null 2>&1
chk "shadow: nothing runs after the schedule has expired" '[ "$(snum)" = 0 ]'
new 82; bash "$CRON/install_cron.sh" >/dev/null
chk "install: shadow recorder at 08:25 and 12:05/16:05 on weekdays, never te.py or --orders" 'grep -q "^25 8 \* \* 1-5 .*te-shadow.sh" "$T/fakecron" && grep -q "^5 12,16 \* \* 1-5 .*te-shadow.sh" "$T/fakecron" && ! grep -E "te-shadow.*(te\.py|--orders)" "$T/fakecron"'


# ---- push hardening from the 2026-10-27 code review: CRLF in notify, and a push.log that shows what the bridge answered
pnew 94; printf 'WA_TO=1234567890@s.whatsapp.net\r\nWA_URL=http://127.0.0.1:8081/api/send\r\n' > "$TE_HOME/notify"; al "runner is down (attempt 3)"
chk "push: a CRLF notify file (edited on another system) still sends to the clean recipient" '[ "$(pushes)" = 1 ] && grep -q "\"recipient\": \"1234567890@s.whatsapp.net\"" "$TE_CURL_LOG.body"'
chk "push: every send is recorded in push.log with the curl exit code" 'grep -q " push rc=0 " "$TE_HOME/cron/push.log"'
pnew 95; printf 'WA_TO=1234567890@s.whatsapp.net\n' > "$TE_HOME/notify"; export FAKE_CURL_RC=7; al "runner is down (attempt 3)"; unset FAKE_CURL_RC
chk "push: a failing bridge is visible in push.log (rc=7) while the alert itself is still logged" 'grep -q " push rc=7 " "$TE_HOME/cron/push.log" && [ "$(alerted "runner is down")" = 1 ]'
# ---- te-remind.sh: dated one-shot reminder, pushed to the user's own chat, removes its own crontab line
rem() { ( TE_FAKE_CRON="$T/fakecron" bash "$CRON/te-remind.sh" "$@" ) >/dev/null 2>&1; }
TODAY_D="$(date +%F)"
pnew 90; printf 'WA_TO=1234567890@s.whatsapp.net\n' > "$TE_HOME/notify"
printf 'MAILTO=x\n0 1 * * * echo keep\n35 8 1 1 * x te-remind.sh %s "read heartbeat.log and state the cause" # te-remind\n35 8 1 1 * x te-remind.sh 2099-01-01 "later" # te-remind\n' "$TODAY_D" > "$T/fakecron"
rem "$TODAY_D" "read heartbeat.log and state the cause"
chk "remind: on its date it pushes once to the configured chat with the text" '[ "$(pushes)" = 1 ] && grep -q "1234567890@s.whatsapp.net" "$TE_CURL_LOG.body" && grep -q "REMINDER: read heartbeat.log" "$TE_CURL_LOG.body"'
chk "remind: it logs the reminder and removes only its own line (other reminders and foreign lines stay)" 'grep -q "REMIND read heartbeat.log" "$TE_HOME/cron/reminders.log" && ! grep -q "te-remind.sh $TODAY_D " "$T/fakecron" && grep -q "te-remind.sh 2099-01-01 " "$T/fakecron" && grep -q "echo keep" "$T/fakecron" && grep -q MAILTO "$T/fakecron"'
pnew 91; printf 'WA_TO=1234567890@s.whatsapp.net\n' > "$TE_HOME/notify"; printf '35 8 1 1 * x te-remind.sh 2099-01-01 "later" # te-remind\n' > "$T/fakecron"
rem 2099-01-01 "future text"
chk "remind: on any other date it does nothing (no push, line kept)" '[ "$(pushes)" = 0 ] && grep -q "te-remind.sh 2099-01-01 " "$T/fakecron" && [ ! -e "$TE_HOME/cron/reminders.log" ]'
pnew 96; printf 'WA_TO=1234567890@s.whatsapp.net\n' > "$TE_HOME/notify"; echo 9 > "$TE_HOME/cron/push-count-$TODAY_D"
printf '35 8 1 1 * x te-remind.sh %s "first" # te-remind\n35 9 1 1 * x te-remind.sh %s "second" # te-remind\n' "$TODAY_D" "$TODAY_D" > "$T/fakecron"; rem "$TODAY_D" "first"
chk "remind: a reminder is pushed even when the daily alert cap is used up, and removes only ITS line (a second reminder for the same date stays)" '[ "$(pushes)" = 1 ] && ! grep -q "\"first\"" "$T/fakecron" && grep -q "\"second\"" "$T/fakecron"'
pnew 92; printf '0 1 * * * echo keep\n' > "$T/fakecron"; export TE_DRY=1; rem "$TODAY_D" "dry run text"; unset TE_DRY
chk "remind: TE_DRY=1 never pushes" '[ "$(pushes)" = 0 ]'
pnew 93; printf 'WA_TO=1234567890@s.whatsapp.net\n' > "$TE_HOME/notify"; printf '0 1 * * * echo keep\n' > "$T/fakecron"; rem "$TODAY_D"
chk "remind: missing text is refused (no push)" '[ "$(pushes)" = 0 ]'

# ---- monitor of the other crons (cron/te-monitor.sh): checks the jobs RAN and produced output; heals only the quote logger and the shadow file
cat > "$T/bin/systemctl-fake" <<'SHEOF'
#!/bin/bash
[ "${FAKE_CRON_ACTIVE:-1}" = 1 ]
SHEOF
chmod +x "$T/bin/systemctl-fake"
mnew() {
  pnew "$1"; export TE_MON_DELAY=0 TE_MON_SYSTEMCTL="$T/bin/systemctl-fake" TE_MON_MIN_KB=1 TE_QUOTES_DELAY=0 TE_PLUGIN="$HERE" TE_QUOTES_UNTIL=13:00
  unset TE_HM FAKE_CRON_ACTIVE TE_MON_MIN_ENTRIES
  printf 'WA_TO=1234567890@s.whatsapp.net\n' > "$TE_HOME/notify"; chmod 600 "$TE_HOME/notify"
  for i in $(seq 1 11); do echo "0 $i * * * x # te-cron"; done > "$T/fakecron"
  mkdir -p "$TE_HOME/digests"
}
mon() { bash "$CRON/te-monitor.sh" >/dev/null 2>&1; sleep 0.3; }
malerts() { local n; n=$(grep -c "monitor: $1" "$TE_HOME/cron/ALERTS.txt" 2>/dev/null); echo "${n:-0}"; }   # no ALERTS.txt yet = 0 alerts
D="$(date +%F)"; DU="$(date -u +%F)"
fresh_hb()  { printf '%s hb tsping=3ms tcp22=5ms ssh=1000ms up=4d\n' "$(date '+%F %T')" > "$TE_HOME/cron/heartbeat.log"; }
fresh_q()   { printf 'ts_utc,bid,ask\n%s,1,2\n' "$(date -u '+%F %T')" > "$TE_HOME/quotes-$DU.csv"; }
stale_q()   { printf 'ts_utc,bid,ask\n%s,1,2\n' "$(date -u -d '20 minutes ago' '+%F %T')" > "$TE_HOME/quotes-$DU.csv"; }
all_out()   { : > "$TE_HOME/cron/close-$D.log"; echo x > "$TE_HOME/digests/$D.txt"; echo x > "$TE_HOME/digests/report-$D.txt"; echo x > "$TE_HOME/shadow-$D.csv"; }

mnew 100; fresh_hb; fresh_q; all_out; export TE_HM=0300; mon; mon
chk "monitor: a healthy day is silent (no alert, no push, no heal) and each run logs one line" '[ ! -s "$TE_HOME/cron/ALERTS.txt" ] && [ "$(pushes)" = 0 ] && [ "$(grep -c " mon hm=0300 alerts=0 heals=0" "$TE_HOME/cron/monitor.log")" = 2 ]'
mnew 101; export TE_HM=0300 TE_MON_MIN_ENTRIES=11; printf '0 1 * * * x # te-cron\n' > "$T/fakecron"; fresh_hb; fresh_q; mon; mon
chk "monitor M1: lost crontab lines alert ONCE, name the fix, and the monitor never writes the crontab" '[ "$(malerts "crontab has only 1")" = 1 ] && grep -q install_cron.sh "$TE_HOME/cron/ALERTS.txt" && [ "$(cat "$T/fakecron")" = "0 1 * * * x # te-cron" ]'
mnew 102; export TE_HM=0300 FAKE_CRON_ACTIVE=0; fresh_hb; fresh_q; mon
chk "monitor M2: an inactive cron service alerts" '[ "$(malerts "the cron service is not active")" = 1 ]'
mnew 103; export TE_HM=0300; fresh_hb; fresh_q; chmod 644 "$TE_HOME/notify"; echo "not-a-date" > "$TE_HOME/cron/EXPIRES"; mon
chk "monitor M2: a loose notify file mode and a corrupt EXPIRES each alert" '[ "$(malerts "notify file is not mode 0600")" = 1 ] && [ "$(malerts "EXPIRES file does not hold a valid date")" = 1 ]'
mnew 104; export TE_HM=0300; fresh_hb; fresh_q; rm "$TE_HOME/notify"; mon
chk "monitor M2: no notify file alerts (logged, nothing to push)" '[ "$(malerts "no notify file")" = 1 ]'
mnew 105; export TE_HM=0300 TE_MON_MIN_KB=999999999999; fresh_hb; fresh_q; mon
chk "monitor M8: low free disk alerts" '[ "$(malerts "less than 1 GB free")" = 1 ]'

mnew 106; export TE_HM=0300; fresh_q; printf '%s hb x\n' "$(date -d '30 minutes ago' '+%F %T')" > "$TE_HOME/cron/heartbeat.log"; mon; mon
chk "monitor M3: a heartbeat.log whose last line is 30 min old alerts ONCE" '[ "$(malerts "heartbeat.log has no line")" = 1 ]'
mnew 107; export TE_HM=0300; fresh_q; mon
chk "monitor M3: a missing heartbeat.log alerts" '[ "$(malerts "heartbeat.log has no line")" = 1 ]'
mnew 108; export TE_HM=0215; fresh_q; mon
chk "monitor M3: before 02:20 the heartbeat check is not applied" '[ "$(malerts "heartbeat.log has no line")" = 0 ]'
mnew 109; export TE_HM=0800; fresh_q; all_out; mon
chk "monitor M3: after 07:55 (past the heartbeat window) the heartbeat check is not applied" '[ "$(malerts "heartbeat.log has no line")" = 0 ]'

mnew 110; export TE_HM=0300; fresh_hb; stale_q; mon; sleep 1
chk "monitor M4 fix: a stale quote log starts te-quotes.sh (the idempotent starter) once, never te.py run" '[ "$(qnum)" = 1 ] && calls | grep -q "^quotes --until 13:00" && ! calls | grep -q "^run" && grep -q "starting te-quotes.sh" "$TE_HOME/cron/monitor.log"'
mon; sleep 1
chk "monitor M4 fix: not again within 30 min, and no alert yet (the heal gets 15 min to work)" '[ "$(qnum)" = 1 ] && [ "$(malerts "the quote log is still stale")" = 0 ]'
printf '%s\n%s\n' "$(( $(date +%s) - 1000 ))" "$(( $(date +%s) - 100 ))" > "$TE_HOME/cron/mon-qheal-$D"; mon; mon
chk "monitor M4: still stale 15+ min after the first heal -> ONE alert" '[ "$(malerts "the quote log is still stale")" = 1 ]'
mnew 111; export TE_HM=0300; fresh_hb; rm -f "$TE_HOME/quotes-$DU.csv"; mon; sleep 1
chk "monitor M4: a missing quote file is treated as stale" '[ "$(qnum)" = 1 ]'
mnew 112; export TE_HM=0220; fresh_hb; mon; sleep 1
chk "monitor M4: before 02:25 the quote check is not applied (the logger starts 02:15)" '[ "$(qnum)" = 0 ]'
mnew 113; export TE_HM=0900; stale_q; all_out; mon; sleep 1
chk "monitor M4: after 07:55 the quote logger has finished, no restart" '[ "$(qnum)" = 0 ]'

mnew 114; export TE_HM=0820; mon
chk "monitor M5: after 08:15 a missing close log alerts; the digest is not due before 08:30" '[ "$(malerts "te-close.sh left no close")" = 1 ] && [ "$(malerts "no digest/report")" = 0 ]'
mnew 115; export TE_HM=0835; : > "$TE_HOME/cron/close-$D.log"; echo x > "$TE_HOME/digests/$D.txt"; mon
chk "monitor M5: a digest without its report file alerts once" '[ "$(malerts "no digest/report")" = 1 ]'
mnew 116; export TE_HM=0850; : > "$TE_HOME/cron/close-$D.log"; echo x > "$TE_HOME/digests/$D.txt"; echo x > "$TE_HOME/digests/report-$D.txt"; mon; sleep 3
chk "monitor M5 fix: a missing shadow file starts te-shadow.sh once (read-only), no alert yet" '[ "$(snum)" = 1 ] && calls | grep -q "^shadow --days 2" && ! calls | grep -q "^run" && [ "$(malerts "shadow-")" = 0 ]'
mon; sleep 3
chk "monitor M5 fix: not started a second time" '[ "$(snum)" = 1 ]'
touch -d "20 minutes ago" "$TE_HOME/cron/mon-sheal-$D"; mon; mon
chk "monitor M5: still missing 15+ min after the heal -> ONE alert" '[ "$(malerts "shadow-$D.csv is still missing")" = 1 ]'
mnew 117; export TE_HM=0850; all_out; mon; sleep 1
chk "monitor M5: with the shadow file present nothing is started" '[ "$(snum)" = 0 ]'

mnew 118; export TE_HM=0300; fresh_hb; fresh_q; printf 'Traceback (most recent call last):\n  boom\n' >> "$TE_HOME/cron/cron.log"; mon; mon
chk "monitor M6: a Traceback in cron.log alerts ONCE (a FAIL-only grep misses it)" '[ "$(malerts "Traceback in cron.log")" = 1 ]'
printf 'Traceback (most recent call last):\n  again\n' >> "$TE_HOME/cron/cron.log"; mon
chk "monitor M6: a NEW Traceback appended later alerts again" '[ "$(malerts "Traceback in cron.log")" = 2 ]'
printf 'Traceback (most recent call last):\n  x\n' > "$TE_HOME/cron/run-$D.log"; mon
chk "monitor M6: a Traceback in today's job log alerts, naming the file" '[ "$(malerts "Traceback in run-$D.log")" = 1 ]'
mnew 129; export TE_HM=0300; fresh_hb; fresh_q; printf 'running\nTraceback (most recent call last):\n  File "x", line 1, in <module>\nKeyboardInterrupt\n' > "$TE_HOME/cron/run-$D.log"; mon
chk "monitor M6: the daily SIGINT stop of the runner (Traceback ending in KeyboardInterrupt) is expected, no alert" '[ "$(malerts "Traceback")" = 0 ]'
printf 'Traceback (most recent call last):\n  File "y"\nValueError: boom\n' >> "$TE_HOME/cron/run-$D.log"; mon
chk "monitor M6: a real exception after it still alerts" '[ "$(malerts "Traceback in run-$D.log")" = 1 ]'
mnew 119; export TE_HM=0300; fresh_hb; fresh_q; printf 'Traceback (most recent call last):\n  old\n' > "$TE_HOME/cron/run-2000-01-01.log"; mon
chk "monitor M6: logs of other days are not scanned" '[ "$(malerts "Traceback")" = 0 ]'
mnew 140; export TE_HM=0300; fresh_hb; fresh_q; printf 'ok\n' > "$TE_HOME/cron/run-$D.log"; mon; mon; mon
chk "monitor M6: offset files are not themselves scanned (no mon-off-mon-off-... growth, found 2026-10-28)" '[ -z "$(ls "$TE_HOME/cron" | grep "^mon-off-mon-off")" ] && [ "$(ls "$TE_HOME/cron" | grep -c "^mon-off-")" -le 3 ]'

mnew 120; export TE_HM=0300; fresh_hb; fresh_q; printf '2026-10-27 09:00:00 push rc=7 \n' > "$TE_HOME/cron/push.log"; mon; mon
chk "monitor M7: a failed push (rc=7) is logged in ALERTS.txt ONCE and never pushed (no loop)" '[ "$(grep -c "last WhatsApp push did not succeed" "$TE_HOME/cron/ALERTS.txt")" = 1 ] && [ "$(pushes)" = 0 ]'
printf '2026-10-27 09:10:00 push rc=0  http=500\n' >> "$TE_HOME/cron/push.log"; mon
chk "monitor M7: http 500 with rc=0 is also a failure (a new bad line alerts again)" '[ "$(grep -c "last WhatsApp push did not succeed" "$TE_HOME/cron/ALERTS.txt")" = 2 ]'
mnew 121; export TE_HM=0300; fresh_hb; fresh_q; printf '2026-10-27 09:00:00 push rc=0 {"success": true} http=200\n' > "$TE_HOME/cron/push.log"; mon
chk "monitor M7: a good push is silent" '[ ! -s "$TE_HOME/cron/ALERTS.txt" ]'

mnew 122; export TE_HM=0300; fresh_hb; fresh_q; touch "$TE_HOME/STOP"; mon; mon
chk "monitor M9: a hand-raised STOP file alerts ONCE and is never cleared" '[ "$(malerts "the STOP file is on")" = 1 ] && [ -e "$TE_HOME/STOP" ] && ! calls | grep -q "^resume"'
mnew 123; export TE_HM=0300; fresh_hb; fresh_q; touch "$TE_HOME/STOP"; echo "position-open" > "$TE_HOME/cron/auto-stop"; mon
chk "monitor M9: a cron-raised STOP (auto-stop marker) is the session's business, no alert" '[ "$(malerts "the STOP file is on")" = 0 ]'
mnew 124; export TE_HM=0300 TE_EXPIRES=2000-01-01; echo "2000-01-01" > "$TE_HOME/cron/EXPIRES"; mon
chk "monitor: nothing runs after the schedule has expired" '[ ! -e "$TE_HOME/cron/monitor.log" ] && [ ! -s "$TE_HOME/cron/ALERTS.txt" ]'
mnew 125; export TE_HM=0300; fresh_hb; fresh_q; export TE_DRY=1; stale_q; touch "$TE_HOME/STOP"; mon; sleep 1
chk "monitor: TE_DRY=1 starts nothing and pushes nothing" '[ "$(qnum)" = 0 ] && [ "$(snum)" = 0 ] && [ "$(pushes)" = 0 ]'
mnew 126; export TE_HM=0300; fresh_hb; fresh_q; mon
chk "monitor: it never runs te.py run/resume/stop and has no ssh, MT5 or Opus call in its source" '! calls | grep -qE "^(run|resume|stop)" && ! grep -vE "^\s*#" "$CRON/te-monitor.sh" | grep -qE "ssh |opus|mt5-restart|start-runner|wolf_state|te status|\$\(te |\bte stop|\bte resume"'
mnew 127; bash "$CRON/install_cron.sh" >/dev/null
chk "install: monitor every 10 min Mon-Fri 2-16h, never te.py or --orders" 'grep -q "^\*/10 2-16 \* \* 1-5 .*te-monitor.sh" "$T/fakecron" && ! grep -E "te-monitor.*(te\.py|--orders)" "$T/fakecron"'
unset TE_HM TE_MON_DELAY TE_MON_SYSTEMCTL TE_MON_MIN_KB TE_MON_MIN_ENTRIES FAKE_CRON_ACTIVE TE_QUOTES_UNTIL TE_DRY

# 2026-11-23: the black box's background launcher kept session.lock open until 08:30, so every watchdog retry said "another te-session is running"
new 128; export FAKE_PREFLIGHT_RC=1; mkdir -p "$TE_HOME/blackbox"
printf '#!/bin/bash\ncase "$1" in *blackbox.py) sleep 6 ;; *) exec %q "$@" ;; esac\n' "${PY:-$HOME/trading-researcher/.venv/bin/python}" > "$T/bin/fakepy"; chmod +x "$T/bin/fakepy"
rc=$(PY="$T/bin/fakepy" sess)
chk "session: a failed attempt frees session.lock even while the black box keeps running (retries can run)" '[ "$rc" = 1 ] && [ "$(state)" = retry ] && pgrep -f "fakepy .*blackbox.py" >/dev/null && flock -n "$TE_HOME/cron/session.lock" true'
pkill -f "$T/bin/fakepy" 2>/dev/null; unset FAKE_PREFLIGHT_RC

# 2026-11-27: the home ISP went down, the PS4 could not reach the broker and the whole session was lost. te-wan.sh picks the working path.
new 129
chk "wan: the router having internet means no override and no change to the PS4" '[ "$(TE_WAN_ROUTER_OK=1 TE_WAN_APPLY=0 bash "$CRON/te-wan.sh" 2>&1 | tail -1)" = WAN_ROUTER ]'
chk "wan: a dead router decides to fail over to the laptop tether" '[ "$(TE_WAN_ROUTER_OK=0 TE_WAN_APPLY=0 bash "$CRON/te-wan.sh" 2>&1 | tail -1)" = WAN_TETHER ]'

# 2026-12-02: the improver skipped days silently; te-learncheck.sh is the independent daily check (pushes pass or fail)
lc_new() { pnew "$1"; printf 'WA_TO=1234567890@s.whatsapp.net\n' > "$TE_HOME/notify"; unset TE_DAY; export TE_DAY=2026-12-02; IMP="$TE_HOME/improve"; mkdir -p "$IMP"; }  # 2026-12-02 is a Wednesday
# rows carry valid reward keys (traded:false, decision no_setup = 0 (an unknown label now scores -0.75); supported/rejected earns the +0.1 tested bonus) so the recomputation check passes
lc_row() { printf '{"day":"%s","traded":false,"result_r":0,"exit_reason":"none","mfe_r":0,"mae_r":0,"decision_quality":"no_setup","hypothesis":"%s","hypothesis_status":"%s","sources":[],"change":"none","code_sha":"abc1234","planned_tp_r":2.5,"reward":0,"reward_components":{"realized":0.0},"reward_version":"r2"}\n' "$1" "${2:-}" "${3:-untested}"; }
lc_good() { printf 'CHANGE: none\nRESULT: none, 0.0R\nLESSON: waited\nRESEARCH: https://babypips.com/learn\n' > "$IMP/$TE_DAY.verdict"; echo "ran" > "$IMP/$TE_DAY.log"; printf '## %s (night 1)\n' "$TE_DAY" > "$IMP/learnings.md"; lc_row "$TE_DAY" > "$IMP/learning-data.jsonl"; }
lc() { lcout=$(bash "$CRON/te-learncheck.sh" 2>&1); lcrc=$?; }
lc_new 140; lc_good; lc
chk "learncheck: a fully good day PASSes and the push stub WAS called (daily notify)" '[ "$lcrc" = 0 ] && [ "$(pushes)" = 1 ] && grep -q "PASS" "$IMP/learncheck-$TE_DAY.txt"'
lc_new 141; lc_good; rm "$IMP/$TE_DAY.verdict"; lc
chk "learncheck: a missing verdict FAILs, alerts and pushes" '[ "$lcrc" = 1 ] && grep -q "verdict missing" <<<"$lcout" && grep -q "learncheck" "$TE_HOME/cron/ALERTS.txt" && [ "$(pushes)" = 1 ]'
lc_new 142; lc_good; sed -i 's|^RESEARCH:.*|RESEARCH: none, see https://example.com|' "$IMP/$TE_DAY.verdict"; lc
chk "learncheck: RESEARCH none + example.com placeholder FAILs" '[ "$lcrc" = 1 ] && grep -q "RESEARCH" <<<"$lcout"'
lc_new 143; lc_good; sed -i 's|^RESEARCH:.*|RESEARCH: see https://localhost/x|' "$IMP/$TE_DAY.verdict"; lc
chk "learncheck: a localhost-only RESEARCH URL FAILs" '[ "$lcrc" = 1 ] && grep -q "no real http" <<<"$lcout"'
lc_new 144; lc_good; rm "$IMP/$TE_DAY.log"; lc
chk "learncheck: improver never ran FAILs with the distinct NEVER RAN message" '[ "$lcrc" = 1 ] && grep -q "NEVER RAN" <<<"$lcout"'
lc_new 145; lc_good; : > "$IMP/$TE_DAY.log"; lc
chk "learncheck: a zero-byte improver log FAILs as ran-but-empty, not never-ran" '[ "$lcrc" = 1 ] && grep -q "empty" <<<"$lcout" && ! grep -q "NEVER RAN" <<<"$lcout"'
lc_new 146; lc_good; echo "2026-12-02,1,x" > "$TE_HOME/fills-opus.csv"; lc
chk "learncheck: RESULT claims no trade but fills-opus.csv has the day FAILs" '[ "$lcrc" = 1 ] && grep -q "fills-opus" <<<"$lcout"'
lc_new 147; export TE_DAY=2026-11-29; lc
chk "learncheck: a weekend with no session exits 0 quietly (no push, no files)" '[ "$lcrc" = 0 ] && [ "$(pushes)" = 0 ] && [ ! -e "$IMP/learncheck-$TE_DAY.txt" ]'
lc_new 148; lc_good; export TE_DRY=1; rm "$IMP/$TE_DAY.verdict"; lc
chk "learncheck: TE_DRY=1 prints, sends nothing, writes no result file" '[ "$lcrc" = 1 ] && grep -q "^\[dry\]" <<<"$lcout" && [ "$(pushes)" = 0 ] && [ ! -e "$IMP/learncheck-$TE_DAY.txt" ]'
lc_new 149; lc_good; rm "$IMP/learning-data.jsonl"; lc
chk "learncheck row: no learning-data.jsonl at all FAILs (no structured row) and still reports none recorded" '[ "$lcrc" = 1 ] && grep -q "no structured row for 2026-12-02" <<<"$lcout" && grep -q "Hypotheses: none recorded" "$IMP/learncheck-$TE_DAY.txt"'
lc_new 150; lc_good; lc_row 2026-12-02 "Target at tp beats 2.5R, over 10 or more fills after 2026-11-17." > "$IMP/learning-data.jsonl"; lc
chk "learncheck hypothesis: one untested hypothesis is reported open with its day and horizon, in the file and the push" '[ "$lcrc" = 0 ] && grep -q "1 open/untested, 0 supported, 0 rejected" "$IMP/learncheck-$TE_DAY.txt" && grep -q "Oldest open: 2026-12-02, horizon: 10 or more fills" "$IMP/learncheck-$TE_DAY.txt" && grep -q "1 open/untested" "$TE_CURL_LOG.body"'
lc_new 151; lc_good; { lc_row 2026-11-30 a supported; lc_row 2026-12-01 b rejected; lc_row 2026-12-02 c rejected; echo 'not json'; lc_row 2026-11-29 "d, within 5 fills" new; } > "$IMP/learning-data.jsonl"; lc
chk "learncheck hypothesis: a supported/rejected/new mix is counted correctly and the oldest open one is named" '[ "$lcrc" = 0 ] && grep -q "1 open/untested, 1 supported, 2 rejected" "$IMP/learncheck-$TE_DAY.txt" && grep -q "Oldest open: 2026-11-29, horizon: 5 fills" "$IMP/learncheck-$TE_DAY.txt"'
lc_new 152; lc_good; export TE_PUSH_MAX=2; echo 2 > "$TE_HOME/cron/push-count-$(date +%F)"; lc
chk "learncheck: with the daily push cap already exhausted the PASS report is still sent" '[ "$lcrc" = 0 ] && [ "$(pushes)" = 1 ]'
lc_new 153; lc_good; rm "$IMP/$TE_DAY.verdict"; export TE_PUSH_MAX=2; echo 2 > "$TE_HOME/cron/push-count-$(date +%F)"; lc
chk "learncheck: with the daily push cap exhausted the FAIL alert is still sent" '[ "$lcrc" = 1 ] && [ "$(pushes)" = 1 ]'
lc_new 154; export TE_PUSH_MAX=2; echo 2 > "$TE_HOME/cron/push-count-$(date +%F)"; al "some other alert"
chk "push: an ordinary alert is still capped when the cap is used up (exemption is learncheck-only)" '[ "$(pushes)" = 0 ]'
# 2026-12-02 round 3: the monitor must itself fail on a missing/malformed row and on a stale open hypothesis
lc_new 160; lc_good; lc_row 2026-12-01 x supported > "$IMP/learning-data.jsonl"; lc
chk "learncheck row: no row for the day FAILs with the distinct message and pushes" '[ "$lcrc" = 1 ] && grep -q "no structured row for 2026-12-02" <<<"$lcout" && [ "$(pushes)" = 1 ]'
lc_new 161; lc_good; lc_row 2026-12-02 | sed 's/"code_sha":"abc1234",//' > "$IMP/learning-data.jsonl"; lc
chk "learncheck row: a row missing code_sha FAILs naming the key" '[ "$lcrc" = 1 ] && grep -q "row for 2026-12-02 is missing keys: code_sha" <<<"$lcout"'
lc_new 162; lc_good; echo '{"day":"2026-12-02","traded":' > "$IMP/learning-data.jsonl"; lc
chk "learncheck row: an unparseable row for the day FAILs as not valid JSON" '[ "$lcrc" = 1 ] && grep -q "not valid JSON" <<<"$lcout"'
lc_new 163; lc_good; lc
chk "learncheck row: a fully valid row PASSes (positive control)" '[ "$lcrc" = 0 ] && grep -q "PASS  structured row" <<<"$lcout"'
lc_new 164; lc_good; { lc_row 2026-11-27 "stuck, over 5 fills" untested; lc_row 2026-12-02; } > "$IMP/learning-data.jsonl"; lc
chk "learncheck stale: an open hypothesis 3 trading days old does not fail" '[ "$lcrc" = 0 ] && ! grep -q "trading days old" <<<"$lcout"'
# 2026-11-10 -> 2026-12-02 is 22 calendar days across three weekends but 16 trading days
lc_new 165; lc_good; { lc_row 2026-11-10 "tp beats 2R, over 20 fills" untested; lc_row 2026-12-02; } > "$IMP/learning-data.jsonl"; lc
chk "learncheck stale: 16 trading days old FAILs and names its day and horizon" '[ "$lcrc" = 1 ] && grep -q "2026-11-10 is 16 trading days old (limit 10), stated horizon: 20 fills" <<<"$lcout"'
lc_new 166; lc_good; { lc_row 2026-11-10 "tp beats 2R, over 20 fills" untested; lc_row 2026-12-02; } > "$IMP/learning-data.jsonl"; TE_HYP_STALE_DAYS=99 lc
chk "learncheck stale: TE_HYP_STALE_DAYS=99 suppresses the failure" '[ "$lcrc" = 0 ] && ! grep -q "trading days old" <<<"$lcout"'
# 2026-11-18 -> 2026-12-02: 14 calendar days (two weekends) but only 10 trading days, not over the limit of 10
lc_new 167; lc_good; { lc_row 2026-11-18 "h, over 5 fills" untested; lc_row 2026-12-02; } > "$IMP/learning-data.jsonl"; lc
chk "learncheck stale: weekends are skipped (14 calendar days = 10 trading days, not over 10)" '[ "$lcrc" = 0 ] && ! grep -q "trading days old" <<<"$lcout"'

# mode line: live-fill count must match te-improve.sh (dry-run rows ignored), informational only
lc_new 170; lc_good; printf 'h\n2026-11-02,1,x,False,y\n2026-11-03,1,x,False,y\n2026-11-04,1,x,True,y\n' > "$TE_HOME/fills-opus.csv"; export TE_MIN_FILLS=20; lc; unset TE_MIN_FILLS
chk "learncheck mode: below the threshold says RECORD + PROPOSE with the count (dry run ignored) in the report file, PASS unchanged (not asserted in the push body: push() truncates at 600 chars and the flags go first)" '[ "$lcrc" = 0 ] && grep -qF "Mode: RECORD + PROPOSE only - auto-deploy and hypothesis resolution are OFF until fill 20 (currently 2; 1 scored days)." "$IMP/learncheck-$TE_DAY.txt"'
lc_new 171; lc_good; { echo h; for i in 1 2 3 4 5; do echo "2026-11-0$i,1,x,False,y"; done; echo "2026-11-09,1,x,True,y"; } > "$TE_HOME/fills-opus.csv"; TE_MIN_FILLS=5 lc
chk "learncheck mode: at the threshold says LIVE with the count and threshold, PASS unchanged" '[ "$lcrc" = 0 ] && grep -qF "Mode: LIVE - auto-deploy enabled (5 fills, threshold 5; 1 scored days)." "$IMP/learncheck-$TE_DAY.txt" && grep -qF "Mode: LIVE" "$TE_CURL_LOG.body"'
lc_new 172; lc_good; rm "$IMP/$TE_DAY.verdict"; lc
chk "learncheck mode: a FAILing day still carries the mode line" '[ "$lcrc" = 1 ] && grep -q "^Mode:" "$IMP/learncheck-$TE_DAY.txt"'

# 2026-12-02: reward signal in the learncheck report. Untraded fixture days scored by decision_quality only: correct 0, missed -0.40, wrong_side -0.75.
RF0=$FAILS
# lc_rw DAY DQ SHA : a valid, self-consistent untraded row (reward matches executor/reward.py)
lc_rw() { local v; case "$2" in correct) v=0.0;; missed) v=-0.4;; wrong_side) v=-0.75;; esac; printf '{"day":"%s","traded":false,"result_r":0,"exit_reason":"none","mfe_r":0,"mae_r":0,"decision_quality":"%s","hypothesis":"","hypothesis_status":"untested","sources":[],"change":"none","code_sha":"%s","planned_tp_r":2.5,"reward":%s,"reward_components":{"realized":0.0,"decision":%s},"reward_version":"r2"}\n' "$1" "$2" "$3" "$v" "$v"; }
lc_new 180; lc_good; lc_rw 2026-12-02 wrong_side aaa1111 > "$IMP/learning-data.jsonl"; lc
chk "reward: a row with valid reward keys PASSes and the report names the reward and the largest penalty" '[ "$lcrc" = 0 ] && grep -qF "Score -0.75" <<<"$lcout" && grep -qF "Main problem: quality of the call itself" <<<"$lcout"'
lc_new 181; lc_good; lc_rw 2026-12-02 wrong_side aaa1111 | sed 's/"reward":-0.75,"reward_components":{[^}]*},"reward_version":"r2"/"x":1/' > "$IMP/learning-data.jsonl"; lc
chk "reward: a row missing reward, reward_components and reward_version FAILs naming all three" '[ "$lcrc" = 1 ] && grep -qF "row for 2026-12-02 is missing keys: reward, reward_components, reward_version" <<<"$lcout"'
lc_new 182; lc_good; lc_rw 2026-12-02 wrong_side aaa1111 | sed 's/"reward":-0.75/"reward":0.5/' > "$IMP/learning-data.jsonl"; lc
chk "reward: a stated reward that disagrees with the recomputation FAILs and names both numbers" '[ "$lcrc" = 1 ] && grep -qF "states reward 0.5 but recomputation gives -0.750" <<<"$lcout"'
lc_tr() { "${PY:-$HOME/trading-researcher/.venv/bin/python}" -I - "$1" "$2" "$3" "$4" "$HERE" "${5:-correct}" <<'PYEOF'
import json, sys
sys.path.insert(0, sys.argv[5]); from executor import reward
r = {"day": sys.argv[1], "traded": True, "result_r": float(sys.argv[3]), "exit_reason": "stop", "mfe_r": float(sys.argv[4]), "mae_r": 0.3, "decision_quality": sys.argv[6], "hypothesis": "", "hypothesis_status": "untested", "sources": [], "change": "none", "code_sha": sys.argv[2] or None, "planned_tp_r": 2.5}
s = reward.score(r); r.update(reward=s["total"], reward_components=s["components"], reward_version=s["version"]); print(json.dumps(r))
PYEOF
}
lc_new 183; lc_good; { lc_tr 2026-11-30 aaa1111 -1.0 0.2; lc_tr 2026-12-01 aaa1111 0.0 1.53; lc_rw 2026-12-02 missed aaa1111; } > "$IMP/learning-data.jsonl"; lc
# r5: the mean covers TRADED days only. Traded rewards -1.00 and -0.50 -> (-1.00-0.50)/2 = -0.75; the no-trade missed day (-0.40) is not averaged in (pooling would give -1.90/3 = -0.63)
chk "reward: the era mean covers traded days only: (-1.00-0.50)/2 = -0.75, the -0.40 no-trade day is counted but not averaged in" '[ "$lcrc" = 0 ] && grep -qF "Last 2 traded days on this code version averaged -0.75 (1 no-trade day not averaged in)." <<<"$lcout" && ! grep -qF -- "-0.63" <<<"$lcout"'
chk "reward: the Mode line reports the scored-day count (report file only, the push body is truncated at 600 chars)" 'grep -qF "; 3 scored days)." "$IMP/learncheck-$TE_DAY.txt"'
lc_new 184; lc_good; { lc_tr 2026-11-30 aaa1111 -1.0 0.2; lc_rw 2026-12-01 missed aaa1111; lc_rw 2026-12-02 correct bbb2222; } > "$IMP/learning-data.jsonl"; lc
# aaa1111: one traded day (-1.00) + one no-trade day (-0.40, mean -0.40); bbb2222: one no-trade day (0.00), no traded day so no mean
chk "reward: the credit table keeps two code_shas apart and states which days each number covers, never pooling them" '[ "$lcrc" = 0 ] && grep -qF "aaa1111 mean -1.00 over 1 traded day; 1 no-trade day, mean -0.40 (not averaged in)" <<<"$lcout" && grep -qF "bbb2222 no traded day yet; 1 no-trade day, mean +0.00" <<<"$lcout" && ! grep -qE "over 2 traded|over 3" <<<"$lcout"'
# git shim: any call to git leaves a marker, so "reported, never acted on" is checked, not assumed
mkdir -p "$T/gitshim"; printf '#!/bin/bash\ntouch "%s/git-called"\nexit 1\n' "$T" > "$T/gitshim/git"; chmod +x "$T/gitshim/git"
lc_new 185; lc_good; rm -f "$T/git-called"; { for d in 2026-11-27 2026-11-30 2026-12-01 2026-12-02; do lc_rw $d missed ccc3333; done; } > "$IMP/learning-data.jsonl"; PATH="$T/gitshim:$PATH" lc
chk "reward: no REVERT CANDIDATE when the negative sha has only 4 days (below the 5-day floor)" '[ "$lcrc" = 0 ] && ! grep -q "REVERT CANDIDATE" <<<"$lcout" && [ ! -e "$T/git-called" ]'
lc_new 186; lc_good; rm -f "$T/git-called"; { for d in 2026-11-26 2026-11-27 2026-11-30 2026-12-01 2026-12-02; do lc_tr $d ccc3333 -1.0 0.2; done; } > "$IMP/learning-data.jsonl"; PATH="$T/gitshim:$PATH" lc
chk "reward: a sha whose 5-day window is clearly negative (-1.00, past the noise limit) is a REVERT CANDIDATE with the git revert text, PASS unchanged, and git was never invoked" '[ "$lcrc" = 0 ] && grep -qF "REVERT CANDIDATE: ccc3333 mean -1.00 over 5 traded days since it first appeared" <<<"$lcout" && [ ! -e "$T/git-called" ]'
lc_new 187; lc_good; { echo 'garbage {{'; lc_tr 2026-12-01 aaa1111 -1.0 0.2; echo '[1,2'; lc_tr 2026-12-02 aaa1111 0.0 1.53; } > "$IMP/learning-data.jsonl"; lc
chk "reward: garbage lines in learning-data.jsonl are skipped; the valid rows are still scored ((-1.00-0.50)/2 = -0.75 over 2 traded days), no crash, still PASS" '[ "$lcrc" = 0 ] && grep -qF "Last 2 traded days on this code version averaged -0.75 (0 no-trade days not averaged in)." <<<"$lcout" && ! grep -qiE "traceback|report failed" <<<"$lcout"'
lc_new 188; lc_good; rm "$IMP/learning-data.jsonl"; lc
chk "reward: a missing learning-data.jsonl FAILs only for the missing row (1 failing), reports not scored / n/a / 0 scored days, no crash" '[ "$lcrc" = 1 ] && grep -qF "(1 failing)" <<<"$lcout" && grep -qF "no structured row for 2026-12-02" <<<"$lcout" && grep -qF "No score for 2026-12-02" <<<"$lcout" && grep -qF "0 scored days" <<<"$lcout" && ! grep -qiE "traceback|report failed" <<<"$lcout"'

# 2026-12-02 F11: the report is the only thing the human reads, so the first line must say in words whether the day was good or bad
# lc_tr DAY SHA RESULT MFE : a traded row scored by the real reward.py (so the recomputation check passes whatever the weights are)
lc_new 190; lc_good; { lc_rw 2026-11-27 correct aaa1111; lc_tr 2026-11-30 aaa1111 -1.0 0.2; lc_tr 2026-12-02 aaa1111 0.0 1.53; } > "$IMP/learning-data.jsonl"; lc
V1="$(head -1 "$IMP/learncheck-$TE_DAY.txt")"
chk "verdict: the FIRST line of the report is the plain-English verdict carrying the day's real numbers (0.00R, peak 1.53R, score -0.50, era mean of 2 traded days -0.75; (-1.00-0.50)/2, the 0.00 no-trade day is not averaged in, pooling would give -0.50)" '[ "$lcrc" = 0 ] && [[ "$V1" == "Traded, closed flat (0.00R) after peaking at 1.53R. "* ]] && grep -qF "Score -0.50 " <<<"$V1" && grep -qF "Last 2 traded days on this code version averaged -0.75 (1 no-trade day not averaged in)." <<<"$V1" && grep -qF "Main problem: profit given back" <<<"$V1"'
chk "verdict: it is also the start of the pushed message, ahead of the PASS/FAIL summary" 'grep -qF "\"Traded, closed flat (0.00R) after peaking at 1.53R." "$TE_CURL_LOG.body" || grep -qF "Traded, closed flat (0.00R) after peaking at 1.53R. Score -0.50" "$TE_CURL_LOG.body"; [ "$(grep -o "Traded, closed flat" "$TE_CURL_LOG.body" | wc -l)" = 1 ] && [ "$(grep -bo "Traded, closed" "$TE_CURL_LOG.body" | head -1 | cut -d: -f1)" -lt "$(grep -bo "learncheck 2026" "$TE_CURL_LOG.body" | head -1 | cut -d: -f1)" ]'
chk "verdict: the scale is stated (what 0, a good day and a bad day mean) in report and push" 'grep -qF "0 is a flat, disciplined day, +1 is a good day and -1 is a bad one" <<<"$V1" && grep -qF "+1 is a good day and -1 is a bad one" "$TE_CURL_LOG.body"'
chk "jargon: no raw component name (giveback, heat, mae_r, code_sha) leaks unexplained into the pushed body" '! grep -qiE "giveback|heat|mae_r|code_sha|unscored-era" "$TE_CURL_LOG.body"'
lc_new 191; lc_good; lc_rw 2026-12-02 correct aaa1111 > "$IMP/learning-data.jsonl"; lc
V1="$(head -1 "$IMP/learncheck-$TE_DAY.txt")"
chk "verdict: a no-trade day says No trade in words and still shows its score" '[ "$lcrc" = 0 ] && [[ "$V1" == "No trade today."* ]] && grep -qF "Score +0.00" <<<"$V1"'
lc_new 192; lc_good; { lc_rw 2026-12-02 missed aaa1111; } > "$IMP/learning-data.jsonl"; lc
chk "verdict: a missed setup is explained in words, not just a negative number" 'grep -qF "No trade today (a valid setup was there and the day did not trade it)." "$IMP/learncheck-$TE_DAY.txt"'
lc_new 193; lc_good; { lc_rw 2026-12-02 correct aaa1111; lc_rw 2026-12-02 wrong_side aaa1111; lc_rw 2026-12-02 missed aaa1111; } > "$IMP/learning-data.jsonl"; lc
chk "dedupe: three rows for one day count as ONE day (last wins: missed -0.40; 1 scored day, no inflated average)" '[ "$lcrc" = 0 ] && grep -qF "Score -0.40" <<<"$lcout" && grep -qF "First scored day on this code version" <<<"$lcout" && grep -qF "; 1 scored days)." "$IMP/learncheck-$TE_DAY.txt"'
lc_new 194; lc_good; { lc_rw 2026-11-30 correct old0001; lc_rw 2026-11-30 correct old0001; lc_rw 2026-12-01 missed old0001; lc_rw 2026-12-02 correct new0002; } > "$IMP/learning-data.jsonl"; lc
V1="$(head -1 "$IMP/learncheck-$TE_DAY.txt")"
chk "eras: the headline mean covers only today's era (new0002, one day), never the pooled -0.13 across eras" '[ "$lcrc" = 0 ] && grep -qF "First scored day on this code version" <<<"$V1" && ! grep -qF -- "-0.13" <<<"$lcout" && ! grep -qF -- "-0.20" <<<"$V1"'
chk "eras: the per-era table lists both versions separately with their own means and day counts" 'grep -qF "old0001 no traded day yet; 2 no-trade days, mean -0.20 (not averaged in)" <<<"$lcout" && grep -qF "new0002 no traded day yet; 1 no-trade day, mean +0.00" <<<"$lcout" && grep -qF "different versions are never mixed" <<<"$lcout"'
lc_new 195; lc_good; { lc_rw 2026-12-01 missed ""; lc_rw 2026-12-02 correct aaa1111; } | sed '1s/"code_sha":""/"code_sha":null/' > "$IMP/learning-data.jsonl"; lc
chk "eras: the no-version era is explained in words (days ran before the code recorded which version produced them)" 'grep -qF "ran before the code recorded which version produced them, so they cannot be compared with the current one" <<<"$lcout" && ! grep -q "unscored-era" <<<"$lcout"'
# 2026-12-02 round 2 (F5/F6/F7/F3): the report must tell a disciplined loss from a bad call, say the label is self-judged, caveat a small-n mean, and not imply absent safety nets
lc_new 200; lc_good; lc_tr 2026-12-02 aaa1111 -1.0 0.2 correct > "$IMP/learning-data.jsonl"; lc
V1="$(head -1 "$IMP/learncheck-$TE_DAY.txt")"
chk "F6: a correct call stopped out reads as a DISCIPLINED LOSS and the problem is not blamed on the trade" '[[ "$V1" == "Traded, closed at -1.00R"* ]] && grep -qF "Disciplined loss: the call was judged right, the market went against it." <<<"$V1" && grep -qF "Main problem: none with the call, the market went against a sound trade." <<<"$V1" && ! grep -qF "Bad call" <<<"$V1"'
chk "F6b: the label is said to be the trading agent own judgment, not a measurement" 'grep -qF "own opinion, not a measurement" <<<"$V1"'
lc_new 201; lc_good; lc_tr 2026-12-02 aaa1111 -1.0 0.2 wrong_side > "$IMP/learning-data.jsonl"; lc
V1="$(head -1 "$IMP/learncheck-$TE_DAY.txt")"
chk "F6: a wrong-side stop-out reads as a BAD CALL, never as a disciplined loss" 'grep -qF "Bad call: judged to have traded against the move." <<<"$V1" && ! grep -qF "Disciplined loss" <<<"$V1" && grep -qF "Main problem: quality of the call itself" <<<"$V1"'
lc_new 202; lc_good; { lc_tr 2026-11-26 aaa1111 -1.0 0.2 correct; lc_tr 2026-11-27 aaa1111 -1.0 0.2 correct; lc_tr 2026-12-02 aaa1111 -1.0 0.2 correct; } > "$IMP/learning-data.jsonl"; lc
V1="$(head -1 "$IMP/learncheck-$TE_DAY.txt")"
chk "F7: a 3-traded-day mean carries a plain small-sample warning with the swing one day causes" 'grep -qF "Only 3 traded days: one day moves this by about 0.33, so a rough hint, not a trend." <<<"$V1"'
lc_new 203; lc_good; { for d in 2026-12-02; do lc_rw $d correct ddd4444; done; } > "$IMP/learning-data.jsonl"; lc
chk "F5: with no code version at 5 scored days the report says the revert safety net is NOT operating (silence is not all-clear)" 'grep -qF "Revert safety net: NOT operating yet" <<<"$lcout" && ! grep -q "REVERT CANDIDATE" <<<"$lcout"'
lc_new 204; lc_good; { for d in 2026-11-26 2026-11-27 2026-11-30 2026-12-01 2026-12-02; do lc_tr $d eee5555 0.5 1.0 correct; done; } > "$IMP/learning-data.jsonl"; lc
chk "F5: once a version has 5 traded days the NOT operating line disappears" '! grep -qF "NOT operating yet" <<<"$lcout"'
lc_new 205; lc_good; rm -f "$IMP/policy-memory.txt"; lc
chk "F3: no policy-memory.txt reports Policy memory OFF" 'grep -qF "Policy memory: OFF" <<<"$lcout"'
lc_new 206; lc_good; printf '# as_of x\nline\n' > "$IMP/policy-memory.txt"; lc
chk "F3: a fresh policy-memory.txt reports Policy memory ON, in the pushed message too" 'grep -qF "Policy memory: ON" <<<"$lcout" && grep -qF "Policy memory: ON" "$TE_CURL_LOG.body"'
lc_new 207; lc_good; printf '# as_of x\nline\n' > "$IMP/policy-memory.txt"; touch -d '5 days ago' "$IMP/policy-memory.txt"; lc
chk "F3: a policy-memory.txt older than the trader's 72h limit reports OFF" 'grep -qF "Policy memory: OFF" <<<"$lcout"'
lc_new 208; lc_good; printf '# as_of x\nline\n' > "$IMP/policy-memory.txt"; echo "ACTIVE as_of 2026-12-02: 25 live fills >= 20" > "$IMP/policy-memory.state"; lc
chk "F3b: improver state ACTIVE with a fresh file is reported alongside ON, no warning" 'grep -qF "Policy memory: ON" <<<"$lcout" && grep -qF "improver state: ACTIVE" <<<"$lcout" && ! grep -q WARNING <<<"$lcout"'
lc_new 209; lc_good; rm -f "$IMP/policy-memory.txt"; echo "WITHHELD as_of 2026-12-02: 2 live fills < 20" > "$IMP/policy-memory.state"; lc
chk "F3b: improver state WITHHELD with no file is OFF and consistent, no warning" 'grep -qF "Policy memory: OFF" <<<"$lcout" && grep -qF "improver state: WITHHELD" <<<"$lcout" && ! grep -q WARNING <<<"$lcout"'
lc_new 210; lc_good; printf '# as_of old\nline\n' > "$IMP/policy-memory.txt"; echo "WITHHELD as_of 2026-12-02: 2 live fills < 20" > "$IMP/policy-memory.state"; lc
chk "F3b: WITHHELD but a leftover fresh file is called out (the trader still reads it)" 'grep -qF "WARNING: improver says WITHHELD" <<<"$lcout"'
# 2026-12-03 round 3 (R1 R2 R3 R4 R14): yardstick, thin-mean caveat, money view, ran-vs-not-ran opener, loop status
export FAKE_ADV='{"advantage": null, "reason": "baseline uncomputable: bars end 2026-10-21 23:55:00, session 2026-12-02 needs bars to 2026-12-02 12:55:00"}'
lc_new 220; lc_good; lc_tr 2026-12-02 aaa1111 -1.0 0.2 correct > "$IMP/learning-data.jsonl"
printf 'day,R,risk_usd,dry_run\n2026-12-02,-1.0,0.70,False\n2026-12-01,0.5,0.70,False\n2026-11-30,9,9,True\n' > "$TE_HOME/fills-opus.csv"; lc
chk "R1: today uncomputable AND no earlier day comparable -> says unanchored with the real reason and points at te-bars.sh" 'grep -qF "Vs mechanical baseline: NOT computable for this day (bars end 2026-10-21" "$IMP/learncheck-$TE_DAY.txt" && grep -qF "no earlier day could be compared either" "$IMP/learncheck-$TE_DAY.txt" && grep -qF "cron/te-bars.sh" "$IMP/learncheck-$TE_DAY.txt" && grep -qF "NOT computable" "$TE_CURL_LOG.body" && grep -qF "NOT computable" <<<"$lcout"'
export FAKE_ADV='{"advantage": 0.4321, "reason": null}'; lc_new 221; lc_good; lc
chk "R1: once te.py advantage computes, the line carries this day's number and says which direction is good" 'grep -qF "Vs mechanical baseline (same session, same scorer): +0.43" "$IMP/learncheck-$TE_DAY.txt" && grep -qF "Positive means the trader beat the simple rule" "$IMP/learncheck-$TE_DAY.txt" && ! grep -q "NOT computable" "$IMP/learncheck-$TE_DAY.txt"'
unset FAKE_ADV; lc_new 222; lc_good; lc
chk "R1: if te.py advantage gives no answer at all the line still says so, never silent" 'grep -qF "Vs mechanical baseline: NOT computable for this day (no reason given" "$IMP/learncheck-$TE_DAY.txt"'
# R1b: the whole point of the advantage TABLE. Dukascopy publishes a day late, so `advantage --day $DAY` can never
# succeed on the day the report runs. Before the table was wired in, every report said "NOT computable" while the
# same comparison had already been computed for 9 earlier days. A single bad day IS judgeable against that history.
export FAKE_ADV='{"advantage": null, "reason": "baseline uncomputable: bars end 2026-12-03 23:55:00, session 2026-12-04 needs bars to 2026-12-04 12:55:00"}'
export FAKE_ADVT='{"n": 9, "mean": -0.1179, "se": 0.6289, "uncomputable": 1, "latest": {"day": "2026-12-03", "advantage": 1.75, "opus": 0.0, "baseline": -1.75}}'
lc_new 225; lc_good; lc
chk "R1b: today not comparable yet but earlier days are -> the lag is named as expected, the latest comparable day anchors the score" 'grep -qF "this day is not comparable yet" "$IMP/learncheck-$TE_DAY.txt" && grep -qF "expected and NOT a failure" "$IMP/learncheck-$TE_DAY.txt" && grep -qF "Most recent day that IS comparable, 2026-12-03: +1.75 (trader +0.00 vs rule -1.75)." "$IMP/learncheck-$TE_DAY.txt" && ! grep -q "unanchored" "$IMP/learncheck-$TE_DAY.txt"'
chk "R1b: the running mean carries its noise band and a verdict, so -0.12 is not misread as losing" 'grep -qF "Running mean advantage over 9 comparable day(s): -0.12 (noise band +/-1.26) - too close to call" "$IMP/learncheck-$TE_DAY.txt" && grep -qF "Running mean advantage" "$TE_CURL_LOG.body"'
export FAKE_ADVT='{"n": 9, "mean": -1.9, "se": 0.3, "uncomputable": 0, "latest": {"day": "2026-12-03", "advantage": -1.75, "opus": -1.75, "baseline": 0.0}}'
lc_new 226; lc_good; lc
chk "R1b: a mean well outside the noise band is called BEHIND, not 'too close to call'" 'grep -qF "the trader is BEHIND the simple rule" "$IMP/learncheck-$TE_DAY.txt"'
export FAKE_ADVT='{"n": 1, "mean": 1.75, "se": null, "uncomputable": 0, "latest": {"day": "2026-12-03", "advantage": 1.75, "opus": 0.0, "baseline": -1.75}}'
lc_new 227; lc_good; lc
chk "R1b: a single comparable day is labelled a single draw, not a measurement" 'grep -qF "only one day, so this is a single draw, not a measurement" "$IMP/learncheck-$TE_DAY.txt" && ! grep -q "noise band" "$IMP/learncheck-$TE_DAY.txt"'
unset FAKE_ADVT FAKE_ADV
lc_new 223; lc_good; lc_tr 2026-12-02 aaa1111 -1.0 0.2 correct > "$IMP/learning-data.jsonl"; lc
chk "R2: a one-day mean in the per-version table says it is not a measurement" 'grep -qF "aaa1111 mean -1.00 over 1 traded day; 0 no-trade days (only 1 traded day: not a measurement)" "$IMP/learncheck-$TE_DAY.txt" && grep -qF "rough hint, not a measurement" "$IMP/learncheck-$TE_DAY.txt"'
lc_new 224; lc_good; lc_tr 2026-12-02 aaa1111 -1.0 0.2 correct > "$IMP/learning-data.jsonl"
printf 'day,R,risk_usd,dry_run\n2026-12-02,-1.0,0.70,False\n2026-12-01,0.5,0.70,False\n2026-11-30,9,9,True\n' > "$TE_HOME/fills-opus.csv"; lc
chk "R3: money view: today -$0.70, all 2 live fills -$0.35, labelled DEMO and not realised profit (dry-run row ignored), in report and push" 'grep -qF "Money view (DEMO account, not real money): this day: -\$0.70; all 2 live fills so far: -\$0.35." "$IMP/learncheck-$TE_DAY.txt" && grep -qF "not realised profit" "$IMP/learncheck-$TE_DAY.txt" && grep -qF "Money view (DEMO" "$TE_CURL_LOG.body"'
lc_new 225; lc_good; rm -f "$IMP/learn"*; lc_rw 2026-12-02 missed aaa1111 > "$IMP/learning-data.jsonl"; rm -f "$TE_HOME/fills-opus.csv"; lc
chk "R3: no fills file says the money view is unavailable instead of inventing $0" 'grep -qF "Money view: unavailable" "$IMP/learncheck-$TE_DAY.txt"'
lc_new 226; lc_good; rm -f "$IMP/$TE_DAY.log" "$IMP/learning-data.jsonl"; lc
chk "R4: the improver has not run yet: first line says so and that the scorer is not broken" '[[ "$(head -1 "$IMP/learncheck-$TE_DAY.txt")" == "No score for 2026-12-02: the improver has not run yet "* ]] && grep -qF "not a broken scorer" "$IMP/learncheck-$TE_DAY.txt"'
lc_new 227; lc_good; : > "$IMP/learning-data.jsonl"; lc
chk "R4: the improver ran (log present) but nothing scorable: the opener says ran-but-nothing, not not-run-yet" '[[ "$(head -1 "$IMP/learncheck-$TE_DAY.txt")" == "No score for 2026-12-02: the improver ran but produced nothing scorable"* ]] && ! head -1 "$IMP/learncheck-$TE_DAY.txt" | grep -q "not run yet"'
lc_new 228; lc_good; printf 'day,R,risk_usd,dry_run\n2026-12-02,-1.0,0.7,False\n' > "$TE_HOME/fills-opus.csv"; rm -f "$IMP/policy-memory.txt"; export TE_MIN_FILLS=20; lc; unset TE_MIN_FILLS
chk "R14: below the fill threshold with policy memory OFF the loop is stated as NOT closed, in report and push" 'grep -qF "Feedback loop: NOT closed yet. At 1 of 20 live fills" "$IMP/learncheck-$TE_DAY.txt" && grep -qF "Feedback loop: NOT closed yet" "$TE_CURL_LOG.body"'
export TE_MIN_FILLS=1; lc_new 229; lc_good; printf 'day,R,risk_usd,dry_run\n2026-12-02,-1.0,0.7,False\n' > "$TE_HOME/fills-opus.csv"; printf '# x\nl\n' > "$IMP/policy-memory.txt"; lc; unset TE_MIN_FILLS
chk "R14: at the threshold with policy memory ON the loop is stated as closed" 'grep -qF "Feedback loop: closed." "$IMP/learncheck-$TE_DAY.txt"'
RFAILS=$((FAILS-RF0))

unset TE_PUSH_MAX
unset TE_DAY TE_DRY

[ "$RFAILS" = 0 ] && echo "REWARD REPORT CASES OK"
[ $FAILS = 0 ] && echo "PASS ALL" || { echo "$FAILS FAILED"; exit 1; }
