"""label-history: synthetic M5 bars with answers checkable by hand. Winter day (London = UTC), so the entry window opens 08:00 UTC."""
import importlib.util, os, sys, tempfile
os.environ["TE_HOME"] = tempfile.mkdtemp(prefix="te-test-")
HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
import pandas as pd
from executor import config

intraday = config.research_import()
spec = importlib.util.spec_from_file_location("label_history", os.path.join(HERE, "..", "scripts", "label-history.py"))
lh = importlib.util.module_from_spec(spec); spec.loader.exec_module(lh)
from executor import shadow
_orig_spread_for = shadow.spread_for
shadow.spread_for = lambda day, intr, pair, hour, *a, **k: (1.0, "model")   # 1 pip = 0.01, same patch the script applies
FAILS = 0
def check(name, ok, detail=""):
    global FAILS
    print(("PASS  " if ok else "FAIL  ") + name + (f"  {detail}" if detail else ""))
    FAILS += (not ok)

DAY = pd.Timestamp("2026-01-13")
def bar(o, c, h=None, l=None):
    return dict(open=o, high=max(o, c) if h is None else h, low=min(o, c) if l is None else l, close=c)
def base(spike):
    """flat 150.00 from the previous midnight; at 08:00 one bar closes `spike` away (z ~ 4.8 -> fade). Returns (index list, rows)."""
    idx = list(pd.date_range(DAY - pd.Timedelta(days=1), DAY + pd.Timedelta(hours=8) - pd.Timedelta(minutes=5), freq="5min"))
    rows = [dict(open=150.0, high=150.01, low=149.99, close=150.0) for _ in idx]
    idx.append(DAY + pd.Timedelta(hours=8)); rows.append(bar(150.0, 150.0 + spike) if spike else dict(open=150.0, high=150.01, low=149.99, close=150.0))
    return idx, rows
def extend(idx, rows, fn, until="13:30"):
    """append bars 08:05..until; fn(ts, entry_open) -> bar dict. The last pushed close is the entry open (next bar open = prior close)."""
    last = rows[-1]["close"]
    for ts in pd.date_range(idx[-1] + pd.Timedelta(minutes=5), DAY + pd.Timedelta(until + ":00" if len(until) == 5 else until), freq="5min"):
        b = fn(ts, last); idx.append(ts); rows.append(b); last = b["close"]
def run(idx, rows):
    bars = pd.DataFrame(rows, index=pd.DatetimeIndex(idx, name="utc"))
    return lh.label_day(bars, DAY.date(), intraday)

# 1. clean winner: +0.30 spike at 08:00 -> SHORT; price then steps down 0.10/bar, never trades above the entry
idx, rows = base(0.30); extend(idx, rows, lambda ts, p: bar(p, p - 0.10, h=p))
out, _ = run(idx, rows)
f = [r for r in out if r["first_signal"]][0]
sd = f["stop_pips"] * 0.01
check("winner: first signal is the 08:00 bar, short", f["asof_bar"].endswith("08:00:00") and f["side"] == -1, f"{f['asof_bar']} side {f['side']}")
check("winner: entry = next open 150.30", abs(f["entry"] - 150.30) < 1e-9)
check("winner: exit reason time", f["exit_reason"] == "time", f["exit_reason"])
exp = (f["entry"] - f["exit"] - 0.01) / sd          # short exit pays 1 pip spread on the ask; entry is the bid
check("winner: result_r = (entry-exit-1pip)/stop", abs(f["result_r"] - exp) < 0.01 * exp and f["result_r"] > 2, f"{f['result_r']} vs {exp:.3f}")
check("winner: MAE tiny (1 pip spread only), label correct", f["mae_r"] < 0.2 and f["decision_quality"] == "correct", f"mae {f['mae_r']} {f['decision_quality']}")
check("winner: MFE >= result", f["mfe_r"] >= f["result_r"] - 1e-6, f"mfe {f['mfe_r']}")

# 2. stop-out / wrong side: same SHORT signal, price keeps rising 0.10/bar until the stop at entry + 3*ATR
idx, rows = base(0.30); extend(idx, rows, lambda ts, p: bar(p, p + 0.10, l=p))
out, _ = run(idx, rows)
f = [r for r in out if r["first_signal"]][0]
check("stop-out: exit reason stop, result exactly -1R", f["exit_reason"] == "stop" and abs(f["result_r"] + 1.0) < 1e-6, f"{f['exit_reason']} {f['result_r']}")
check("stop-out: stop = entry + stop distance", abs(f["stop"] - (f["entry"] + f["stop_pips"] * 0.01)) < 1e-4)
check("stop-out: label wrong_side", f["decision_quality"] == "wrong_side", f["decision_quality"])

# 3. a session with no signal: flat all morning -> one no_setup row, nothing traded
idx, rows = base(0.0); extend(idx, rows, lambda ts, p: dict(open=150.0, high=150.01, low=149.99, close=150.0))
out, pend = run(idx, rows)
check("LABEL_VERSION mech-2", lh.LABEL_VERSION == "mech-2")
check("no signal: exactly one no_setup row, not traded", len(out) == 1 and out[0]["decision_quality"] == "no_setup" and out[0]["traded"] is False and out[0]["kind"] == "no_signal", str(out))

# 4. the label table itself, by hand
for args, want in [((1.0, 1.2, 0.1), "correct"), ((1.0, 1.5, 0.6), "early"), ((-0.2, 1.1, 0.5), "late"),
                   ((-1.0, 0.1, 1.0), "wrong_side"), ((0.1, 0.2, 0.3), "scratch"), ((-0.3, 0.2, 0.4), "scratch")]:
    check(f"classify{args} -> {want}", lh.classify(*args) == want, lh.classify(*args))

# 5. refuses the live learning file
try:
    lh.main(["--out", "/tmp/learning-data.jsonl", "--limit", "1"]); ok = False
except SystemExit as e:
    ok = e.code != 0
check("refuses learning-data.jsonl", ok)

shadow.spread_for = _orig_spread_for
if FAILS:
    print(f"{FAILS} FAILED"); sys.exit(1)
print("LABEL HISTORY OK")
