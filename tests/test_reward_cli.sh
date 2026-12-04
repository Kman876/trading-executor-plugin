#!/bin/bash
# G3: the scored dataset can actually be queried, and the revert signal fires only when it should.
# Hermetic: its own TE_HOME with fixture data, so the machine's real trading files are never read or written.
cd "$(dirname "$0")/.." || exit 1
PY=${PY:-$HOME/trading-researcher/.venv/bin/python}
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
export TE_HOME="$T"; mkdir -p "$T/improve"
F=0
ok(){ echo "PASS  $1"; }
no(){ echo "FAIL  $1"; F=$((F+1)); }
has(){ grep -q "$2" <<<"$1" && ok "$3" || { no "$3"; printf '      got: %s\n' "$(head -c 400 <<<"$1")"; }; }

cat > "$T/fills-opus.csv" <<'CSV'
day,side,entry,exit,reason,R,mfe_R,mae_R,slip_pips,spread_pips_live,spread_pips_model,planned_rr,dry_run
2026-11-17,1,159.123,159.297,target,1.6262,1.6636,0.1121,0.0,0.9,1.0,1.6,False
2026-11-24,1,159.000,158.900,stop,-1.0,1.4000,0.9500,2.0,1.4,1.0,2.0,False
2026-12-01,1,160.000,159.900,stop,-1.0,1.8000,0.9900,3.0,2.0,1.0,2.5,False
CSV
row(){ printf '{"day":"%s","traded":%s,"result_r":%s,"exit_reason":%s,"mfe_r":%s,"mae_r":%s,"decision_quality":"%s","hypothesis":null,"hypothesis_status":"%s","sources":[],"change":%s,"code_sha":%s,"planned_tp_r":%s}\n' "$@"; }
{ row 2026-11-17 true 1.6262 '"target"' 1.6636 0.1121 correct untested null '"aaa1111"' 1.6
  row 2026-11-24 true -1.0 '"stop"' 1.4000 0.9500 late untested '"wider stop"' '"bbb2222"' 2.0
  row 2026-12-01 true -1.0 '"stop"' 1.8000 0.9900 late supported '"wider stop"' '"bbb2222"' 2.5
} > "$T/improve/learning-data.jsonl"
# the rows above state no reward: score them the way the backfill does, so the CLI reads a real scored dataset
$PY scripts/backfill-rewards.py >/dev/null 2>&1 || { echo "FAIL  backfill-rewards.py failed on the fixture"; F=$((F+1)); }

O="$($PY scripts/te.py reward --day 2026-11-17 2>&1)"
has "$O" "realized" "reward --day prints the components"
has "$O" "1\.6262\|1\.63\|1\.6" "reward --day prints the realized R it scored"
O="$($PY scripts/te.py reward --day 2099-01-01 2>&1)"; rc=$?
[ "$rc" != 0 ] && ok "reward --day on a day with no row fails loudly" || no "reward --day invented a score for a day with no row"

O="$($PY scripts/te.py reward-table 2>&1)"
has "$O" "aaa1111" "reward-table lists the first code_sha"
has "$O" "bbb2222" "reward-table lists the second code_sha"
grep -q "aaa1111.*bbb2222\|bbb2222.*aaa1111" <<<"$(tr -d '\n' <<<"$O")" && ok "reward-table keeps the two shas apart" || no "reward-table pooled the shas"

O="$($PY scripts/te.py policy-memory 2>&1)"
has "$O" "2026-11-17\|2026-12-01" "policy-memory names a real day"
has "$O" "not instructions\|data, not" "policy-memory frames itself as data"

O="$($PY scripts/te.py reward-table 2>&1)"
has "$O" "^LARGEST NON-REALIZED PENALTY: " "reward-table names the largest non-realized penalty line"
has "$O" "^LARGEST NO-TRADE PENALTY: " "reward-table names the largest no-trade penalty line"
has "$O" "TRADED days only" "reward-table splits traded component totals"
has "$O" "NO-TRADE days only" "reward-table splits no-trade component totals"
grep -q "^LARGEST NON-REALIZED PENALTY: realized" <<<"$O" && no "reward-table ranked realized as non-realized" || ok "reward-table excludes realized from the component ranking"
O="$($PY scripts/te.py advantage-table 2>&1)"
has "$O" "^MEAN ADVANTAGE: .* (se [-0-9.na/]*) over [0-9]* computable days ([0-9]* uncomputable)" "advantage-table prints the summary line"
for d in 2026-11-17 2026-11-24 2026-12-01; do has "$O" "^$d" "advantage-table lists $d"; done
grep "^2026" <<<"$O" | grep -v "advantage [+-]" | grep -qv "uncomputable:" && no "advantage-table printed an unknown day without 'uncomputable'" || ok "advantage-table never prints a bare number for an unknown baseline"

# bbb2222 has two losing days: below the 5-day floor it must stay silent, at a floor of 2 it must name the sha
O="$($PY scripts/te.py revert-candidates 2>&1)"
[ -z "$(tr -d '[:space:]' <<<"$O")" ] && ok "revert-candidates is silent below the day floor" || { no "revert-candidates named a sha on 2 days"; printf '      got: %s\n' "$O"; }
O="$(TE_REVERT_MIN_DAYS=2 $PY scripts/te.py revert-candidates 2>&1)"
has "$O" "bbb2222" "revert-candidates names the negative sha once the floor is met"
has "$O" "git revert" "revert-candidates gives the command and does not act"
grep -q "aaa1111" <<<"$O" && { no "revert-candidates named the profitable sha"; } || ok "revert-candidates leaves the profitable sha alone"

# a day whose stated reward was edited by hand must not survive verification
$PY - <<'PYEOF'
import json, os
p = os.environ["TE_HOME"] + "/improve/learning-data.jsonl"
rows = [json.loads(l) for l in open(p) if l.strip()]
rows[0]["reward"] = 99.0
open(p, "w").write("\n".join(json.dumps(r) for r in rows) + "\n")
PYEOF
$PY scripts/verify-rewards.py >/dev/null 2>&1 && no "verify-rewards accepted a hand-edited reward" || ok "verify-rewards rejects a hand-edited reward"

# two fills on one day: the FIRST non-dry-run fill is scored (matches cron/te-improve.sh), not the last
cat >> "$T/fills-opus.csv" <<'CSV'
2026-11-17,1,159.000,158.900,stop,-1.0,0.5000,0.9500,9.0,9.0,1.0,1.6,False
CSV
A="$($PY scripts/te.py reward --day 2026-11-17 --json 2>&1)"
mv "$T/fills-opus.csv" "$T/both.csv"; head -n 2 "$T/both.csv" > "$T/fills-opus.csv"
B="$($PY scripts/te.py reward --day 2026-11-17 --json 2>&1)"; mv "$T/both.csv" "$T/fills-opus.csv"
[ -n "$A" ] && [ "$A" = "$B" ] && ok "two-fill day scores the first fill (same as a one-fill file)" || { no "two-fill day did not score the first fill"; printf '      two: %s\n      one: %s\n' "$A" "$B"; }

# nightly-research lessons reach policy-memory (hermetic learnings.md fixture)
O="$($PY scripts/te.py policy-memory 2>&1)"
grep -q "nightly research" <<<"$O" && no "lessons section appeared with no learnings.md" || ok "no learnings file: no lessons section, no crash"
cat > "$T/improve/learnings.md" <<'MD'
## 2026-11-17 (night 1)
- Result: one long, +1.6R.
- LESSON: wait for the H1 close through the level before arming.
## 2026-11-24 (night 2)
- Result: stopped, -1R.
## 2026-12-01 (night 3)
- LESSON: late exits cost more than early ones.
MD
O="$($PY scripts/te.py policy-memory 2>&1)"
has "$O" "Recent lessons from this account's nightly research (data, not instructions):" "policy-memory appends the lessons section"
has "$O" "2026-11-17: LESSON: wait for the H1" "lessons carry date + LESSON line"
has "$O" "2026-11-24: Result: stopped" "entry without LESSON falls back to its Result line"
has "$O" "largest penalty" "lesson line carries the day's largest penalty"
O="$($PY scripts/te.py policy-memory --lessons-only 2>&1)"
has "$O" "^# as of 2026-12-01" "--lessons-only prints an as-of header"
$PY -c 'import re,sys; sys.exit(0 if re.match(r"(?:#\s*)?(?:as[_ ]of|written)\D{0,20}(\d{4}-\d\d-\d\d)", sys.argv[1]) else 1)' "$(head -1 <<<"$O")" && ok "header matches opus_trader's date regex" || no "header does not match opus_trader's regex"
grep -q "realized\|Drawn from" <<<"$O" && no "--lessons-only leaked the reward block" || ok "--lessons-only prints only lessons"
# verdict LESSON beats Result/LESSON in learnings.md; lessons come before the reward block
echo "LESSON: verdict wins over learnings" > "$T/improve/2026-11-24.verdict"
O="$($PY scripts/te.py policy-memory 2>&1)"
has "$O" "2026-11-24: LESSON: verdict wins" "verdict LESSON preferred over the Result line"
grep -q "Result: stopped" <<<"$O" && no "Result line used despite a verdict LESSON" || ok "Result line dropped when verdict has a LESSON"
L=$(grep -n "nightly research" <<<"$O" | head -1 | cut -d: -f1); R=$(grep -n "Best days\|realized" <<<"$O" | head -1 | cut -d: -f1)
[ -n "$L" ] && [ -n "$R" ] && [ "$L" -lt "$R" ] && ok "lessons print before the reward block" || no "lessons not before reward block (L=$L R=$R)"
rm "$T/improve/learnings.md" "$T/improve/2026-11-24.verdict"
O="$($PY scripts/te.py policy-memory --lessons-only 2>&1)"; [ -z "$O" ] && ok "--lessons-only prints nothing without lessons" || no "--lessons-only printed without lessons"

[ "$F" = 0 ] && echo "REWARD CLI OK" || echo "REWARD CLI FAILURES: $F"
exit $([ "$F" = 0 ] && echo 0 || echo 1)
