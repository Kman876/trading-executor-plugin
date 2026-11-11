#!/bin/bash
# G7: break each Opus rail in a scratch copy and require the Opus tests to go red. A control run on the unmutated copy must be green.
PLUG="$(cd "$(dirname "$0")/.." && pwd)"
PY=${PY:-$HOME/trading-researcher/.venv/bin/python}
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
rc=0
run_tests() { for t in test_opus_parse test_opus_retest test_opus_engine test_opus_broker test_opus_report; do (cd "$1" && $PY tests/$t.py >/dev/null 2>&1) || return 1; done; }
cp -r "$PLUG" "$W/ctl"; rm -rf "$W/ctl/graphify-out"
run_tests "$W/ctl" && echo "control (no mutation): tests green" || { echo "CONTROL FAILED: tests are red without any mutation"; exit 1; }
mutate() {  # name file old new
  rm -rf "$W/m"; cp -r "$W/ctl" "$W/m"
  $PY -I - "$W/m/$2" "$3" "$4" <<'PYEOF' || { echo "MUTATION NOT APPLIED: $1 (pattern missing)"; rc=1; return; }
import sys
p, old, new = sys.argv[1:]
s = open(p).read()
assert old in s, "pattern missing"
open(p, "w").write(s.replace(old, new, 1))
PYEOF
  if run_tests "$W/m"; then echo "NOT CAUGHT: $1"; rc=1; else echo "caught: $1"; fi
}
mutate "level-side check removed"       executor/opus_trader.py 'if not (stop < level < ref if side > 0 else ref < level < stop):' 'if False:'
mutate "tp-side check removed"          executor/opus_trader.py 'if not (stop < ref < tp if side > 0 else tp < ref < stop):' 'if not (stop < ref if side > 0 else ref < stop):'
mutate "flat-only entry (CLOSE while flat allowed)" executor/opus_trader.py 'allowed = POS_ACTIONS if in_position else FLAT_ACTIONS' 'allowed = FLAT_ACTIONS + POS_ACTIONS'
mutate "error means WAIT removed"       executor/opus_trader.py 'except Exception as e:                                   # includes TimeoutExpired' 'except ZeroDivisionError as e:                                   # includes TimeoutExpired'
mutate "retest: new-extreme cancel removed"   executor/opus_trader.py 'if broke:' 'if False:'
mutate "retest: failed-retest cancel removed" executor/opus_trader.py 'if not held:' 'if False:'
mutate "retest: stale-confirmation guard removed" executor/opus_trader.py 'if ts != after.index[-1]:' 'if False:'
mutate "retest: expiry removed"               executor/opus_trader.py 'if n >= RETEST_BARS:' 'if False:'
mutate "retest: Opus buys at market again (arming skipped)" executor/opus_trader.py '            return None
        state, why, rl = retest_state' '            return OpusSignal(side=side, stop_price=d["stop"], tp_price=d["tp"], ref_price=d["ref"], note="x")
        state, why, rl = retest_state'
mutate "free-form CLOSE restored"             executor/opus_trader.py 'return "HOLD"
' 'return "CLOSE"
'
mutate "one-trade-per-day cap removed"  executor/engine.py 'if self.trades_today >= self.cap:' 'if False:'
mutate "R:R floor removed"              executor/engine.py 'if self.limits.min_rr and tp_dist <' 'if False and tp_dist <'
mutate "price-drift guard removed"      executor/engine.py 'if abs(px - s.ref_price) / pip > MAX_DRIFT_PIPS:' 'if False:'
mutate "force-flat/kill switch order (Opus asked before kill switch)" executor/engine.py 'if kill_switch_on():' 'if False:'
mutate "prompt_sha no longer logged"    executor/opus_trader.py 'prompt_sha=prompt_sha(), model=MODEL, ' ''
mutate "raw reply truncated again"      executor/opus_trader.py 'raw=raw, chart=bool(png)' 'raw=raw[-1500:], chart=bool(png)'
mutate "abort flag removed"             scripts/te.py 'ABORT RULE TRIPPED' 'ABORT RULE OK'
[ $rc = 0 ] && echo "ALL MUTATIONS CAUGHT" || echo "MUTATION GAP"
exit $rc
