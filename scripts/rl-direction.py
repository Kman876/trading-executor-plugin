#!/usr/bin/env python
"""Offline direction learner (BUY / SELL / WAIT) over cached Dukascopy USDJPY M5. DEMO/offline: no orders, no Opus, no network, no live files.

Usage: TE_HOME=<scratch dir> ~/trading-researcher/.venv/bin/python scripts/rl-direction.py [--test-from 2026-10-29]
Learner: tabular Q-learning with ONE decision per London day (09:00 UTC, one hour into the entry window, the baseline's decision time), so every
episode is one step and Q(s,a) is the running mean realised R; WAIT is fixed at 0R. Chosen because 45 states x 3 actions is auditable by eye.
Training is full information: both BUY and SELL are simulated every day (counterfactual), which is legitimate offline.
State (discretised at the bars closed by 09:00): z of the last close vs 24 bars (same formula as signal_live.ZFadeLive.stats), drift since 00:00 UTC in M5 ATR,
position vs the 00:00-08:00 range. The Opus retest/armed state needs an Opus decision, so it is NOT a feature.
Policy: act only if the state has >= MIN_N training days and best Q >= MARGIN R, else WAIT. Thresholds are fixed constants, never tuned on the test period.
Reward / fills (mirrors scripts/batch-replay-two-way.py + Engine._protect, Limits.for_opus): entry at the next bar open (long pays +0.9 pip spread,
short at bid); stop = 3 x M5 ATR14 clipped to 5..40 pips; TP 2.5R; stop first when both hit; gap through the stop fills at the open; breakeven at +1R;
3-ATR trail after +2R on closed bars; flat at the session end bar close. Slippage not modelled. Reward = R.
"""
from __future__ import annotations
import argparse, os, sys
from pathlib import Path

HOME = Path(os.environ.get("TE_HOME", ""))
if not HOME.name or HOME.resolve() == (Path.home() / ".trading-executor").resolve():
    sys.exit("set TE_HOME to a scratch dir, never the live ~/.trading-executor")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from executor import config
sys.path.insert(0, str(config.RESEARCH))
import numpy as np, pandas as pd
import intraday
from executor.risk import Limits

PIP, SPREAD, BAR = 0.01, 0.009, pd.Timedelta(minutes=5)
LIM = Limits.for_opus()
STOP_ATR, TP_R, MIN_N, MARGIN = 3.0, 2.5, 20, 0.05
ACTIONS = ("BUY", "SELL", "WAIT")


def atr(h, l, c, n=14):
    tr = np.maximum(h - l, np.maximum(abs(h - np.r_[c[0], c[:-1]]), abs(l - np.r_[c[0], c[:-1]])))
    return float(tr[-n:].mean())


def simulate(side, o, h, l, c, stop_d, atr_m5):
    """Bars o,h,l,c start at the entry bar (fill at o[0]) and end at the session end. Returns R."""
    px = o[0] + SPREAD if side > 0 else o[0]
    sl, tp, best = px - side * stop_d, px + side * TP_R * stop_d, px
    for j in range(len(o)):
        if side > 0:
            if j and o[j] <= sl: ex = o[j]
            elif l[j] <= sl: ex = sl
            elif h[j] >= tp: ex = tp
            else: ex = None
        else:
            if j and o[j] + SPREAD >= sl: ex = o[j] + SPREAD
            elif h[j] + SPREAD >= sl: ex = sl
            elif l[j] + SPREAD <= tp: ex = tp
            else: ex = None
        if ex is None and j == len(o) - 1: ex = c[j] + (SPREAD if side < 0 else 0.0)
        if ex is not None: return side * (ex - px) / stop_d
        best = max(best, h[j]) if side > 0 else min(best, l[j])
        prog, want = side * (best - px) / stop_d, sl
        if prog >= LIM.be_at_R: want = px
        if prog >= LIM.trail_at_R: want = max(want, best - LIM.trail_atr * atr_m5) if side > 0 else min(want, best + LIM.trail_atr * atr_m5)
        sl = max(want, sl) if side > 0 else min(want, sl)


def build(bars, strat, days):
    """One row per day: state tuple, R_buy, R_sell. Skips days without data."""
    rows = []
    for day in days:
        rs, re_, te, _ = intraday.windows(strat["session"], day)
        asof = re_ + pd.Timedelta(hours=1)
        lo, a, hi = bars.index.searchsorted(rs), bars.index.searchsorted(asof), bars.index.searchsorted(te)
        if a - lo < 60 or hi - a < 20 or bars.index[a] != asof: continue
        pre = bars.iloc[max(0, a - 700):a]
        o, h, l, c = (bars[k].values for k in ("open", "high", "low", "close"))
        win = c[a - 24:a]; sd = win.std()
        z = (c[a - 1] - win.mean()) / sd if sd else 0.0
        at = atr(h[a - 14:a], l[a - 14:a], c[a - 14:a]); at = max(at, 1e-6)
        drift = (c[a - 1] - o[lo]) / (at * 5)                      # in ~25-bar-ATR units: coarse on purpose
        rl, rh = l[lo:a - 12].min(), h[lo:a - 12].max()            # 00:00 UTC up to one hour ago
        pos = 0 if c[a - 1] < rl else 2 if c[a - 1] > rh else 1
        st = (int(np.digitize(z, [-1.5, -0.5, 0.5, 1.5])), int(np.digitize(drift, [-0.5, 0.5])), pos)
        stop_d = min(max(STOP_ATR * at, LIM.stop_min_pips * PIP), LIM.stop_max_pips * PIP)
        s = slice(a, hi)
        rows.append((day, st, simulate(1, o[s], h[s], l[s], c[s], stop_d, at), simulate(-1, o[s], h[s], l[s], c[s], stop_d, at)))
    return rows


def train(rows):
    """Q-learning, alpha = 1/n (running mean): Q[s,a] += (R - Q[s,a]) / n[s,a]. Order of rows does not matter."""
    Q, N = {}, {}
    for _, st, rb, rsell in rows:
        for a, r in (("BUY", rb), ("SELL", rsell)):
            n = N[st, a] = N.get((st, a), 0) + 1
            Q[st, a] = Q.get((st, a), 0.0) + (r - Q.get((st, a), 0.0)) / n
    return Q, N


def act(Q, N, st):
    best = max(("BUY", "SELL"), key=lambda a: Q.get((st, a), -9))
    return best if N.get((st, best), 0) >= MIN_N and Q[st, best] >= MARGIN else "WAIT"


def side_stats(name, rs):
    n, w = len(rs), sum(r > 0 for r in rs)
    return f"{name}: fills={n} wins={w} winrate={(w / n if n else 0):.0%} totalR={sum(rs):+.2f}"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--test-from", default="2026-10-29"); ap.add_argument("--pair", default="USDJPY")
    a = ap.parse_args(argv)
    bars, src = intraday.load_5m(a.pair)
    strat = {"session": "london"}                                  # the frozen strategy session; no strategy.json read
    days = [d.date() for d in pd.bdate_range(bars.index[0].normalize() + pd.Timedelta(days=2), bars.index[-1].normalize())]
    rows = build(bars, strat, days)
    cut = pd.Timestamp(a.test_from).date()
    tr, te = [r for r in rows if r[0] < cut], [r for r in rows if r[0] >= cut]
    Q, N = train(tr)
    print(f"data {src} {a.pair} M5 {bars.index[0]:%F}..{bars.index[-1]:%F}; train {tr[0][0]}..{tr[-1][0]} ({len(tr)} days), held-out {te[0][0]}..{te[-1][0]} ({len(te)} days, never used to fit)")
    print("learned states acting in training:", sum(act(Q, N, s) != "WAIT" for s in {r[1] for r in tr}), "of", len({r[1] for r in tr}))
    for nm, rr in (("TRAIN (in-sample)", tr), ("HELD-OUT", te)):
        picks = [(act(Q, N, st), rb, rs_) for _, st, rb, rs_ in rr]
        buy, sell = [rb for a_, rb, _ in picks if a_ == "BUY"], [rs_ for a_, _, rs_ in picks if a_ == "SELL"]
        print(f"{nm}: days={len(rr)} WAIT={sum(p[0] == 'WAIT' for p in picks)}")
        print("  " + side_stats("BUY", buy)); print("  " + side_stats("SELL", sell)); print("  " + side_stats("ALL", buy + sell))
        print(f"  always-BUY every day {sum(r[2] for r in rr):+.2f}R, always-SELL every day {sum(r[3] for r in rr):+.2f}R (mechanical reference, same fills)")
    print("BASELINE two-way Opus (last replay, tiny sample): fills=3 total=-2.00R; BUY fills=2 -1R; SELL fills=1 -1R")
    return 0


if __name__ == "__main__":
    sys.exit(main())
