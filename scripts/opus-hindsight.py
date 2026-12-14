#!/usr/bin/env python
"""Opus hindsight replay: ask the real Opus model what it would have decided on a past day,
using Dukascopy cached bars (no live bridge needed).

Usage: python -I scripts/opus-hindsight.py [YYYY-MM-DD]
Default: yesterday (the most recent completed trading day).

Output: ~/.trading-executor/improve/opus-hindsight-DATE.json
        One record per Opus call with the decision, reasoning, latency, and chart path.
        Also appends a summary line to opus-hindsight.jsonl.

This is HINDSIGHT data: Opus sees bars up to the first signal bar's close, the same view
it would have had live. It is stored apart from real fills and shadow rows.
"""
from __future__ import annotations
import datetime, json, os, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from executor import config

PY_PATH = config.RESEARCH
if str(PY_PATH) not in sys.path:
    sys.path.insert(0, str(PY_PATH))

import pandas as pd
import dukas
import intraday

DAY_STR = sys.argv[1] if len(sys.argv) > 1 else None
if DAY_STR is None:
    today = datetime.date.today()
    d = today - datetime.timedelta(days=1)
    while d.weekday() >= 5:
        d -= datetime.timedelta(days=1)
    DAY_STR = d.isoformat()

DAY = pd.Timestamp(DAY_STR).date()
OUT_DIR = config.TE_HOME / "improve"
OUT_DIR.mkdir(parents=True, exist_ok=True)
OUT_FILE = OUT_DIR / f"opus-hindsight-{DAY}.json"
JSONL = OUT_DIR / "opus-hindsight.jsonl"

# skip if already done
if OUT_FILE.exists():
    print(f"hindsight for {DAY} already exists: {OUT_FILE}")
    sys.exit(0)

# load Dukascopy bars
pair = "USDJPY"
dukas.download([(pair, DAY, "BID")])   # no-op when cached
bars_all, src = intraday.load_5m(pair)
if bars_all.empty:
    print(f"no Dukascopy bars available"); sys.exit(1)

day_bars = bars_all[bars_all.index.date <= DAY]
if len(day_bars) < 300:
    print(f"only {len(day_bars)} bars up to {DAY}, need >= 300"); sys.exit(1)
# never replay an older day's bars under this day's label: the record feeds the trader's memory graph
if day_bars.index[-1].date() != DAY:
    print(f"no bars for {DAY} yet (cache ends {day_bars.index[-1]})"); sys.exit(1)

# find the session windows
strat = config.load_strategy()
rs, re_, te, cutoff = intraday.windows(strat["session"], DAY)

# find the first signal bar (from shadow CSV if available, else replay the z-fade)
first_signal_bar = None
shadow_path = config.TE_HOME / f"shadow-{DAY}.csv"
if shadow_path.exists():
    import csv
    with open(shadow_path, newline="") as fh:
        for row in csv.DictReader(fh):
            if row.get("first_signal") == "1":
                first_signal_bar = pd.Timestamp(row["bar_utc"])
                break

if first_signal_bar is None:
    # replay the z-fade to find the first signal
    from executor.signal_live import ZFadeLive
    sig = ZFadeLive(strat["params"])
    for ts, r in day_bars.iterrows():
        sig.push(ts, r.open, r.high, r.low, r.close)
        if ts >= re_:
            s = sig.evaluate()
            if s:
                first_signal_bar = ts
                break

# determine the as-of time: if there was a signal, use 5 min after (Opus sees the closed signal bar);
# if no signal, use the entry cutoff (Opus sees the whole window and says WAIT)
if first_signal_bar is not None:
    asof = first_signal_bar + pd.Timedelta(minutes=5)
else:
    asof = cutoff

cut = day_bars[day_bars.index + pd.Timedelta(minutes=5) <= asof]
if len(cut) < 100:
    print(f"only {len(cut)} bars before {asof}"); sys.exit(1)

# build a fake quote from the last close
pip_val = intraday.PIP.get(pair, 0.01)
px = float(cut.close.iloc[-1])
# use measured spread (~0.9 pips) for the quote
spread_pips = float(os.environ.get("TE_SIM_SPREAD", 0.9))
q = dict(bid=px, ask=round(px + spread_pips * pip_val, 5), time=asof)

# redirect decisions to a hindsight file so the live state is untouched
orig_decisions = config.DECISIONS
orig_armed = config.ARMED
config.DECISIONS = config.TE_HOME / f"opus_hindsight_decisions_{DAY}.jsonl"
config.ARMED = config.TE_HOME / f"opus_hindsight_armed_{DAY}.json"
config.ARMED.unlink(missing_ok=True)
config.DECISIONS.unlink(missing_ok=True)

from executor.opus_trader import OpusDecider, TIMEOUT_S
from executor.engine import Engine
from executor.risk import Limits

info = Engine._info(re_, cutoff, te, Limits.for_opus())

t0 = time.time()
try:
    sig_result = OpusDecider(
        params=None if (config.TE_HOME / "no_direction_lock").exists() else strat["params"]
    ).entry(cut, q, asof, info)
    elapsed = time.time() - t0
    error = None
except Exception as e:
    sig_result = None
    elapsed = time.time() - t0
    error = str(e)

# read the decision record
rec = {}
if config.DECISIONS.exists():
    lines = config.DECISIONS.read_text().splitlines()
    if lines:
        rec = json.loads(lines[-1])

armed = None
if config.ARMED.exists():
    armed = json.loads(config.ARMED.read_text())

# clean up temp files
config.DECISIONS.unlink(missing_ok=True)
config.ARMED.unlink(missing_ok=True)
config.DECISIONS = orig_decisions
config.ARMED = orig_armed

# build the hindsight record
result = {
    "day": str(DAY),
    "type": "opus_hindsight",
    "asof": str(asof),
    "first_signal_bar": str(first_signal_bar) if first_signal_bar else None,
    "had_signal": first_signal_bar is not None,
    "action": rec.get("action"),
    "reason": rec.get("reason"),
    "stop": rec.get("stop"),
    "tp": rec.get("tp"),
    "latency_s": round(elapsed, 1),
    "chart": rec.get("chart"),
    "error": error or rec.get("error"),
    "armed": armed is not None,
    "armed_detail": armed,
    "bars_shown": len(cut),
    "last_bar": str(cut.index[-1]),
    "quote": q,
    "spread_pips": spread_pips,
}

# write the full record
OUT_FILE.write_text(json.dumps(result, indent=1, default=str))

# append summary to JSONL
summary = {k: result[k] for k in ("day", "type", "asof", "had_signal", "action", "reason",
                                     "latency_s", "error", "armed")}
with open(JSONL, "a") as fh:
    fh.write(json.dumps(summary) + "\n")

print(f"opus hindsight {DAY}: action={result['action']} signal={result['had_signal']} "
      f"armed={result['armed']} latency={result['latency_s']}s")
if error:
    print(f"ERROR: {error}")
