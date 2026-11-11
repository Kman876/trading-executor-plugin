"""G6: report shows execution quality; P&L only with show_pnl."""
import tempfile, pathlib
import _util
from _util import check, done
from executor import journal
p = pathlib.Path(tempfile.mkdtemp()) / "fills.csv"
check("report on empty journal", journal.report(p).startswith("no fills yet") and "REVIEW CRITERIA" in journal.report(p))
for i in range(3):
    journal.append_fill(dict(day="2026-10-26", side=1, signal_bar="x", entry_t="x", exit_t="y", entry=150.0, exit=150.1, reason="time" if i else "stop",
                             stop_dist=0.2, volume=0.01, bid_at_entry=149.99, ask_at_entry=150.0, ref_open_bid=149.99, spread_pips_live=1.2,
                             spread_pips_model=1.0, slip_pips=0.3 + i * 0.1, latency_s=1.5, pips=10.0 - 15 * (i == 0), dry_run=False, risk_pips=20.0, risk_usd=1.3, planned_rr="n/a (no target)", R=(10.0 - 15 * (i == 0)) / 20, mfe_R=0.8, mae_R=0.3), p)
r = journal.report(p)
check("report has spread live vs model", "live mean 1.20" in r and "model mean 1.00" in r, r.splitlines()[1])
check("report has slippage line", "slippage" in r and "+0.40" in r.split("max")[1][:8] or "max +0.50" in r)
check("report hides P&L by default", "P&L hidden" in r and "total" not in r and "realised R" not in r)
rp = journal.report(p, show_pnl=True)
check("report shows P&L and R only with show_pnl", "P&L (pips" in rp and "realised R" in rp and "payoff" in rp)
check("report shows 1R in pips/USD and planned R:R", "1R (3 ATR stop) in pips: median 20.0" in r and "n/a (no target)" in r)

# pre-registered review criteria
from executor import config
import json
def spreads(v, n=30):
    config.EVENTS.write_text("".join(json.dumps(dict(kind="spread", hour=8, pips=v, model=0.5, bar="x")) + "\n" for _ in range(n)))
def fills(slips):
    q = pathlib.Path(tempfile.mkdtemp()) / "f.csv"
    for sl in slips:
        journal.append_fill(dict(day="d", side=1, entry=150.0, exit=150.1, reason="time", volume=0.01, spread_pips_live=1.0, spread_pips_model=0.5, slip_pips=sl,
                                 latency_s=1, pips=1.0, dry_run=False, risk_pips=20.0, risk_usd=1.3, planned_rr="n/a (no target)", R=0.05, mfe_R=1, mae_R=0.2), q)
    return q
spreads(1.0); r1 = journal.report(fills([0.1] * 6))
check("review: 1.0 pip spread and tiny slippage = PASS, keep collecting", "PASS  all-in cost" in r1 and "plumbing OK" in r1, r1.splitlines()[-1])
spreads(1.7); r2 = journal.report(fills([0.1] * 6))
check("review: 1.7 pip spread (the Friday-close reading) = FAIL and STOP", "FAIL  all-in cost" in r2 and "DECISION: STOP" in r2, r2.splitlines()[-1])
spreads(1.4); r3 = journal.report(fills([0.1] * 6))
check("review: 1.4 pip = MARGINAL, pause and re-run the backtest with measured cost", "MARGINAL" in r3 and "DECISION: PAUSE" in r3, r3.splitlines()[-1])
spreads(1.0); r4 = journal.report(fills([0.5] * 6))
check("review: slippage over the limit fails fills", "FAIL  slippage" in r4 and "DECISION: STOP" in r4)
config.EVENTS.write_text(""); r5 = journal.report(fills([0.1] * 2))
check("review: no spread samples or too few fills = WAIT, no verdict", "WAIT  no London spread samples" in r5 and "not enough data" in r5)
config.EVENTS.write_text(json.dumps(dict(kind="spread", hour=8, pips=1.0, model=0.5, bar="x")) + "\n" + "".join(json.dumps(dict(kind="missed_signal")) + "\n" for _ in range(3)))
check("review: more than 1 missed signal fails", "FAIL  missed signals 3" in journal.report(fills([0.1] * 6)))
config.EVENTS.write_text(json.dumps(dict(kind="spread", hour=8, pips=0.9, model=0.5)) + "\n" + json.dumps(dict(kind="skip_spread")) + "\n")
check("report counts guardrail skips and spreads by hour", "skip_spread=1" in journal.report(fills([0.1] * 6)) and "8h med 0.90" in journal.report(fills([0.1] * 6)))

# ---- errata E1: availability misses and excluded fills are scored by rule, not by hand ----
def errata(**kw):
    config.ERRATA.write_text(json.dumps(kw))
def fills_days(rows):
    q = pathlib.Path(tempfile.mkdtemp()) / "f.csv"
    for day, sl in rows:
        journal.append_fill(dict(day=day, side=1, entry=150.0, exit=150.1, reason="time", volume=0.01, spread_pips_live=1.0, spread_pips_model=0.5, slip_pips=sl,
                                 latency_s=1, pips=1.0, dry_run=False, risk_pips=20.0, risk_usd=1.3, planned_rr="n/a (no target)", R=0.05, mfe_R=1, mae_R=0.2), q)
    return q
def ev(*recs):
    config.EVENTS.write_text("".join(json.dumps(r) + "\n" for r in recs))
SP = lambda v, n=30: [dict(kind="spread", hour=8, pips=v, model=0.5, bar="x")] * n
config.ERRATA.unlink(missing_ok=True)
ev(*SP(1.0)); r0 = journal.report(fills_days([("2026-10-27", 0.7)] + [("2026-10-28", 0.1)] * 6))
check("E1: no errata file = old behaviour (the 0.7 fill still counts)", "all-in cost" in r0 and "excluded" not in r0)
errata(excluded_fill_days={"2026-10-27": "E1 late start"}, availability_miss_days={"2026-10-27": "E1 late start, 08:00 short never seen"})
q1 = fills_days([("2026-10-27", 0.7)])
ev(*SP(1.4)); r1 = journal.report(q1)
check("E1: cost shown WITH and WITHOUT the excluded fill", "with excluded fills" in r1 and "2.10" in r1 and "scored" in r1 and "1.40" in r1, [l for l in r1.splitlines() if "all-in" in l])
check("E1: verdict uses the scored number (1.40 = MARGINAL, not the 2.10 FAIL)", "MARGINAL  all-in cost estimate 1.40" in r1 and "DECISION: PAUSE" in r1 and "DECISION: STOP" not in r1, r1.splitlines()[-1])
check("E1: availability miss counts as the 1 allowed missed signal", "PASS  missed signals 1 (limit 1)" in r1 and "2026-10-27" in r1)
check("E1: excluded fill is not counted toward the 5 fills needed to judge slippage", "WAIT  0 fills with slippage so far" in r1)
ev(*SP(1.0), dict(kind="late_start_signal", ts="2026-11-02T08:50:00Z", bar="2026-11-02 08:50:00", side=1, z=-1.7)); r2 = journal.report(q1)
check("E1: a second availability miss (G13 late_start_signal) fails the missed-signal criterion", "FAIL  missed signals 2 (limit 1)" in r2 and "DECISION: STOP" in r2, r2.splitlines()[-1])
ev(*SP(1.0), dict(kind="late_start_signal", ts="2026-11-02T08:50:00Z", bar="b1"), dict(kind="late_start_signal", ts="2026-11-02T09:00:00Z", bar="b2"),
   dict(kind="late_start", ts="2026-11-02T08:46:00Z"))
r3 = journal.report(q1)
check("E1: several late-start signals on ONE day are one availability miss", "missed signals 2 (limit 1)" in r3 and "missed signals 3" not in r3)
ev(*SP(1.0), dict(kind="late_start", ts="2026-11-03T08:46:00Z")); r4 = journal.report(q1)
check("E1: late_start with no signal is not a missed signal", "PASS  missed signals 1 (limit 1)" in r4)
ev(*SP(1.0), dict(kind="missed_signal", ts="2026-10-27T08:50:00Z", bar="x")); r5 = journal.report(q1)
check("E1: a runner-logged missed_signal on the same day as the errata miss is not counted twice", "missed signals 1 (limit 1)" in r5, [l for l in r5.splitlines() if "missed" in l])
q6 = fills_days([("2026-10-27", 0.7)] + [("2026-10-28", 0.1)] * 6); ev(*SP(1.0)); r6 = journal.report(q6)
check("E1: six other fills are judged on their own slippage, the excluded one is shown but not scored", "PASS  slippage median 0.10" in r6 and "with excluded" in r6, [l for l in r6.splitlines() if "slippage" in l])
errata(excluded_fill_days={"2026-10-27": "x"}, availability_miss_days={}); ev(*SP(1.0))
check("E1: errata with no miss days adds none", "PASS  missed signals 0 (limit 1)" in journal.report(q1))
config.ERRATA.write_text("{not json"); ev(*SP(1.0))
check("E1: a corrupt errata file is surfaced and fails safe (no exclusions), not silently ignored", "errata file unreadable" in journal.report(q1) and "all-in cost" in journal.report(q1))
config.ERRATA.unlink(missing_ok=True)
# ---- code-review fixes (2026-10-27): dry-run rows/events are not evidence; day keys come from the signal bar; odd lines cannot crash the review
def dryfills(rows):
    q = pathlib.Path(tempfile.mkdtemp()) / "f.csv"
    for day, sl, dry in rows:
        journal.append_fill(dict(day=day, side=1, entry=150.0, exit=150.1, reason="time", volume=0.01, spread_pips_live=1.0, spread_pips_model=0.5, slip_pips=sl,
                                 latency_s=1, pips=1.0, dry_run=dry, risk_pips=20.0, risk_usd=1.3, planned_rr="n/a (no target)", R=0.05, mfe_R=1, mae_R=0.2), q)
    return q
ev(*SP(1.0)); rd = journal.report(dryfills([("2026-10-28", 0.9, True)] * 6))
check("dry-run fills are not scored: six virtual fills with 0.9 pip slippage do NOT produce a slippage FAIL or a STOP",
      "FAIL  slippage" not in rd and "DECISION: STOP" not in rd and "6 dry-run fill(s) not scored" in rd, [l for l in rd.splitlines() if "slippage" in l or "dry-run" in l])
rm = journal.report(dryfills([("2026-10-28", 0.9, True)] * 5 + [("2026-10-29", 0.1, False)] * 5))
check("a mix: only the real fills are judged (5 real fills at 0.10 = PASS)", "PASS  slippage median 0.10" in rm, [l for l in rm.splitlines() if "slippage median" in l])
ev(*SP(1.0), dict(kind="late_start_signal", ts="2026-11-02T08:46:00Z", bar="2026-11-02 08:50:00", mode="dry"), dict(kind="missed_signal", ts="2026-11-02T08:46:00Z", mode="dry"))
check("a dry-run runner's late_start_signal and missed_signal are not availability misses", "missed signals 0 (limit 1)" in journal.report(dryfills([])), [l for l in journal.report(dryfills([])).splitlines() if "missed" in l])
ev(*SP(1.0), dict(kind="late_start_signal", ts="2026-11-02T08:46:00Z", bar="2026-11-02 08:00:00", pre_start=True, mode="orders"),
   dict(kind="late_start_signal", ts="2026-11-03T08:46:00Z", bar="2026-11-03 08:00:00", pre_start=True, mode="orders"))
check("two late days in the SAME month are two misses (the day key is the day, not the month) and fail the criterion",
      "FAIL  missed signals 2 (limit 1)" in journal.report(dryfills([])), [l for l in journal.report(dryfills([])).splitlines() if "missed" in l])
ev(*SP(1.0), dict(kind="late_start_signal", ts=None, bar=None), dict(kind="late_start_signal", ts="2026-11-02T08:46:00Z"))
rn = journal.report(dryfills([]))
check("an event with no timestamp or bar cannot invent a miss day called None; the dated one counts once", "None" not in rn.split("missed signals")[1].split("\n")[0] and "missed signals 1 (limit 1)" in rn, [l for l in rn.splitlines() if "missed" in l])
config.EVENTS.write_text(json.dumps(SP(1.0)[0]) + "\n" + "[1, 2]\n" + "\"just a string\"\n" + "7\n" + "".join(json.dumps(x) + "\n" for x in SP(1.0, 5)))
check("non-object lines in events.jsonl are skipped, not a crash", "all-in cost" in journal.report(dryfills([])))
errata(excluded_fill_days={"2026-10-27": "x"}, availability_miss_days={"2026-10-27": "y"}); ev(*SP(1.0)); ra = journal.report(q1)
check("the report names the excluded days and a short hash of errata.json", "errata " in ra and "fills excluded on 2026-10-27" in ra and "availability-miss days 2026-10-27" in ra, [l for l in ra.splitlines() if "errata" in l])
config.ERRATA.unlink(missing_ok=True)
done()
