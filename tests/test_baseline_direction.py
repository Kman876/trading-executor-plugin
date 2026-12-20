"""baseline direction filter: a short-only paying day is NOT a setup under long-only, IS one when shorts are allowed."""
import _util
from _util import check
import pandas as pd
from executor import baseline, config, opus_trader
import os
src = open(os.path.join(os.path.dirname(__file__), 'test_baseline.py')).read().split('def run(')[0]   # reuse mk/DAY without running its checks
import types; tb = types.SimpleNamespace(); exec(src, tb.__dict__)
intraday = config.research_import()
bars = tb.mk(0.30)                      # +0.30 spike, fade = SHORT
def sf(**kw): return baseline.setup_fact(tb.DAY.date(), bars=bars, intraday=intraday, **kw)
check("source of truth is two-way", opus_trader.LONG_ONLY is False)
lo, both = sf(long_only=True), sf(long_only=False)
check("short-only day, long-only: no setup, skipped counted", lo["setup_existed"] is False and lo["disallowed_signals_skipped"] >= 1, str(lo))
check("same day, shorts allowed: setup exists", both["setup_existed"] is True and both["disallowed_signals_skipped"] == 0, str(both))
check("default follows opus_trader.LONG_ONLY (two-way: short-only day is a setup)", sf()["setup_existed"] is True)
print('DIRECTION OK' if not _util.FAILS else f'{_util.FAILS} FAILED')
raise SystemExit(1 if _util.FAILS else 0)
