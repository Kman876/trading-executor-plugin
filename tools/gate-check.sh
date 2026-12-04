#!/bin/bash
# Runs every offline gate. G7/G8 need the PS4 bridge and the user's demo login: `te.py status`, `te.py run`.
# Tests are DISCOVERED, not listed. A hardcoded list silently skipped test_blackbox, test_exit_mgmt and
# test_opus_direction for months, and cron/improve-prompt.md step 4 REQUIRES the nightly agent to add a test
# for any logic change - a test that is never run is not a gate. Discovery means a new tests/test_*.py or
# tests/test_*.sh is enforced the moment it lands. te-improve.sh protects this file and lets the agent ADD
# tests but not modify existing ones, so discovery cannot be used to weaken the suite.
cd "$(dirname "$0")/.." || exit 1
PY=${PY:-$HOME/trading-researcher/.venv/bin/python}
rc=0
for f in tests/test_*.py; do
  [ -e "$f" ] || continue
  t=$(basename "$f" .py)
  echo "=== $t"
  # test_parity must run against the real cached bars: without --real it proves nothing about the engine.
  $PY "$f" $( [ "$t" = test_parity ] && echo --real ) || rc=1
done
for f in tests/test_*.sh; do
  [ -e "$f" ] || continue
  echo "=== $(basename "$f" .sh)"; bash "$f" || rc=1
done
[ -f .claude-plugin/plugin.json ] && command -v claude >/dev/null && { echo "=== claude plugin validate"; claude plugin validate . || rc=1; }
[ $rc = 0 ] && echo "ALL OFFLINE GATES PASS" || echo "GATE FAILURE"
exit $rc
