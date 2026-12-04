#!/usr/bin/env python
"""Mechanical outcome labeller over the cached Dukascopy USDJPY M5 history (F13). No network, no LLM, read-only on every live file.

Reuses the deterministic path the live executor is proven against (executor.shadow.replay -> signal_live.ZFadeLive + shadow._hindsight):
the SAME signal (z-fade, frozen params), the SAME entry (next bar open, long pays the ask, short fills the bid), the SAME stop (stop x ATR of the
signal bar, a gap through it exits at the open) and the SAME exit (flat at the session-end bar). The live rule has NO target (tgt=false), so
`target` is null and a trade ends at the stop or the session end. One row per candidate signal bar (each treated independently, like the
shadow log; `first_signal` marks the one a 1/day runner would have taken), plus one `no_setup` row per session that had none.
Written as JSON Lines. 1R = the stop distance. Spread is the model spread by UTC hour (intraday.spread_profile); slippage is not modelled.

decision_quality (the reward.DECISION vocabulary) is derived from PRICE ONLY, from the trade's own completed life (entry to exit), thresholds below:
  correct    result >= +0.25R and MAE < 0.5R   the fade worked and never came close to hurting
  early      result >= +0.25R and MAE >= 0.5R  right idea, but price went hard against it first (entered before the turn)
  late       result <  +0.25R and MFE >= 0.5R  it paid at least half an R and the profit was gone (the move was already spent)
  wrong_side result <  +0.25R, MFE < 0.5R and result <= -0.5R   price went the other way and stayed (includes every stop that never worked)
  scratch    a traded day that did no work either way (|result| < 0.5R, result < +0.25R, MFE < 0.5R)
  no_setup   a flat session with no signal
Defence: each label is a function of three numbers measured on prices that exist at trade close (realized R, best excursion, worst excursion),
so it needs no hindsight beyond the trade's own life and no opinion; the 0.25/0.5R cut-offs are coarse on purpose (a quarter R is about the cost of
a spread plus slippage, half an R is half the risk taken) so labels do not flip on noise. 'missed' (a valid setup the day did not trade) cannot be
derived from prices alone and is never emitted. Rows carry raw inputs (z, er, atr, stop, spread, levels, all R fields) so they can be re-labelled
or re-scored under another reward version without re-running. Warm-up is 1 day of bars (live uses 700); ATR EWM is converged by then.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pandas as pd

from executor import shadow

LABEL_VERSION = "mech-2"
STRATEGY = {"cid": "174d3504", "session": "london", "pair": "USDJPY", "family": "zfade",   # = frozen ~/.trading-executor/strategy.json
            "params": {"n": 24, "k": 1.5, "er_max": 1.0, "er_n": 24, "stop": 3.0, "tgt": False, "max_trades": 2}}
WIN_R, DEEP_R, LOSS_R = 0.25, 0.5, -0.5
DEFAULT_OUT = Path.home() / ".trading-executor" / "label-history.jsonl"


def classify(result_r: float, mfe_r: float, mae_r: float) -> str:
    if result_r >= WIN_R:
        return "correct" if mae_r < DEEP_R else "early"
    if mfe_r >= DEEP_R:
        return "late"
    return "wrong_side" if result_r <= LOSS_R else "scratch"


def excursions(bars: pd.DataFrame, side: int, entry: float, entry_t, exit_t, reason: str, sp: float, stop_dist: float) -> tuple[float, float]:
    """(MFE_R, MAE_R) over the trade's life on bid bars, short measured on the ask (bid + spread). A time exit only contributes its open, as in _hindsight."""
    w = bars.loc[entry_t:exit_t]
    if reason == "time":
        w = w.iloc[:-1]
    if not len(w):
        return 0.0, 0.0
    if side == 1:
        fav, adv = float(w.high.max()) - entry, entry - float(w.low.min())
    else:
        fav, adv = entry - (float(w.low.min()) + sp), float(w.high.max()) + sp - entry
    return round(max(0.0, fav) / stop_dist, 3), round(max(0.0, adv) / stop_dist, 3)


def label_day(bars: pd.DataFrame, day, intraday, strategy: dict = STRATEGY, pad_days: int = 1) -> tuple[list[dict], int]:
    """(rows, pending) for one session. `bars` = bid OHLC; pending = signals dropped because the next bar is not in the data."""
    day = pd.Timestamp(day).date()
    rs, re_, te, cutoff = intraday.windows(strategy["session"], day)
    pip = intraday.PIP.get(strategy["pair"], 1e-4)
    sl = bars.loc[rs - pd.Timedelta(days=pad_days):te + pd.Timedelta(minutes=5)]
    rep = shadow.replay(sl, strategy, day, intraday)
    if not rep:
        return [], 0
    out, pending = [], 0
    for r in rep:
        if not r["signal"]:
            continue
        if r.get("hs_reason") in (None, "pending", "open") or "hs_R" not in r:
            pending += 1
            continue
        side, stop_dist = int(r["signal"]), float(r["stop_pips"]) * pip
        sp = float(r["hs_spread_pips"]) * pip
        entry, entry_t, exit_t = float(r["hs_entry"]), pd.Timestamp(r["hs_entry_t"]), pd.Timestamp(r["hs_exit_t"])
        mfe, mae = excursions(sl, side, entry, entry_t, exit_t, r["hs_reason"], sp, stop_dist)
        res = float(r["hs_R"])
        out.append(dict(
            day=str(day), asof_bar=r["bar_utc"], kind="signal", side=side, entry_t=str(entry_t), entry=entry,
            stop=round(entry - side * stop_dist, 5), target=None, exit_t=str(exit_t), exit=float(r["hs_exit"]), exit_reason=r["hs_reason"],
            result_r=res, mfe_r=mfe, mae_r=mae, decision_quality=classify(res, mfe, mae), traded=True, first_signal=r["first_signal"],
            z=r["z"], er=r["er"], atr_pips=r["atr_pips"], stop_pips=r["stop_pips"], close=r["close"],
            spread_pips=r["hs_spread_pips"], spread_src=r["hs_spread_src"], label_version=LABEL_VERSION, strategy_cid=strategy["cid"]))
    if not out and not pending:
        out.append(dict(day=str(day), asof_bar=None, kind="no_signal", side=0, traded=False, result_r=0.0, decision_quality="no_setup",
                        label_version=LABEL_VERSION, strategy_cid=strategy["cid"], bars_in_window=len(rep)))
    return out, pending


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="JSON Lines path (default %(default)s); never the live learning-data.jsonl")
    ap.add_argument("--from", dest="d0", help="first session date YYYY-MM-DD")
    ap.add_argument("--to", dest="d1", help="last session date YYYY-MM-DD")
    ap.add_argument("--limit", type=int, help="label only the first N sessions in range")
    a = ap.parse_args(argv)
    if "learning-data" in Path(a.out).name:
        ap.error("refusing to write to the live learning-data file")
    from executor import config
    intraday = config.research_import()
    D = intraday.prepare(STRATEGY["pair"])                                  # cached Dukascopy bars; reads local files only
    bars, prof = D["bars"], intraday.spread_profile(STRATEGY["pair"])
    shadow.spread_for = lambda day, intr, pair, hour, *x, **k: (float(prof[hour]), "model")   # historic days: model spread, never the live quote/event logs
    days = sorted({d for d in bars.index.date if d.weekday() < 5})
    if a.d0:
        days = [d for d in days if d >= dt.date.fromisoformat(a.d0)]
    if a.d1:
        days = [d for d in days if d <= dt.date.fromisoformat(a.d1)]
    if a.limit:
        days = days[:a.limit]
    rows, sessions, empty, pending = [], 0, 0, 0
    for d in days:
        r, p = label_day(bars, d, intraday)
        pending += p
        if r:
            sessions += 1; rows += r
        else:
            empty += 1
    out = Path(a.out); out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.write_text("".join(json.dumps(r, default=str) + "\n" for r in rows))
    os.replace(tmp, out)
    sig = [r for r in rows if r["kind"] == "signal"]
    print(f"cache: {D['source']} {STRATEGY['pair']} M5 {bars.index[0]:%Y-%m-%d} .. {bars.index[-1]:%Y-%m-%d} ({len(bars)} bars)")
    print(f"sessions requested {len(days)}, labelled {sessions}, no data {empty}; signals labelled {len(sig)}, pending dropped {pending}; first-signal rows {sum(r['first_signal'] for r in sig)}")
    for k, v in sorted(collections.Counter(r["decision_quality"] for r in rows).items(), key=lambda kv: -kv[1]):
        print(f"  {k:<11}{v:>7}  {v / len(rows):6.1%}")
    if sig:
        import numpy as np
        f = [r["result_r"] for r in sig if r["first_signal"]]
        print(f"mean result_r all signals {np.mean([r['result_r'] for r in sig]):+.3f}R (n={len(sig)}); first-signal-per-day {np.mean(f):+.3f}R (n={len(f)}); gross of slippage")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
