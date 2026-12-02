#!/bin/bash
# Runs every offline gate (G1-G6). G7/G8 need the PS4 bridge and the user's demo login: `te.py status`, `te.py run`.
cd "$(dirname "$0")/.." || exit 1
PY=${PY:-$HOME/trading-researcher/.venv/bin/python}
rc=0
for t in test_parity test_risk test_engine test_broker test_journal test_runner test_quotelog test_shadow test_opus_parse test_opus_retest test_opus_engine test_opus_broker test_opus_switch test_opus_report test_modes; do
  echo "=== $t"; $PY tests/$t.py $( [ "$t" = test_parity ] && echo --real ) || rc=1
done
echo "=== test_cron (G10)"; bash tests/test_cron.sh || rc=1
echo "=== test_improve"; bash tests/test_improve.sh || rc=1
[ -f .claude-plugin/plugin.json ] && command -v claude >/dev/null && { echo "=== claude plugin validate"; claude plugin validate . || rc=1; }
[ $rc = 0 ] && echo "ALL OFFLINE GATES PASS" || echo "GATE FAILURE"
exit $rc
