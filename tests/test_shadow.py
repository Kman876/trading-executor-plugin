"""Shadow signal recorder: replays the frozen signal over closed bars (read-only, hindsight). Parity with the backtest, spread/label sources, conventions."""
import _util
_util.fresh_home()
from _util import check, done
import datetime as dt
import json
import pandas as pd
from executor import config, sim, shadow
import test_parity as tp

intraday = config.research_import()
bars = tp.synthetic()
D = intraday.build_D("USDJPY", bars, {h: 1.0 for h in range(24)}, "synthetic")
days = sorted({d for d in bars.index.date if dt.date.weekday(d) < 5})[3:]
one = dict(tp.STRAT, params=dict(tp.P, max_trades=1))
t1 = pd.DataFrame(sim.replay(D, one, days).log); t1["day"] = pd.to_datetime(t1.entry_t).dt.date
snapshot = bars.copy()
before = {f.name: (f.stat().st_size if f.is_file() else -1) for f in config.TE_HOME.iterdir()}      # the backtest above journals into the throwaway TE_HOME; shadow must add nothing but its csv

# --- parity: the first signal of each day is exactly the trade the backtest (1 trade/day) takes, same entry bar, side and exit bar
ent = ext = n = 0; rows_by_day = {}
for d in days:
    rows = shadow.replay(bars, tp.STRAT, d, intraday, spread=(1.0, "test")); rows_by_day[d] = rows
    first = [r for r in rows if r["first_signal"]]; b = t1[t1.day == d]
    if first and len(b):
        n += 1; f, t = first[0], b.iloc[0]
        ent += pd.Timestamp(f["hs_entry_t"]) == pd.Timestamp(t.entry_t) and f["signal"] == t.side
        ext += pd.Timestamp(f["hs_exit_t"]) == pd.Timestamp(t.exit_t) and f["hs_reason"] == t.reason
check("parity: first signal per day == the backtest's 1-trade/day entry (bar, side) on every day", n == len(t1) and ent == n, f"{ent}/{n} of {len(t1)}")
check("parity: hindsight exit bar and reason (stop/time) == the backtest's on every day", ext == n, f"{ext}/{n}")
check("exactly one first_signal per day that has any signal", all(sum(r["first_signal"] for r in rs) == (1 if any(r["signal"] for r in rs) else 0) for rs in rows_by_day.values()))
allrows = [r for rs in rows_by_day.values() for r in rs]
def in_window(d, rows):
    _, re_, _, cut = intraday.windows("london", d)
    return all(re_ <= pd.Timestamp(r["bar_utc"]) < cut for r in rows) and len(rows) == int((cut - re_) / pd.Timedelta(minutes=5))
check("rows only inside the entry window [08:00 London, cutoff), every bar present (incl. BST days)", all(in_window(d, rs) for d, rs in rows_by_day.items()))
check("read-only: the bars frame is never modified", bars.equals(snapshot))
check("non-signal rows carry z and ER but no hindsight outcome", all(r.get("hs_reason", "") == "" and r["stop_pips"] == "" and r["z"] == r["z"] for r in allrows if not r["signal"]))

# --- hindsight conventions on a tiny hand-made bid series (pip 0.01, spread 1.0 pip = 0.01)
def frame(rows):
    idx = pd.date_range("2026-10-27 09:00", periods=len(rows), freq="5min")
    return pd.DataFrame(rows, index=idx, columns=["open", "high", "low", "close"]), idx
force = pd.Timestamp("2026-10-27 12:55")
b, idx = frame([(100.00, 100.02, 99.98, 100.00), (100.00, 100.05, 99.88, 99.90), (99.90, 99.95, 99.85, 99.92)])
h = shadow._hindsight(b, idx[0], 1, 0.10, force, 0.01, 1.0)       # long: fill 100.01 (ask), stop 99.91, bid low 99.88 hits it
check("long: fills at the ask (bid open + spread), stops on the bid, exits at the stop", h["hs_entry"] == 100.01 and h["hs_reason"] == "stop" and abs(h["hs_exit"] - 99.91) < 1e-9 and h["hs_pips"] == -10.0 and h["hs_R"] == -1.0, str(h))
b, idx = frame([(100.00, 100.02, 99.98, 100.00), (100.00, 100.095, 99.99, 100.0), (100.0, 100.01, 99.99, 100.0)])
h = shadow._hindsight(b, idx[0], -1, 0.10, force, 0.01, 1.0)      # short: fill 100.00 (bid), stop 100.10, ask high = 100.095+0.01 = 100.105 hits it
check("short: fills at the bid, stops on the ASK (bid high + spread)", h["hs_entry"] == 100.00 and h["hs_reason"] == "stop" and abs(h["hs_exit"] - 100.10) < 1e-9 and h["hs_R"] == -1.0, str(h))
b, idx = frame([(100.00, 100.02, 99.98, 100.00), (100.00, 100.02, 99.98, 100.00), (99.50, 99.60, 99.40, 99.55)])
h = shadow._hindsight(b, idx[0], 1, 0.10, force, 0.01, 1.0)       # entry bar quiet, then a gap down through the stop: exits at that bar's open, worse than 1R
check("a gap through the stop exits at the bar's open (worse than -1R)", h["hs_reason"] == "stop" and h["hs_exit"] == 99.50 and h["hs_R"] < -1.0, str(h))
b, idx = frame([(100.00, 100.02, 99.98, 100.00), (100.01, 100.03, 99.99, 100.02), (100.05, 100.06, 100.04, 100.05)])
h = shadow._hindsight(b, idx[0], 1, 0.10, idx[2], 0.01, 1.0)      # force bar = third bar: exit at its OPEN on the bid
check("time exit is at the force bar's open", h["hs_reason"] == "time" and h["hs_exit"] == 100.05 and h["hs_exit_t"] == idx[2], str(h))
b, idx = frame([(100.00, 100.02, 99.98, 100.00), (100.01, 100.03, 99.99, 100.02)])
h = shadow._hindsight(b, idx[0], 1, 0.10, force, 0.01, 1.0)
check("day in progress: marked to the last close and labelled open", h["hs_reason"] == "open" and h["hs_exit_t"] == idx[-1], str(h))
check("signal on the last bar: outcome pending", shadow._hindsight(b, idx[-1], 1, 0.10, force, 0.01, 1.0) == {"hs_reason": "pending"})

# --- which spread is charged: independent quote log > runner samples > model
import tempfile, pathlib
tmp = pathlib.Path(tempfile.mkdtemp())
qdir, ev = tmp / "q", tmp / "events.jsonl"; qdir.mkdir()
def qrows(n, spread, status="ok", hour=8):
    return "ts_utc,bid,ask,spread_pips,tick_age_s,status\n" + "".join(f"2026-10-27 {hour:02d}:{i % 60:02d}:02,1,1,{spread},1,{status}\n" for i in range(n))
ev.write_text("".join(json.dumps({"kind": "spread", "bar": "2026-10-27 08:%02d:00" % (5 * i), "pips": 1.4}) + "\n" for i in range(6)))
(qdir / "quotes-2026-10-27.csv").write_text(qrows(12, 1.6))
check("spread source 1: the independent quote log's median", shadow.spread_for("2026-10-27", intraday, "USDJPY", 8, qdir, ev) == (1.6, "quotes"))
(qdir / "quotes-2026-10-27.csv").write_text(qrows(9, 1.6))
check("fewer than 10 quote rows: falls back to the runner's own samples", shadow.spread_for("2026-10-27", intraday, "USDJPY", 8, qdir, ev) == (1.4, "runner_samples"))
(qdir / "quotes-2026-10-27.csv").write_text(qrows(12, 3.0, status="stale"))
check("stale quote rows are not evidence", shadow.spread_for("2026-10-27", intraday, "USDJPY", 8, qdir, ev)[1] == "runner_samples")
src = shadow.spread_for("2026-10-28", intraday, "USDJPY", 8, qdir, ev)
check("nothing measured for that day: the backtest model for that hour", src[1] == "model" and src[0] == float(intraday.spread_profile("USDJPY")[8]), str(src))

# --- what the runner did with a signal bar, from the events log (other days ignored, 'entered' beats later skips)
ev.write_text("\n".join(json.dumps(r) for r in [
    {"kind": "entered", "signal_bar": "2026-10-27 08:55:00"}, {"kind": "skipped_cap", "bar": "2026-10-27 08:55:00"},
    {"kind": "skipped_cap", "bar": "2026-10-27 11:15:00"}, {"kind": "missed_signal", "bar": "2026-10-27 09:05:00"},
    {"kind": "skip_spread", "bar": "2026-10-27 09:10:00"}, {"kind": "skip_stop_band", "bar": "2026-10-27 09:30:00"},
    {"kind": "skipped_cap", "bar": "2026-10-26 08:50:00"}, {"kind": "spread", "bar": "2026-10-27 09:40:00"}]) + "\n")
lab = shadow.runner_labels("2026-10-27", ev)
check("runner labels: entered / cap_blocked / missed_late / skipped_spread / skipped_stop_band", lab == {"2026-10-27 08:55:00": "entered", "2026-10-27 11:15:00": "cap_blocked",
      "2026-10-27 09:05:00": "missed_late", "2026-10-27 09:10:00": "skipped_spread", "2026-10-27 09:30:00": "skipped_stop_band"}, str(lab))

ev.write_text("\n".join(json.dumps(r) for r in [
    {"kind": "order_rejected", "bar": "2026-10-27 09:05:00"}, {"kind": "late_start_signal", "bar": "2026-10-27 08:00:00", "pre_start": True},
    {"kind": "late_start_signal", "bar": "2026-10-27 09:10:00"}]) + "\n")
lab2 = shadow.runner_labels("2026-10-27", ev)
check("runner labels: order_rejected and late_start (a signal seen only by a late-start runner, or before it existed)",
      lab2 == {"2026-10-27 09:05:00": "order_rejected", "2026-10-27 08:00:00": "late_start", "2026-10-27 09:10:00": "late_start"}, str(lab2))

# --- writing: own file, idempotent, no temp file left, header once; nothing else under TE_HOME is touched
sample = rows_by_day[days[0]]
p1 = shadow.write_day(sample, days[0]); a = p1.read_text(); p2 = shadow.write_day(sample, days[0])
check("write_day is idempotent (same bytes), atomic (no .tmp left) and per-day under TE_HOME", p1 == p2 and p2.read_text() == a and not list(config.TE_HOME.glob("*.tmp")) and a.count("day,bar_utc") == 1 and p1.parent == config.TE_HOME)
after = {f.name: (f.stat().st_size if f.is_file() else -1) for f in config.TE_HOME.iterdir()}
check("never touches events.jsonl, fills.csv or the ledger: the only new file is its own shadow csv", {k: v for k, v in after.items() if before.get(k) != v}.keys() == {p1.name}, str({k: v for k, v in after.items() if before.get(k) != v}))
tdays = shadow.days_to_process(bars, 3, pd.Timestamp("2026-04-08"))      # Wed -> Wed, Tue, Mon
check("days_to_process: last N weekdays that have bars", [str(d) for d in tdays] == ["2026-04-08", "2026-04-07", "2026-04-06"], str(tdays))
done()
