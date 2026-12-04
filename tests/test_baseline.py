"""baseline (F8): synthetic bars, hand-checkable. _util sets a throwaway TE_HOME before anything imports executor."""
import _util
from _util import check
import pandas as pd
from executor import baseline, config, reward, shadow

intraday = config.research_import()
DAY = pd.Timestamp("2026-01-13")     # winter: London = UTC, session window opens 08:00 UTC
def mk(spike, until="13:30"):
    idx = list(pd.date_range(DAY - pd.Timedelta(days=1), DAY + pd.Timedelta(hours=8) - pd.Timedelta(minutes=5), freq="5min"))
    rows = [dict(open=150.0, high=150.01, low=149.99, close=150.0) for _ in idx]
    c = 150.0 + spike
    idx.append(DAY + pd.Timedelta(hours=8)); rows.append(dict(open=150.0, high=max(150.0, c) + .005, low=min(150.0, c) - .005, close=c))
    last = c
    for ts in pd.date_range(idx[-1] + pd.Timedelta(minutes=5), DAY + pd.Timedelta(until + ":00"), freq="5min"):
        nc = last - 0.10 * (1 if spike > 0 else -1) if spike else last    # keep stepping back toward the fade direction
        idx.append(ts); rows.append(dict(open=last, high=max(last, nc), low=min(last, nc), close=nc)); last = nc
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx, name="utc"))

def run(bars): return baseline.baseline_day(DAY.date(), bars=bars, intraday=intraday)

b = run(mk(-0.30))
check("spike day computable, traded, setup existed", b["computable"] and b["traded"] and b["setup_existed"], str(b["reason"]))
check("fade of a -0.30 dip (long) wins (result_r > 0)", b["row"]["result_r"] > 0, str(b["row"]))
check("scored with reward.score, version read from reward", b["version"] == reward.VERSION and b["score"]["version"] == reward.VERSION)
check("score equals reward.score of its own row", b["score"]["total"] == reward.score(b["row"])["total"])

f = run(mk(0.0))
check("flat day: computable, no trade, no_setup, total 0.0 by measurement", f["computable"] and not f["traded"] and not f["setup_existed"] and f["score"]["total"] == 0.0)

short = mk(-0.30).loc[:DAY + pd.Timedelta(hours=10)]       # session still in progress / cache stops early
u = run(short)
check("uncomputable day says so", u["computable"] is False and u["score"] is None and "bars end" in u["reason"], u["reason"])
check("uncomputable baseline is not 0.0", u["traded"] is None and u["setup_existed"] is None)

opus = dict(day=str(DAY.date()), traded=False, decision_quality="no_setup", hypothesis_status="untested")
a = baseline.advantage(DAY.date(), opus, bars=short, intraday=intraday)
check("advantage with uncomputable baseline is None, never 0.0", a["advantage"] is None and "uncomputable" in a["reason"], str(a["advantage"]))
a = baseline.advantage(DAY.date(), None, bars=mk(-0.30), intraday=intraday)
check("advantage with no learning row is None", a["advantage"] is None)
a = baseline.advantage(DAY.date(), opus, bars=mk(-0.30), intraday=intraday)
check("declined a winning fade: advantage = 0 - baseline total", a["advantage"] == round(0.0 - b["score"]["total"], 4) and a["advantage"] < 0, str(a["advantage"]))

sf = baseline.setup_fact(DAY.date(), bars=mk(-0.30), intraday=intraday)
check("setup_fact True when the rule would enter", sf["setup_existed"] is True and sf["baseline_total"] == b["score"]["total"])
check("setup_fact False on a covered flat day", baseline.setup_fact(DAY.date(), bars=mk(0.0), intraday=intraday)["setup_existed"] is False)
sn = baseline.setup_fact(DAY.date(), bars=short, intraday=intraday)
check("setup_fact is None (not False) when uncovered", sn["setup_existed"] is None and sn["baseline_total"] is None and sn["reason"])
check("hermetic: TE_HOME is a throwaway dir", "te-test-" in str(config.TE_HOME))
check("spread_for restored after the baseline run", shadow.spread_for.__name__ == "spread_for")
print("BASELINE OK" if not _util.FAILS else f"{_util.FAILS} FAILED")
raise SystemExit(1 if _util.FAILS else 0)

# like-for-like advantage: same giveback gate, cost excluded from the decision gap
bw = baseline.baseline_day(DAY.date(), bars=mk(-0.30), intraday=intraday)
check("baseline row carries planned_tp_r", bw["row"]["planned_tp_r"] == 2.5 and "giveback gate fixed" not in " ".join(bw["score"]["notes"]))
bw2 = baseline.baseline_day(DAY.date(), bars=mk(-0.30), intraday=intraday, planned_tp_r=1.5)
check("baseline takes the Opus planned_tp_r when given", bw2["row"]["planned_tp_r"] == 1.5)
op = dict(day=str(DAY.date()), traded=True, result_r=0.5, mfe_r=0.5, mae_r=0.1, decision_quality="correct", exit_reason="tp", hypothesis_status="untested", planned_tp_r=1.5)
a1 = baseline.advantage(DAY.date(), op, None, bars=mk(-0.30), intraday=intraday)
a2 = baseline.advantage(DAY.date(), op, dict(slip_pips=2.0, spread_pips_live=2.0, spread_pips_model=1.0), bars=mk(-0.30), intraday=intraday)
check("advantage excludes cost: a costly fill leaves it unchanged", a1["advantage"] == a2["advantage"], f"{a1['advantage']} {a2['advantage']}")
check("advantage_incl_cost carries the cost", a2["advantage_incl_cost"] < a1["advantage_incl_cost"] and "advantage" in a2)
