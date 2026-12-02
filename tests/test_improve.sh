#!/bin/bash
# Nightly improver wrapper (cron/te-improve.sh): gating, retry and evidence-of-learning checks.
# Hermetic: a throwaway git repo is PLUG (TE_PLUGIN), fake claude/date on PATH, temp TE_HOME. Never touches the real repo, ~/.trading-executor, PS4 or MT5.
# TE_IMPROVE_SCRIPT=<file> swaps in another copy of the wrapper (used to prove case A fails against the old runner_pids gate).
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
FAILS=0
chk() { if eval "$2"; then echo "PASS  $1"; else echo "FAIL  $1"; FAILS=$((FAILS+1)); fi; }
T="$(mktemp -d)"; [ -n "$T" ] && [ -d "$T" ] || { echo "no temp dir"; exit 1; }
trap 'pkill -f "bin/python[0-9.]* $T/scripts/te\.py run" 2>/dev/null; rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/repo/executor" "$T/repo/tools"

cp -r "$HERE/cron" "$T/repo/cron"
[ -n "${TE_IMPROVE_SCRIPT:-}" ] && cp "$TE_IMPROVE_SCRIPT" "$T/repo/cron/te-improve.sh"
printf 'TRADE_MODE_DEMO = 0\nraise X("is not DEMO (0); live trading is not supported")\n' > "$T/repo/executor/risk.py"
printf '#!/bin/bash\necho "ALL OFFLINE GATES PASS"\n' > "$T/repo/tools/gate-check.sh"
git -C "$T/repo" init -q -b main && git -C "$T/repo" add -A \
  && git -C "$T/repo" -c user.name=t -c user.email=t@t commit -qm fixture || { echo "fixture repo failed"; exit 1; }
git -C "$T/repo" config user.name t; git -C "$T/repo" config user.email t@t

cat > "$T/bin/claude" <<'SHEOF'
#!/bin/bash
echo x >> "$FAKE_CLAUDE_LOG"
[ "${FAKE_CLAUDE_RC:-0}" = 0 ] || exit "$FAKE_CLAUDE_RC"
IMP="$TE_HOME/improve"
[ "${FAKE_LEARN:-1}" = 1 ] && echo "$TE_DAY: learned something" >> "$IMP/learnings.md"
echo "CHANGE: none" > "$IMP/$TE_DAY.verdict"
[ "${FAKE_RESEARCH:-1}" = 1 ] && echo "RESEARCH: a note https://example.com/x" >> "$IMP/$TE_DAY.verdict"
[ "${FAKE_RESEARCH:-1}" = 2 ] && echo "RESEARCH: no link here" >> "$IMP/$TE_DAY.verdict"
exit 0
SHEOF
cat > "$T/bin/date" <<'SHEOF'
#!/bin/bash
[ "${1:-}" = +%H ] && [ -n "${FAKE_HOUR:-}" ] && { echo "$FAKE_HOUR"; exit 0; }
exec /bin/date "$@"
SHEOF
# fake runner: matches RUN_PAT ("bin/python3 .../scripts/te.py run") but just sleeps
printf '#!/bin/bash\nsleep 60\n' > "$T/bin/python3"
chmod +x "$T/bin/claude" "$T/bin/date" "$T/bin/python3"

ORIG_PATH="$PATH"; DAY=2026-12-02
new() {
  pkill -f "bin/python[0-9.]* $T/scripts/te\.py run" 2>/dev/null
  export TE_HOME="$T/home$1"; rm -rf "$TE_HOME"; mkdir -p "$TE_HOME/cron"
  echo 2999-12-31 > "$TE_HOME/cron/EXPIRES"
  unset FAKE_HOUR FAKE_CLAUDE_RC FAKE_LEARN FAKE_RESEARCH TE_IMPROVE_TRIES TE_DRY TE_EXPIRES TE_MODEL
  export RUN_PAT="bin/python[0-9.]* $T/scripts/te\.py run"   # scoped: only this fixture's fake runner counts
  export TE_PLUGIN="$T/repo" CLAUDE_BIN="$T/bin/claude" TE_SKIP_PS4=1 TE_ANYTIME=1 TE_DAY=$DAY TE_DEPLOY=0 \
         FAKE_CLAUDE_LOG="$T/claude$1.log" PATH="$T/bin:$ORIG_PATH"
  : > "$FAKE_CLAUDE_LOG"; IMP="$TE_HOME/improve"
  git -C "$T/repo" checkout -q -f main
}
imp() { bash "$T/repo/cron/te-improve.sh" >/dev/null 2>&1; echo $?; }
invoked() { [ -s "$FAKE_CLAUDE_LOG" ]; }
inc() { cat "$IMP/incidents.md" 2>/dev/null; }
closed() { touch "$TE_HOME/cron/close-$DAY.log"; }

# A: 2026-12-02 regression: te-close ran, hold-to-exit runner still alive -> must proceed
new 1; closed; "$T/bin/python3" "$T/scripts/te.py" run & sleep 0.5; rc=$(imp)
chk "A probe: fake runner matches the scoped RUN_PAT" 'pgrep -f "$RUN_PAT" >/dev/null'
chk "A: close log + live runner -> improver proceeds (claude invoked)" 'invoked && [ "$rc" = 0 ]'
pkill -f "bin/python[0-9.]* $T/scripts/te\.py run" 2>/dev/null

# B: no close log, before 16:00 -> wait for a later slot
new 2; export FAKE_HOUR=10; rc=$(imp)
chk "B: no close log, hour 10 -> skip (no claude, no .done, no incident)" '[ "$rc" = 0 ] && ! invoked && [ ! -e "$IMP/$DAY.done" ] && [ -z "$(inc)" ]'

# C: no close log at 16 -> give up for the day with an incident
new 3; export FAKE_HOUR=16; rc=$(imp)
chk "C: no close log at 16 -> te-close never ran incident + .done" '[ "$rc" = 0 ] && ! invoked && grep -q "te-close never ran" <<<"$(inc)" && [ -e "$IMP/$DAY.done" ]'

# D: claude ok, nothing learned -> retry
new 4; closed; export FAKE_LEARN=0; rc=$(imp)
chk "D: no dated learnings line -> retry (incident, .done removed, attempts=2, exit 0)" \
  '[ "$rc" = 0 ] && invoked && grep -q "nothing was learned" <<<"$(inc)" && [ ! -e "$IMP/$DAY.done" ] && [ "$(cat "$IMP/$DAY.attempts" 2>/dev/null)" = 2 ]'

# E: learnings ok, verdict lacks RESEARCH URL -> same retry (RESEARCH=2: line without a URL)
new 5; closed; export FAKE_RESEARCH=2; rc=$(imp)
chk "E: RESEARCH line without URL -> retry" \
  '[ "$rc" = 0 ] && invoked && grep -q "no RESEARCH" <<<"$(inc)" && [ ! -e "$IMP/$DAY.done" ] && [ "$(cat "$IMP/$DAY.attempts" 2>/dev/null)" = 2 ]'
new 6; closed; export FAKE_RESEARCH=0; rc=$(imp)
chk "E2: no RESEARCH line at all -> retry" '[ "$rc" = 0 ] && [ ! -e "$IMP/$DAY.done" ] && [ "$(cat "$IMP/$DAY.attempts" 2>/dev/null)" = 2 ]'

# F: full evidence -> no retry
new 7; closed; rc=$(imp)
chk "F: dated learning + RESEARCH url -> no retry, .done kept, no attempts file, no retry incident" \
  '[ "$rc" = 0 ] && invoked && [ -e "$IMP/$DAY.done" ] && [ ! -e "$IMP/$DAY.attempts" ] && ! grep -q retrying <<<"$(inc)"'

# G: retries exhausted -> give up, keep .done
new 8; closed; export FAKE_LEARN=0 TE_IMPROVE_TRIES=1; rc=$(imp)
chk "G: tries exhausted -> giving up today, .done kept, no attempts file" \
  '[ "$rc" = 0 ] && invoked && grep -q "giving up today" <<<"$(inc)" && [ -e "$IMP/$DAY.done" ] && [ ! -e "$IMP/$DAY.attempts" ]'

# H: already done -> no-op (claude CAN be invoked per A/F, so absence is meaningful)
new 9; closed; mkdir -p "$IMP"; touch "$IMP/$DAY.done"; rc=$(imp)
chk "H: .done present -> immediate no-op, claude never invoked" '[ "$rc" = 0 ] && ! invoked && [ -z "$(inc)" ]'

if [ "$FAILS" = 0 ]; then echo "ALL IMPROVE TESTS PASS"; else echo "IMPROVE TEST FAILURES: $FAILS"; exit 1; fi
