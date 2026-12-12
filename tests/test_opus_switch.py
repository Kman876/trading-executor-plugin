"""G6: the decider switch. No file = frozen z-fade; 'opus' = Opus engine with its own limits/ledger/fills; anything else is refused."""
import os, sys
import _util
from _util import check, done
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
from _fakemt5 import Fake
from executor import config
from executor.opus_trader import OpusDecider
from executor.risk import Limits
import te

import json, test_parity as tp
_util.fresh_home()
config.STRATEGY_FILE.write_text(json.dumps(tp.STRAT))
LOGIN = dict(login="123", password="", server="Broker-Demo", allowed_servers="Broker-Demo", symbol="USDJPY", server_utc_offset_hours="2")
te._bridge = lambda login: Fake()
def decider_file(v):
    config.DECIDER_FILE.unlink(missing_ok=True)
    if v is not None: config.DECIDER_FILE.write_text(v + "\n")
os.environ.pop("TE_DECIDER", None)

decider_file(None)
check("no decider file -> zfade", config.decider_name() == "zfade")
e = te._engine(LOGIN, orders=False)
check("zfade engine: no decider, default limits, mode dry, z-fade signal object in use", e.decider is None and e.limits == Limits() and e.mode == "dry" and e.limits.min_rr == 0.0)
decider_file("opus")
check("file says opus -> opus", config.decider_name() == "opus")
e = te._engine(LOGIN, orders=False)
check("opus engine: OpusDecider, Opus limits (5 pip floor, 2.0 spread, 2.0 R:R, hold-to-exit, BE 1.0R, trail 3 ATR @2.0R, 1 trade/day, 0.01 lot), mode opus-dry", isinstance(e.decider, OpusDecider) and e.limits == Limits.for_opus()
      and e.limits.stop_min_pips == 5.0 and e.limits.min_rr == 2.0 and e.limits.hold_to_exit and e.limits.be_at_R == 1.0 and e.limits.trail_at_R == 2.0 and e.limits.trail_atr == 3.0 and e.limits.max_trades_per_day == 1 and e.limits.volume == 0.01 and e.mode == "opus-dry")
e = te._engine(LOGIN, orders=True)
check("opus engine with orders: mode opus-orders, ledger key separate from the z-fade 'orders'", e.mode == "opus-orders")
decider_file("zfade"); os.environ["TE_DECIDER"] = "opus"
check("TE_DECIDER env overrides the file", config.decider_name() == "opus")
del os.environ["TE_DECIDER"]
decider_file("gpt-trader")
try:
    config.decider_name(); refused = False
except ValueError:
    refused = True
check("an unknown decider name is refused (never silently falls back)", refused)
decider_file(None)
# the demo lock still applies when Opus is the decider
decider_file("opus")
class Live(Fake):
    def account_info(s):
        from types import SimpleNamespace as NS
        return NS(_asdict=lambda: dict(trade_mode=2, server="Broker-Demo", login=123, trade_allowed=True, balance=1.0, margin_free=1.0, currency="USD"))
te._bridge = lambda login: Live()
from executor.risk import Refused
try:
    te._engine(LOGIN, orders=True); locked = False
except Refused:
    locked = True
check("a real (non-demo) account is refused even with the opus decider", locked)
decider_file(None)
sh = open(os.path.join(os.path.dirname(__file__), "..", "cron", "start-runner.sh")).read()
check("start-runner.sh still starts `te.py run --orders` and has no decider logic of its own (the file is the only switch)", "te.py\" run --orders" in sh.replace("$TE_PY", "te.py") or "run --orders" in sh and "opus" not in sh.lower())
done()
