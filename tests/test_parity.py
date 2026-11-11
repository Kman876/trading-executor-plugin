"""G1/G2: the bar-by-bar Engine must reproduce intraday.run trades exactly. `--real` uses cached Dukascopy days."""
import os, sys, tempfile, datetime as dt
os.environ["TE_HOME"] = tempfile.mkdtemp(prefix="te-test-")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import numpy as np, pandas as pd
from executor import config, sim

intraday = config.research_import()
FAILS = 0
def check(name, ok, detail=""):
    global FAILS
    print(("PASS  " if ok else "FAIL  ") + name + (f"  {detail}" if detail else ""))
    FAILS += (not ok)

P = {"n": 24, "k": 1.5, "er_max": 1.0, "er_n": 24, "stop": 3.0, "tgt": False, "max_trades": 2}
STRAT = {"cid": "174d3504", "session": "london", "pair": "USDJPY", "family": "zfade", "params": P}

def synthetic(days=40, seed=7):
    rng = np.random.default_rng(seed)
    start = pd.Timestamp("2026-03-02")
    idx = pd.date_range(start, periods=days * 288, freq="5min")
    vol = 0.03 * np.exp(0.6 * np.sin(np.arange(len(idx)) / 400))          # slow volatility waves so z>=1.5 fires often
    close = 150 + np.cumsum(rng.normal(0, vol)) + 0.4 * np.sin(np.arange(len(idx)) / 60)
    openp = np.r_[close[0], close[:-1]]
    hi = np.maximum(openp, close) + np.abs(rng.normal(0, vol / 2))
    lo = np.minimum(openp, close) - np.abs(rng.normal(0, vol / 2))
    return pd.DataFrame({"open": openp, "high": hi, "low": lo, "close": close}, index=pd.DatetimeIndex(idx, name="utc"))

def compare(D, days, label):
    tr, _ = intraday.run(D, "london", "zfade", P, days=days)
    s = sim.replay(D, STRAT, days)
    got = pd.DataFrame(s.log)
    check(f"{label}: trade count", len(got) == len(tr), f"backtest {len(tr)} vs engine {len(got)}")
    if len(got) == len(tr) and len(tr):
        ok = (got.side.values == tr.side.values).all() and (got.entry_t.values == tr.entry_t.values).all() \
            and (got.exit_t.values == tr.exit_t.values).all() \
            and np.allclose(got.entry.values, tr.entry.values, atol=1e-9) and np.allclose(got.exit.values, tr.exit.values, atol=1e-9) \
            and (got.reason.values == tr.reason.values).all()
        check(f"{label}: side/entry/exit time+price/reason identical", ok)
    return len(tr)

if __name__ == "__main__":
    bars = synthetic()
    prof = {h: 1.0 for h in range(24)}
    D = intraday.build_D("USDJPY", bars, prof, "synthetic")
    days = sorted({d for d in bars.index.date if dt.date.weekday(d) < 5})[3:]
    n = compare(D, days, "synthetic")
    check("synthetic data produced enough trades to be meaningful", n >= 15, f"{n} trades")
    if "--real" in sys.argv:
        D = intraday.prepare("USDJPY")
        all_days = sorted({d for d in D["bars"].index.date if dt.date.weekday(d) < 5})[-60:]
        n = compare(D, all_days, "real Dukascopy last 60 days")
        check("real data produced trades", n >= 5, f"{n} trades")
    print("PASS ALL" if not FAILS else f"{FAILS} FAILED")
    sys.exit(1 if FAILS else 0)
