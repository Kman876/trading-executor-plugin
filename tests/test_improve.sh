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
[ -n "${FAKE_PAD:-}" ] && { echo "fetched article: network credential login"; seq 1 60; }   # deep fetched text, outside the failure tail
[ -n "${FAKE_CLAUDE_MSG:-}" ] && echo "$FAKE_CLAUDE_MSG"
[ "${FAKE_CLAUDE_RC:-0}" = 0 ] || exit "$FAKE_CLAUDE_RC"
IMP="$TE_HOME/improve"
LONG="$TE_DAY: retest entries on USDJPY filled at the second touch, the sweep-entry variant stayed flat; source https://www.babypips.com/learn/forex/retest-entries which backs the rule. Next step: keep SHALLOW_PCT and log the miss."
[ "${FAKE_LEARN:-1}" = 1 ] && echo "$LONG" >> "$IMP/learnings.md"
[ "${FAKE_LEARN:-1}" = 2 ] && echo "$TE_DAY: learned something https://x.org/y" >> "$IMP/learnings.md"
echo "CHANGE: none" > "$IMP/$TE_DAY.verdict"
[ "${FAKE_RESEARCH:-1}" = 1 ] && echo "RESEARCH: practitioner write-up on retest entries https://www.babypips.com/learn/x" >> "$IMP/$TE_DAY.verdict"
[ "${FAKE_RESEARCH:-1}" = 2 ] && echo "RESEARCH: no link here" >> "$IMP/$TE_DAY.verdict"
[ "${FAKE_RESEARCH:-1}" = 3 ] && echo "RESEARCH: none, see https://example.com" >> "$IMP/$TE_DAY.verdict"
[ "${FAKE_RESEARCH:-1}" = 4 ] && echo "RESEARCH: nothing relevant found today, last tried https://www.babypips.com/x" >> "$IMP/$TE_DAY.verdict"
# FAKE_RESULT unset -> "none" (a verdict always has a RESULT line); "" -> empty line; OMIT -> no line at all
[ "${FAKE_RESULT-none}" = OMIT ] || echo "RESULT: ${FAKE_RESULT-none}" >> "$IMP/$TE_DAY.verdict"
[ "${FAKE_EDIT:-0}" = 1 ] && echo "# agent tweak $TE_DAY" >> "$TE_PLUGIN/executor/tweak.py"   # a real repo change so the deploy decision is reached
ROW="$(printf '{"day":"%s","traded":%s,"result_r":%s,"exit_reason":"stop","mfe_r":1.53,"mae_r":-0.1,"decision_quality":"correct","hypothesis":%s,"hypothesis_status":"new","sources":["https://www.babypips.com/x"],"change":null,"code_sha":"7f8d75b","planned_tp_r":1.8}' \
  "$TE_DAY" "${FAKE_TRADED:-true}" "${FAKE_R--0.005}" "${FAKE_HYP-\"breakeven at +1R gives back runners\"}")"
case "${FAKE_JSONL:-1}" in
  1) echo "$ROW" >> "$IMP/learning-data.jsonl" ;;
  5) echo "${ROW/\"code_sha\":\"7f8d75b\",/}" >> "$IMP/learning-data.jsonl" ;;     # no code_sha
  6) echo "${ROW/,\"planned_tp_r\":1.8/}" >> "$IMP/learning-data.jsonl" ;;          # no planned_tp_r
  2) printf '{"day":"%s","traded":true}\n' "$TE_DAY" >> "$IMP/learning-data.jsonl" ;;          # missing keys
  3) printf 'not json at all\n' >> "$IMP/learning-data.jsonl" ;;
  4) printf '{"day":"1999-01-01","traded":false,"result_r":null,"exit_reason":null,"mfe_r":null,"mae_r":null,"decision_quality":"no_setup","hypothesis":null,"hypothesis_status":"untested","sources":[],"change":null,"code_sha":"7f8d75b","planned_tp_r":null}\n' >> "$IMP/learning-data.jsonl" ;;  # wrong day
esac
exit 0
SHEOF
cat > "$T/bin/date" <<'SHEOF'
#!/bin/bash
[ "${1:-}" = +%H ] && [ -n "${FAKE_HOUR:-}" ] && { echo "$FAKE_HOUR"; exit 0; }
exec /bin/date "$@"
SHEOF
# fake runner: matches RUN_PAT ("bin/python3 .../scripts/te.py run") but just sleeps
printf '#!/bin/bash\nsleep 60\n' > "$T/bin/python3.11"   # NOT python3: the wrapper calls the real python3 for the learning-data.jsonl check
chmod +x "$T/bin/claude" "$T/bin/date" "$T/bin/python3.11"

ORIG_PATH="$PATH"; DAY=2026-12-02
new() {
  pkill -f "bin/python[0-9.]* $T/scripts/te\.py run" 2>/dev/null
  export TE_HOME="$T/home$1"; rm -rf "$TE_HOME"; mkdir -p "$TE_HOME/cron"
  echo 2999-12-31 > "$TE_HOME/cron/EXPIRES"
  unset FAKE_EDIT TE_MIN_FILLS FAKE_HOUR FAKE_CLAUDE_RC FAKE_LEARN FAKE_RESEARCH FAKE_JSONL FAKE_CLAUDE_MSG FAKE_RESULT FAKE_TRADED FAKE_R FAKE_HYP FAKE_PAD TE_IMPROVE_INFRA_TRIES TE_IMPROVE_TRIES TE_DRY TE_EXPIRES TE_MODEL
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
new 1; closed; "$T/bin/python3.11" "$T/scripts/te.py" run & sleep 0.5; rc=$(imp)
chk "A probe: fake runner matches the scoped RUN_PAT" 'pgrep -f "$RUN_PAT" >/dev/null'
chk "A: close log + live runner -> improver proceeds (claude invoked)" 'invoked && [ "$rc" = 0 ]'
pkill -f "bin/python[0-9.]* $T/scripts/te\.py run" 2>/dev/null

# B: no close log, before 16:00 -> wait for a later slot
new 2; export FAKE_HOUR=10; rc=$(imp)
chk "B: no close log, hour 10 -> skip (no claude, no .done, no incident)" '[ "$rc" = 0 ] && ! invoked && [ ! -e "$IMP/$DAY.done" ] && [ -z "$(inc)" ]'

# C: no close log at 16 -> analyse anyway, with an incident
new 3; export FAKE_HOUR=16; rc=$(imp)
chk "C: no close log at 16 -> claude invoked, te-close never ran incident, .done kept" '[ "$rc" = 0 ] && invoked && grep -q "te-close never ran" <<<"$(inc)" && [ -e "$IMP/$DAY.done" ]'
new 31; closed; rc=$(imp)
chk "C2: close log present -> no te-close-never-ran incident (control for C)" '[ "$rc" = 0 ] && invoked && ! grep -q "te-close never ran" <<<"$(inc)"'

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

retried() { [ "$rc" = 0 ] && invoked && [ ! -e "$IMP/$DAY.done" ] && [ "$(cat "$IMP/$DAY.attempts" 2>/dev/null)" = 2 ]; }
mkdir_imp() { mkdir -p "$IMP"; }

# I: stale learnings line from a previous attempt must not count
new 10; closed; mkdir_imp; echo "$DAY: stale line from attempt 1 https://old.example.net/a $(printf 'x%.0s' $(seq 1 220))" > "$IMP/learnings.md"; export FAKE_LEARN=0; rc=$(imp)
chk "I: stale dated learnings line, nothing appended -> retry" 'retried && grep -q "nothing was learned" <<<"$(inc)"'
new 11; closed; mkdir_imp; echo "older entry, other day" > "$IMP/learnings.md"; rc=$(imp)
chk "I2: genuinely appended dated entry with URL (file pre-exists) -> accepted" '[ "$rc" = 0 ] && [ -e "$IMP/$DAY.done" ] && [ ! -e "$IMP/$DAY.attempts" ]'
new 12; closed; export FAKE_LEARN=2; rc=$(imp)
chk "I3: appended entry too short (<200 chars) -> retry" 'retried'

# J: research line quality
new 13; closed; export FAKE_RESEARCH=3; rc=$(imp)
chk "J: 'RESEARCH: none, see https://example.com' -> retry" 'retried && grep -q "real source URL" <<<"$(inc)"'
new 14; closed; export FAKE_RESEARCH=4; rc=$(imp)
chk "J2: 'RESEARCH: nothing relevant ... https://...' -> retry" 'retried'
# positive control: default real research line accepted (F, I2)

# K: ground truth against fills-opus.csv
new 15; closed; echo "$DAY,BUY,USDJPY" > "$TE_HOME/fills-opus.csv"; export FAKE_RESULT="none, no trade today"; rc=$(imp)
chk "K: RESULT none but fills row for the day -> retry" 'retried && grep -q "fills-opus.csv has a" <<<"$(inc)"'
new 16; closed; echo "$DAY,BUY,USDJPY" > "$TE_HOME/fills-opus.csv"; export FAKE_RESULT="+0.8R on one USDJPY buy"; rc=$(imp)
chk "K2: RESULT reports a trade and fills row exists -> accepted" '[ "$rc" = 0 ] && [ -e "$IMP/$DAY.done" ] && [ ! -e "$IMP/$DAY.attempts" ]'
new 17; closed; echo "2020-01-01,BUY,USDJPY" > "$TE_HOME/fills-opus.csv"; export FAKE_RESULT="+0.8R on one USDJPY buy"; rc=$(imp)
chk "K3: RESULT claims a trade but no fills row for the day -> retry" 'retried && grep -q "no $DAY row" <<<"$(inc)"'
new 18; closed; echo "2020-01-01,BUY,USDJPY" > "$TE_HOME/fills-opus.csv"; export FAKE_RESULT="None, stayed flat" FAKE_TRADED=false FAKE_R=null; rc=$(imp)
chk "K4: RESULT none and no fills row -> accepted" '[ "$rc" = 0 ] && [ -e "$IMP/$DAY.done" ] && [ ! -e "$IMP/$DAY.attempts" ]'
new 19; closed; export FAKE_RESULT="none"; rc=$(imp)
chk "K5: fills-opus.csv missing -> check skipped, accepted" '[ -e "$IMP/$DAY.done" ] && [ ! -e "$IMP/$DAY.attempts" ]'

# L: infra failures do not burn the retry budget
new 20; closed; export FAKE_CLAUDE_RC=1 FAKE_CLAUDE_MSG="Invalid API key / please run claude login"; rc=$(imp)
chk "L: auth failure -> attempts not incremented, .done removed, infra=1" \
  '[ "$rc" = 0 ] && invoked && [ ! -e "$IMP/$DAY.attempts" ] && [ ! -e "$IMP/$DAY.done" ] && [ "$(cat "$IMP/$DAY.infra")" = 1 ]'
chk "L2: auth failure -> ALERT in ALERTS.txt and in the day log, output teed to day log" \
  'grep -q "ALERT.*infra failure" "$TE_HOME/cron/ALERTS.txt" && grep -q "ALERT.*infra failure" "$IMP/$DAY.log" && grep -q "please run claude login" "$IMP/$DAY.log"'
new 21; closed; export FAKE_CLAUDE_RC=1 FAKE_CLAUDE_MSG="login required" TE_IMPROVE_INFRA_TRIES=1; imp >/dev/null; rc=$(imp)
chk "L3: infra cap reached -> gives up with incident, .done kept, infra count unchanged" \
  '[ "$rc" = 0 ] && grep -q "giving up today" <<<"$(inc)" && grep -q "infra" <<<"$(inc)" && [ -e "$IMP/$DAY.done" ] && [ ! -e "$IMP/$DAY.attempts" ] && [ "$(wc -l < "$FAKE_CLAUDE_LOG")" = 2 ]'
new 22; closed; export FAKE_CLAUDE_RC=1 FAKE_CLAUDE_MSG="segfault"; rc=$(imp)
chk "L4: non-auth failure -> attempts incremented to 2, no ALERT (control for L)" \
  'retried && [ ! -e "$TE_HOME/cron/ALERTS.txt" ] && [ ! -e "$IMP/$DAY.infra" ]'

# M: the structured learning row is required, and must be for this day with the full key set
new 20; closed; export FAKE_JSONL=0; rc=$(imp)
chk "M: no learning-data.jsonl row -> retry" '[ "$rc" = 0 ] && invoked && grep -q "not recorded as data" <<<"$(inc)" && [ ! -e "$IMP/$DAY.done" ]'
new 21; closed; export FAKE_JSONL=2; rc=$(imp)
chk "M2: row missing required keys -> retry" '[ "$rc" = 0 ] && grep -q "not recorded as data" <<<"$(inc)" && [ ! -e "$IMP/$DAY.done" ]'
new 22; closed; export FAKE_JSONL=3; rc=$(imp)
chk "M3: unparseable jsonl -> retry" '[ "$rc" = 0 ] && grep -q "not recorded as data" <<<"$(inc)" && [ ! -e "$IMP/$DAY.done" ]'
new 23; closed; export FAKE_JSONL=4; rc=$(imp)
chk "M4: a complete row for a DIFFERENT day does not count -> retry" '[ "$rc" = 0 ] && grep -q "not recorded as data" <<<"$(inc)" && [ ! -e "$IMP/$DAY.done" ]'
new 24; closed; mkdir -p "$IMP"; printf '%s\n' '{"day":"2026-11-30","traded":false,"result_r":null,"exit_reason":null,"mfe_r":null,"mae_r":null,"decision_quality":"no_setup","hypothesis":null,"hypothesis_status":"untested","sources":[],"change":null,"code_sha":"7f8d75b","planned_tp_r":null}' > "$IMP/learning-data.jsonl"; rc=$(imp)
chk "M5: appended valid row beside an older day's row -> accepted (positive control)" '[ "$rc" = 0 ] && invoked && [ -e "$IMP/$DAY.done" ] && ! grep -q "not recorded as data" <<<"$(inc)"'

# N: a passing change is only PROPOSED while the live-fill history is below TE_MIN_FILLS
fills2() { printf 'hdr\n%s,BUY,x,,,,,,,0.01,,,,,,,,,False\n' "$DAY" > "$TE_HOME/fills-opus.csv"; }
new 30; closed; fills2; export TE_DEPLOY=1 TE_MIN_FILLS=20 FAKE_EDIT=1 FAKE_RESULT="+0.8R on one buy"; rc=$(imp)
chk "N: below TE_MIN_FILLS -> proposed on the branch, main left untouched" \
  '[ "$rc" = 0 ] && grep -q "NOT deployed" <<<"$(inc)" && ! git -C "$T/repo" show -s --format=%s main | grep -q "auto/$DAY" && git -C "$T/repo" show -s --format=%s "auto/$DAY" | grep -q "auto/$DAY"'
new 31; closed; fills2; export TE_DEPLOY=1 TE_MIN_FILLS=1 FAKE_EDIT=1 FAKE_RESULT="+0.8R on one buy"; rc=$(imp)
chk "N2: at TE_MIN_FILLS -> deploys, the change is on main (positive control for N)" \
  '[ "$rc" = 0 ] && ! grep -q "NOT deployed" <<<"$(inc)" && git -C "$T/repo" show -s --format=%s main | grep -q "auto/$DAY"'

# O: RESULT line is mandatory, then compared with the fills log both ways
new 40; closed; export FAKE_RESULT=OMIT; rc=$(imp)
chk "O: verdict with NO RESULT line (no fills file) -> retry" 'retried && grep -q "no non-empty RESULT" <<<"$(inc)"'
new 41; closed; echo "$DAY,BUY,USDJPY" > "$TE_HOME/fills-opus.csv"; export FAKE_RESULT=OMIT; rc=$(imp)
chk "O2: NO RESULT line with a fill present -> retry (cannot skip the comparison)" 'retried && grep -q "no non-empty RESULT" <<<"$(inc)"'
new 42; closed; export FAKE_RESULT=""; rc=$(imp)
chk "O3: empty 'RESULT:' line -> retry" 'retried && grep -q "no non-empty RESULT" <<<"$(inc)"'
# O4 positive control: K2/K4/K5 and F accept a verdict that has a RESULT line

# P: structured row vs fills-opus.csv (header with an R column)
rfills() { printf 'day,side,symbol,R\n%s,1,USDJPY,0.8\n' "$DAY" > "$TE_HOME/fills-opus.csv"; }
new 43; closed; rfills; export FAKE_RESULT="+0.8R" FAKE_TRADED=false FAKE_R=null; rc=$(imp)
chk "P: row traded=false but a fill exists -> retry naming 'traded'" 'retried && grep -q "traded=False disagrees" <<<"$(inc)"'
new 44; closed; rfills; export FAKE_RESULT="+0.8R" FAKE_R=null; rc=$(imp)
chk "P2: result_r null on a day with a fill -> retry naming result_r" 'retried && grep -q "result_r must be a number" <<<"$(inc)"'
new 45; closed; rfills; export FAKE_RESULT="+0.8R" FAKE_R=0.3; rc=$(imp)
chk "P3: result_r 0.3 vs fills R 0.8 -> retry naming both" 'retried && grep -q "result_r=0.3 disagrees with fills-opus.csv R=0.8" <<<"$(inc)"'
new 46; closed; rfills; export FAKE_RESULT="+0.8R" FAKE_R=0.81; rc=$(imp)
chk "P4: result_r 0.81 vs fills R 0.8 (within tolerance) -> accepted" '[ "$rc" = 0 ] && [ -e "$IMP/$DAY.done" ] && [ ! -e "$IMP/$DAY.attempts" ]'
new 47; closed; echo "2020-01-01,1,USDJPY,0.8" > "$TE_HOME/fills-opus.csv"; export FAKE_RESULT="flat" FAKE_TRADED=true FAKE_R=0.8; rc=$(imp)
chk "P5: row traded=true but no fill for the day -> retry naming 'traded'" 'retried && grep -q "traded=True disagrees" <<<"$(inc)"'

# Q: infra regex only looks at the tail of the output
new 48; closed; export FAKE_CLAUDE_RC=124 FAKE_PAD=1 FAKE_CLAUDE_MSG="segfault"; rc=$(imp)
chk "Q: timeout rc 124, 'network'/'credential' only deep in fetched text -> agent failure (attempts=2, no ALERT, no infra)" \
  'retried && [ ! -e "$TE_HOME/cron/ALERTS.txt" ] && [ ! -e "$IMP/$DAY.infra" ]'
new 49; closed; export FAKE_CLAUDE_RC=124 FAKE_PAD=1 FAKE_CLAUDE_MSG="Invalid API key / please run claude login"; rc=$(imp)
chk "Q2: same deep text but a genuine auth message in the tail -> infra (ALERT, no attempts)" \
  '[ "$rc" = 0 ] && [ ! -e "$IMP/$DAY.attempts" ] && [ "$(cat "$IMP/$DAY.infra")" = 1 ] && grep -q "ALERT.*infra failure" "$TE_HOME/cron/ALERTS.txt"'

# R: hypothesis must be falsifiable in form
new 50; closed; export FAKE_HYP='"price tends to revert eventually"'; rc=$(imp)
chk "R: non-null hypothesis with no digit -> retry" 'retried && grep -q "hypothesis has no digit" <<<"$(inc)"'
new 51; closed; export FAKE_HYP='"retest entries beat sweeps over 10+ fills"'; rc=$(imp)
chk "R2: hypothesis 'over 10+ fills' -> accepted" '[ "$rc" = 0 ] && [ -e "$IMP/$DAY.done" ] && [ ! -e "$IMP/$DAY.attempts" ]'
new 52; closed; export FAKE_HYP=null; rc=$(imp)
chk "R3: null hypothesis stays allowed" '[ "$rc" = 0 ] && [ -e "$IMP/$DAY.done" ] && [ ! -e "$IMP/$DAY.attempts" ]'

# S: the row must say which code produced it
new 53; closed; export FAKE_JSONL=5; rc=$(imp)
chk "S: row missing code_sha -> retry naming it" 'retried && grep -q "missing keys code_sha" <<<"$(inc)"'
new 54; closed; export FAKE_JSONL=6; rc=$(imp)
chk "S2: row missing planned_tp_r -> retry naming it" 'retried && grep -q "missing keys planned_tp_r" <<<"$(inc)"'
# positive control for S/S2: default row (code_sha + planned_tp_r) accepted in F

# N3: an empty/headers-only fills file must still hold the cap, not fail open
new 32; closed; export TE_DEPLOY=1 TE_MIN_FILLS=20 FAKE_EDIT=1 FAKE_TRADED=false FAKE_R=null FAKE_RESULT="none, no trade"; printf 'hdr\n' > "$TE_HOME/fills-opus.csv"
MAIN_BEFORE=$(git -C "$T/repo" rev-parse main); rc=$(imp)   # the fixture repo is shared between cases, so compare main's sha, not its subject
chk "N3: no fills rows at all -> cap still holds (proposed, main sha unmoved)" \
  '[ "$rc" = 0 ] && grep -q "NOT deployed: 0 live fills" <<<"$(inc)" && [ "$(git -C "$T/repo" rev-parse main)" = "$MAIN_BEFORE" ]'

if [ "$FAILS" = 0 ]; then echo "ALL IMPROVE TESTS PASS"; else echo "IMPROVE TEST FAILURES: $FAILS"; exit 1; fi
