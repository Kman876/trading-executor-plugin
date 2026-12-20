#!/usr/bin/env python
"""Offline direction learner (BUY / SELL / WAIT) over cached Dukascopy USDJPY M5. DEMO/offline: no orders, no Opus, no network, no live files.

Usage: TE_HOME=<scratch dir> ~/trading-researcher/.venv/bin/python scripts/rl-direction.py [--train-years 3] [--test-months 12] [--out DIR]
Evaluation: walk-forward. Train on the previous --train-years, test on the next unseen --test-months, roll forward by the test length, repeat (last window may be short).
Learner: tabular Q-learning with ONE decision per London day (09:00 UTC, one hour into the entry window, the baseline's decision time), so every
episode is one step and Q(s,a) is the running mean realised R; WAIT is fixed at 0R. Chosen because 45 states x 3 actions is auditable by eye.
Training is full information: both BUY and SELL are simulated every day (counterfactual), which is legitimate offline.
State (discretised at the bars closed by 09:00): z of the last close vs 24 bars (same formula as signal_live.ZFadeLive.stats), drift since 00:00 UTC in M5 ATR,
position vs the 00:00-08:00 range, plus a setup code per side from the frozen prompt's setups (CRITERIA-OPUS.md v11, opus_trader.build_prompt STEP 3), checked on the last 12 closed bars:
  level = 00:00-08:00 range high (buy) / low (sell). (A) retest+rejection = a close beyond the level, later a bar within RETEST_ATR (0.25) M5 ATR of it that closes back beyond it with a bullish (bearish) body,
  and the last close still beyond the level. (B) displacement = last 3 bars all closing in the direction with body >= 0.5 ATR and the last close beyond the level. 0 none, 1 retest, 2 displacement (retest wins).
The Opus armed state still needs an Opus decision, so these are mechanical approximations of the prompt wording, not Opus's judgement.
Policy: act only if the state has >= MIN_N training days and best Q >= MARGIN R, else WAIT. Thresholds are fixed constants, never tuned on the test period.
Reward / fills (mirrors scripts/batch-replay-two-way.py + Engine._protect, Limits.for_opus): entry at the next bar open (long pays +0.9 pip spread,
short at bid); stop = 3 x M5 ATR14 clipped to 5..40 pips; TP 2.5R; stop first when both hit; gap through the stop fills at the open; breakeven at +1R;
3-ATR trail after +2R on closed bars; flat at the session end bar close. Slippage: SLIP_PIPS adverse on the entry and on every non-TP exit (TP is a limit). Reward = R.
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
SLIP = 0.2 * PIP                                                  # assumed 0.2 pip adverse per market fill (entry, stop, trail, session exit); TP fills clean
RETEST_ATR, SETUP_BARS, DISP_BARS, DISP_BODY = 0.25, 12, 3, 0.5   # RETEST_ATR as opus_trader.RETEST_ATR
LIM = Limits.for_opus()
STOP_ATR, TP_R, MIN_N, MARGIN = 3.0, 2.5, 20, 0.05
ACTIONS = ("BUY", "SELL", "WAIT")


def atr(h, l, c, n=14):
    tr = np.maximum(h - l, np.maximum(abs(h - np.r_[c[0], c[:-1]]), abs(l - np.r_[c[0], c[:-1]])))
    return float(tr[-n:].mean())


def simulate(side, o, h, l, c, stop_d, atr_m5):
    """Bars o,h,l,c start at the entry bar (fill at o[0]) and end at the session end. Returns R."""
    px = o[0] + SPREAD + SLIP if side > 0 else o[0] - SLIP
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
        if ex is not None:
            if ex != tp: ex -= side * SLIP                                  # market-type exit slips against us
            return side * (ex - px) / stop_d
        best = max(best, h[j]) if side > 0 else min(best, l[j])
        prog, want = side * (best - px) / stop_d, sl
        if prog >= LIM.be_at_R: want = px
        if prog >= LIM.trail_at_R: want = max(want, best - LIM.trail_atr * atr_m5) if side > 0 else min(want, best + LIM.trail_atr * atr_m5)
        sl = max(want, sl) if side > 0 else min(want, sl)


def setup_code(side, o, c, h, l, lvl, at, a):
    """0 none, 1 retest+rejection, 2 displacement, for one side over the SETUP_BARS closed bars before index a."""
    s = slice(a - SETUP_BARS, a)
    cs, os_, hs, ls = side * c[s], side * o[s], h[s], l[s]
    beyond = cs > side * lvl
    brk = np.flatnonzero(beyond)
    if len(brk) and beyond[-1]:
        tap = (ls if side > 0 else -hs) <= (lvl if side > 0 else -lvl) + RETEST_ATR * at
        if any(tap[i] and beyond[i] and cs[i] > os_[i] for i in range(brk[0] + 1, SETUP_BARS)): return 1
    d = slice(-DISP_BARS, None)
    if beyond[-1] and ((cs[d] - os_[d]) >= DISP_BODY * at).all(): return 2
    return 0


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
        st = (int(np.digitize(z, [-1.5, -0.5, 0.5, 1.5])), int(np.digitize(drift, [-0.5, 0.5])), pos,
              setup_code(1, o, c, h, l, rh, at, a), setup_code(-1, o, c, h, l, rl, at, a))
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


def windows(days, train_years, test_months):
    """Rolling (train_lo, test_lo, test_hi) dates from the first day; the last test window may be short."""
    out, t0 = [], pd.Timestamp(days[0]) + pd.DateOffset(years=train_years)
    while t0.date() <= days[-1]:
        t1 = t0 + pd.DateOffset(months=test_months)
        out.append((t0 - pd.DateOffset(years=train_years), t0, t1)); t0 = t1
    return [tuple(x.date() for x in w) for w in out]


def evaluate(rows, tr, te):
    Q, N = train(tr)
    picks = [(d, act(Q, N, st), rb, rs_) for d, st, rb, rs_ in te]
    buy, sell = [(d, rb) for d, a_, rb, _ in picks if a_ == "BUY"], [(d, rs_) for d, a_, _, rs_ in picks if a_ == "SELL"]
    return dict(days=len(te), trades=len(buy) + len(sell), wins=sum(r > 0 for _, r in buy + sell), R=sum(r for _, r in buy + sell),
                buys=len(buy), sells=len(sell), bench_R=sum(r[2] for r in te), bench_wins=sum(r[2] > 0 for r in te),
                bench_same_days_R=sum(rb for d, a_, rb, _ in picks if a_ != "WAIT")), picks


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pair", default="USDJPY"); ap.add_argument("--train-years", type=int, default=3)
    ap.add_argument("--test-months", type=int, default=12); ap.add_argument("--out", default=str(HOME / "rl-out"))
    a = ap.parse_args(argv)
    bars, src = intraday.load_5m(a.pair)
    strat = {"session": "london"}                                  # the frozen strategy session; no strategy.json read
    days = [d.date() for d in pd.bdate_range(bars.index[0].normalize() + pd.Timedelta(days=2), bars.index[-1].normalize())]
    rows = build(bars, strat, days)
    print(f"data {src} {a.pair} M5 {bars.index[0]:%F}..{bars.index[-1]:%F}; {len(rows)} usable days of {len(days)}; slippage {SLIP / PIP} pip per market fill")
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    hdr = f"{'test window':23}{'days':>5}{'trades':>7}{'win%':>6}{'R':>8}{'buys':>6}{'sells':>6}{'buy-every-day R':>17}{'buy-every-day win%':>20}{'buy on same days R':>20}"
    print(hdr); allp, tot = [], dict(days=0, trades=0, wins=0, R=0.0, buys=0, sells=0, bench_R=0.0, bench_wins=0, bench_same_days_R=0.0)
    for lo, t0, t1 in windows([r[0] for r in rows], a.train_years, a.test_months):
        tr, te = [r for r in rows if lo <= r[0] < t0], [r for r in rows if t0 <= r[0] < t1]
        if not te: continue
        m, picks = evaluate(rows, tr, te)
        allp += [(d, act_, rb, rs_) for d, act_, rb, rs_ in picks]
        for k in tot: tot[k] += m[k]
        print(row_fmt(f"{t0}..{te[-1][0]}", m))
    print(row_fmt("TOTAL", tot))
    with open(out / "picks.csv", "w") as f:
        f.write("day,action,R_buy,R_sell\n"); f.writelines(f"{d},{a_},{rb:.4f},{rs_:.4f}\n" for d, a_, rb, rs_ in allp)
    return 0


def row_fmt(name, m):
    wr = m["wins"] / m["trades"] if m["trades"] else 0
    return f"{name:23}{m['days']:>5}{m['trades']:>7}{wr:>6.0%}{m['R']:>+8.2f}{m['buys']:>6}{m['sells']:>6}{m['bench_R']:>+17.2f}{m['bench_wins'] / m['days']:>20.0%}{m['bench_same_days_R']:>+20.2f}"


if __name__ == "__main__":
    sys.exit(main())
