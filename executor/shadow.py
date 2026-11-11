"""Shadow signal recorder. READ-ONLY and HINDSIGHT: replays the frozen signal over a day's closed M5 bars and writes one row per bar of the
entry window to `shadow-YYYY-MM-DD.csv`, whether or not a runner was up, the daily cap blocked it, or the runner started late.
Signals are the live ones (ZFadeLive); the `hs_*` columns are what each signal WOULD have done (entry at the next bar's open, stop = stop x ATR,
time exit at the force bar), charged one spread (best evidence available, column hs_spread_src) but no slippage, every signal treated independently. They are labelled hindsight, are never
fills, and never feed the pre-registered review. `first_signal` marks the one a runner on time (cap 1/day) would have taken.
It touches no broker method except `closed_bars()` and writes only its own file."""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

from . import config
from .signal_live import ZFadeLive

BAR = pd.Timedelta(minutes=5)
FIELDS = ["day", "bar_utc", "close", "z", "er", "atr_pips", "signal", "stop_pips", "first_signal", "runner",
          "hs_spread_pips", "hs_spread_src", "hs_entry_t", "hs_entry", "hs_exit_t", "hs_exit", "hs_reason", "hs_pips", "hs_R"]
# journal events that say what the runner did with a signal bar -> label
RUNNER_EVENTS = {"entered": "entered", "skipped_cap": "cap_blocked", "missed_signal": "missed_late", "skip_spread": "skipped_spread",
                 "skip_stop_band": "skipped_stop_band", "order_rejected": "order_rejected", "late_start_signal": "late_start"}


def path_for(day) -> Path:
    return config.TE_HOME / f"shadow-{pd.Timestamp(day).date()}.csv"


def runner_labels(day, events_path: Path | None = None) -> dict:
    """{signal bar 'YYYY-MM-DD HH:MM:SS': label} from events.jsonl for that day (the first label per bar wins: 'entered' beats later skips)."""
    p = events_path or config.EVENTS
    out: dict[str, str] = {}
    if not Path(p).exists():
        return out
    for line in Path(p).read_text().splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        lab = RUNNER_EVENTS.get(r.get("kind"))
        bar = r.get("signal_bar") if r.get("kind") == "entered" else r.get("bar")
        if lab and bar and str(bar).startswith(str(pd.Timestamp(day).date())):
            out.setdefault(str(pd.Timestamp(bar)), lab)
    return out


def _hindsight(bars: pd.DataFrame, sig_ts: pd.Timestamp, side: int, stop_dist: float, force_bar: pd.Timestamp, pip: float, sp_pips: float) -> dict:
    """`bars` are BID bars. A long fills at the ask (bid open + spread) and is stopped/closed on the bid; a short fills at the bid and is stopped/closed on the
    ask (bid + spread), exactly how the live order pays the spread once. Entry at the next bar's open, stop = fill -/+ stop_dist (a gap through the stop
    exits at that bar's open), flat at the force bar's open. Slippage and latency are not modelled."""
    nxt = sig_ts + BAR
    if nxt not in bars.index:
        return dict(hs_reason="pending")
    sp = sp_pips * pip
    entry = float(bars.at[nxt, "open"]) + (sp if side == 1 else 0.0)
    stop = entry - side * stop_dist
    exit_t = exit_p = None; reason = "open"
    for ts, r in bars.loc[nxt:].iterrows():
        o, h, l = float(r.open), float(r.high), float(r.low)
        if ts >= force_bar:
            exit_t, exit_p, reason = ts, o + (sp if side == -1 else 0.0), "time"; break
        if side == 1 and l <= stop:
            exit_t, exit_p, reason = ts, min(stop, o), "stop"; break
        if side == -1 and h + sp >= stop:
            exit_t, exit_p, reason = ts, max(stop, o + sp), "stop"; break
    if exit_t is None:                                       # day still in progress: mark to the last close, clearly "open"
        exit_t, exit_p = bars.index[-1], float(bars.close.iloc[-1]) + (sp if side == -1 else 0.0)
    pips = side * (exit_p - entry) / pip
    return dict(hs_entry_t=nxt, hs_entry=round(entry, 5), hs_exit_t=exit_t, hs_exit=round(exit_p, 5), hs_reason=reason,
                hs_pips=round(pips, 1), hs_R=round(pips / (stop_dist / pip), 3))


def spread_for(day, intraday, pair: str, hour: int, quotes_dir: Path | None = None, events_path: Path | None = None) -> tuple[float, str]:
    """Spread (pips) to charge the hindsight trades, best evidence first: the independent quote log's median for that day's London window (>=10 ok
    rows), else the runner's own per-bar spread samples that day (>=5), else the backtest's modelled spread for that hour."""
    day = str(pd.Timestamp(day).date())
    qp = (quotes_dir or config.TE_HOME) / f"quotes-{day}.csv"
    if qp.exists():
        q = pd.read_csv(qp)
        q = q[(q.status == "ok")]
        q = q[pd.to_datetime(q.ts_utc).dt.hour.between(7, 12)]
        if len(q) >= 10:
            return float(q.spread_pips.median()), "quotes"
    ep = events_path or config.EVENTS
    if Path(ep).exists():
        vals = []
        for line in Path(ep).read_text().splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("kind") == "spread" and str(r.get("bar", "")).startswith(day):
                vals.append(float(r["pips"]))
        if len(vals) >= 5:
            return float(np.median(vals)), "runner_samples"
    return float(intraday.spread_profile(pair)[hour]), "model"


def replay(bars: pd.DataFrame, strategy: dict, day, intraday, labels: dict | None = None, spread: tuple[float, str] | None = None) -> list[dict]:
    """One row per closed bar in [08:00 London, entry cutoff) on `day`. `bars` = bid OHLC, naive UTC index, enough history before `day` to warm up."""
    day = pd.Timestamp(day).date()
    rs, re_, te, cutoff = intraday.windows(strategy["session"], day)
    force_bar = te - BAR
    pip = intraday.PIP.get(strategy["pair"], 1e-4)
    sig = ZFadeLive(strategy["params"])
    rows, first_done = [], False
    for ts, r in bars[bars.index < cutoff].iterrows():
        sig.push(ts, r.open, r.high, r.low, r.close)
        if not (re_ <= ts < cutoff):
            continue
        st = sig.stats()
        if st is None:
            continue
        s = sig.evaluate()
        row = dict(day=str(day), bar_utc=str(ts), close=float(r.close), z=round(st[0], 3), er=round(st[1], 3),
                   atr_pips=round(sig.atr / pip, 2), signal=(s.side if s else 0), stop_pips="", first_signal=0, runner="")
        if s:
            row["stop_pips"] = round(s.stop_dist / pip, 2)
            if not first_done:
                row["first_signal"], first_done = 1, True
            row["runner"] = (labels or {}).get(str(ts), "no_event")
            sp_pips, src = spread or spread_for(day, intraday, strategy["pair"], int(ts.hour))
            row.update(hs_spread_pips=round(sp_pips, 2), hs_spread_src=src)
            row.update(_hindsight(bars, ts, s.side, s.stop_dist, force_bar, pip, sp_pips))
        rows.append(row)
    return rows


def write_day(rows: list[dict], day) -> Path:
    config.ensure_home()
    p = path_for(day); tmp = p.with_suffix(".tmp")
    with open(tmp, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore", restval="")
        w.writeheader(); w.writerows(rows)
    os.replace(tmp, p)
    return p


def days_to_process(bars: pd.DataFrame, n_days: int, today) -> list:
    """The last `n_days` weekdays (incl. today) that have bars at all."""
    have = {d for d in bars.index.date}
    today = pd.Timestamp(today).date(); out, d = [], today
    while len(out) < n_days and (today - d).days < 10:
        if d.weekday() < 5 and d in have:
            out.append(d)
        d -= dt.timedelta(days=1)
    return out


def summary(rows: list[dict]) -> str:
    sig = [r for r in rows if r["signal"]]
    if not sig:
        return f"{rows[0]['day'] if rows else '?'}: no signals in the entry window ({len(rows)} bars)"
    f = next((r for r in sig if r["first_signal"]), sig[0])
    return (f"{f['day']}: {len(sig)} signal bar(s) in {len(rows)}; first {f['bar_utc'][11:16]} UTC side {'long' if f['signal'] == 1 else 'short'} "
            f"z {f['z']:+.2f}, runner: {f['runner']}, hindsight {f.get('hs_reason', '')} {f.get('hs_pips', '')} pips")


def file_summaries(last: int = 5, home: Path | None = None) -> list[str]:
    """Report lines: one `summary()` per recent shadow-*.csv (HINDSIGHT; never mixed with the review's fills)."""
    files = sorted((home or config.TE_HOME).glob("shadow-*.csv"))[-last:]
    if not files:
        return ["shadow log: no shadow-*.csv yet (te-shadow.sh writes it after each session)"]
    out = ["shadow signal log (HINDSIGHT, gross of slippage, every signal independent; not evidence of edge):"]
    for f in files:
        rows = pd.read_csv(f, keep_default_na=False).to_dict("records")
        out.append("  " + summary([dict(r, signal=int(r["signal"] or 0), first_signal=int(r["first_signal"] or 0), z=float(r["z"])) for r in rows]))
    return out
