#!/usr/bin/env python
"""Batch two-way Opus replay, 2026-10-29..2026-12-18 weekdays. DEMO/offline: one Opus call per day, no orders, nothing live touched.

Usage: TE_HOME=<scratch dir> python scripts/batch-replay-two-way.py [START END]
TE_HOME must be a scratch dir (refuses ~/.trading-executor). It needs strategy.json and an empty no_direction_lock file (two-way, no z-fade lock).
Per day: Opus sees the Dukascopy M5 bars closed by 09:00 UTC (one hour into the 08:00 entry window), prompt sha must be 0406b60fd585.
A BREAKOUT enters at the next bar open; an armed retest setup is walked bar by bar with the executor's own retest_state() and the same
chase / RR / stop-band / spread checks as OpusDecider.entry + Engine._enter. Fill: long at bar-open bid + spread, short at bar-open bid.
Exit: stop / tp inside bars (stop first when both), breakeven at +1R, 3-ATR trail after +2R (Limits.for_opus), else end of day close.
Output: $TE_HOME/opus_decisions.jsonl (decisions), $TE_HOME/batch-two-way-trades.csv, $TE_HOME/batch-two-way-failed.txt
"""
from __future__ import annotations
import csv, json, os, sys
from pathlib import Path

HOME = Path(os.environ.get("TE_HOME", ""))
if not HOME.name or HOME.resolve() == (Path.home() / ".trading-executor").resolve():
    sys.exit("set TE_HOME to a scratch dir, never the live ~/.trading-executor")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from executor import config
sys.path.insert(0, str(config.RESEARCH))
import pandas as pd
import intraday
from executor import opus_trader as ot
from executor.engine import Engine
from executor.risk import Limits

assert config.TE_HOME.resolve() == HOME.resolve()
EXPECT_SHA = "0406b60fd585"
if ot.prompt_sha() != EXPECT_SHA:
    sys.exit(f"prompt sha {ot.prompt_sha()} != {EXPECT_SHA}: stop")

PIP, SPREAD = 0.01, 0.9 * 0.01
LIM = Limits.for_opus()
STRAT = config.load_strategy()
bars_all, _ = intraday.load_5m("USDJPY")
BAR = pd.Timedelta(minutes=5)


def simulate(side, entry_i, bars, stop, tp):
    """Fill at bars.iloc[entry_i] open (long pays the spread), walk exits. Returns trade dict or None if rails refuse."""
    o = float(bars.open.iloc[entry_i]); px = o + SPREAD if side > 0 else o        # long ask = bid+spread, short at bid
    stop_d, tp_d = (px - stop) * side, (tp - px) * side
    if stop_d <= 0 or tp_d <= 0:
        return dict(skip="levels")
    if tp_d < LIM.min_rr * stop_d:
        return dict(skip="rr")
    if not (LIM.stop_min_pips <= stop_d / PIP <= LIM.stop_max_pips):
        return dict(skip="stop_band")
    risk, sl, best, atr = stop_d, stop, px, ot.atr(bars.iloc[:entry_i])
    for j in range(entry_i, len(bars)):
        r, t = bars.iloc[j], bars.index[j]
        if side > 0:
            if r.open <= sl: ex, why = r.open, "stop_gap"
            elif r.low <= sl: ex, why = sl, "stop"
            elif r.high >= tp: ex, why = tp, "tp"
            else: ex = None
        else:
            if r.open + SPREAD >= sl: ex, why = r.open + SPREAD, "stop_gap"
            elif r.high + SPREAD >= sl: ex, why = sl, "stop"
            elif r.low + SPREAD <= tp: ex, why = tp, "tp"
            else: ex = None
        if ex is None and j == len(bars) - 1:
            ex, why = float(r.close) + (SPREAD if side < 0 else 0.0), "eod"
        if ex is not None:
            pips = side * (ex - px) / PIP
            return dict(side=side, entry_t=bars.index[entry_i], entry=px, stop=stop, tp=tp, exit_t=t, exit=ex, reason=why, risk_pips=risk / PIP, pips=pips, R=pips / risk * PIP)
        best = max(best, float(r.high)) if side > 0 else min(best, float(r.low))      # manage on the closed bar, like Engine._protect
        prog = side * (best - px) / risk
        want = sl
        if prog >= LIM.be_at_R: want = px
        if prog >= LIM.trail_at_R and atr == atr:
            want = max(want, best - LIM.trail_atr * atr) if side > 0 else min(want, best + LIM.trail_atr * atr)
        sl = max(want, sl) if side > 0 else min(want, sl)


def enter_after_retest(armed, day_bars, asof):
    """Mirror OpusDecider.entry's armed branch, one closed bar at a time until the cutoff."""
    side = armed["side"]
    for k in range(len(day_bars)):
        ts = day_bars.index[k]
        if ts + BAR <= asof or k + 1 >= len(day_bars): continue
        view = bars_all[bars_all.index <= ts].tail(700)
        if ts + BAR > CUTOFF[0]: return dict(skip="cutoff")
        state, why, rl = ot.retest_state(armed, view)
        if state == "wait": continue
        if state == "cancel": return dict(skip="retest_cancel: " + why)
        nxt = day_bars.iloc[k + 1]
        ref = float(nxt.open) + (SPREAD if side > 0 else 0.0)
        stop = min(armed["stop"], rl - PIP) if side > 0 else max(armed["stop"], rl + PIP)
        risk = abs(ref - stop)
        if risk <= 0 or (side > 0) != (ref > stop): return dict(skip="through_stop")
        if (ref - armed["level"]) * side > ot.CHASE_ATR * armed["tol"] / ot.RETEST_ATR: return dict(skip="chase")
        tp = max(armed["tp"], ref + ot.CONFIRM_RR * risk) if side > 0 else min(armed["tp"], ref - ot.CONFIRM_RR * risk)
        return dict(enter_i=k + 1, stop=stop, tp=tp, why=why)
    return dict(skip="no_confirm")


def run_day(day):
    rs, re_, te, cutoff = intraday.windows(STRAT["session"], day)
    CUTOFF[0] = cutoff
    asof = re_ + pd.Timedelta(hours=1)
    cut = bars_all[bars_all.index + BAR <= asof].tail(700)
    if cut.empty or cut.index[-1].date() != day:
        raise RuntimeError(f"no Dukascopy bars for {day} (cache ends {bars_all.index[-1]})")
    px = float(cut.close.iloc[-1]); q = dict(bid=px, ask=round(px + SPREAD, 5), time=asof)
    info = Engine._info(re_, cutoff, te, LIM)
    for attempt in (1, 2):
        config.ARMED.unlink(missing_ok=True)
        n0 = len(config.DECISIONS.read_text().splitlines()) if config.DECISIONS.exists() else 0
        sig = ot.OpusDecider(params=None).entry(cut, q, asof, info)
        rec = json.loads(config.DECISIONS.read_text().splitlines()[n0])
        if not rec.get("error"): break
    if rec.get("error"):
        raise RuntimeError("opus error: " + rec["error"])
    armed = json.loads(config.ARMED.read_text()) if config.ARMED.exists() else None
    config.ARMED.unlink(missing_ok=True)
    day_bars = bars_all[(bars_all.index.date == day)]
    if sig is not None:                                   # breakout: enter at the next bar open
        i = day_bars.index.searchsorted(asof)
        plan = dict(enter_i=i, side=sig.side, stop=sig.stop_price, tp=sig.tp_price, why="breakout")
        side = sig.side
    elif armed:
        plan = enter_after_retest(armed, day_bars, asof); side = armed["side"]
    else:
        return rec["action"], None, "wait"
    if "skip" in plan: return rec["action"], None, plan["skip"]
    tr = simulate(side, plan["enter_i"], day_bars, plan["stop"], plan["tp"])
    if "skip" in tr: return rec["action"], None, "rails_" + tr["skip"]
    tr.update(day=str(day), note=plan["why"])
    return rec["action"], tr, "filled"


CUTOFF = [None]
start, end = (sys.argv[1], sys.argv[2]) if len(sys.argv) > 2 else ("2026-10-29", "2026-12-18")
rows, failed, summary = [], [], []
for d in pd.bdate_range(start, end):
    day = d.date()
    try:
        action, tr, outcome = run_day(day)
    except Exception as e:
        failed.append(f"{day}: {e!r}"[:300]); print("FAILED", failed[-1], flush=True); continue
    summary.append((str(day), action, outcome))
    if tr: rows.append(tr)
    print(day, action, outcome, f"R={tr['R']:.2f}" if tr else "", flush=True)

if rows:
    with open(HOME / "batch-two-way-trades.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
(HOME / "batch-two-way-failed.txt").write_text("\n".join(failed) + ("\n" if failed else ""))
(HOME / "batch-two-way-summary.json").write_text(json.dumps(summary))
print("days", len(summary), "failed", len(failed), "trades", len(rows))
for name, s in (("long", 1), ("short", -1)):
    t = [r for r in rows if r["side"] == s]
    print(f"{name}: n={len(t)} wins={sum(r['R'] > 0 for r in t)} totalR={sum(r['R'] for r in t):.2f}")
print("WAIT days:", sum(a == "WAIT" for _, a, _ in summary))
