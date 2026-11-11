"""Independent quote/spread logger. READ-ONLY: it only calls `broker.quote()` (and, after repeated failures, a connection swap that never calls start/login).
One row a minute into its own file `quotes-YYYY-MM-DD.csv`; it never writes events.jsonl or fills.csv, so the pre-registered review's spread
samples and the strategy ledger are untouched. It runs whether or not the runner is up, so a runner-down day still yields cost evidence."""
from __future__ import annotations

import csv
import time
from pathlib import Path

import pandas as pd

from . import config
from .broker import utcnow

FIELDS = ["ts_utc", "bid", "ask", "spread_pips", "tick_age_s", "status"]
STALE_S = 120          # a tick older than this means the feed is frozen or the market is closed: logged as "stale", not as a spread
SAMPLE_AT_S = 30       # seconds past the minute: the runner steps and orders at :03 after each 5-minute boundary, a logger read never sits beside it
FAILS_BEFORE_RECONNECT = 3
FAILS_BEFORE_GIVING_UP = 10        # 10 failed minutes: exit non-zero, the cron starter restarts it within 15 minutes


def path_for(day) -> Path:
    return config.TE_HOME / f"quotes-{pd.Timestamp(day).date()}.csv"


def append(row: dict) -> None:
    config.ensure_home()
    p = path_for(row["ts_utc"])
    new = not p.exists()
    with open(p, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        if new:
            w.writeheader()
        w.writerow(row)


def sample(broker, now: pd.Timestamp, pip: float) -> dict:
    """One row from one broker.quote() call. Never raises for a bad tick; a broker exception propagates to the caller."""
    q = broker.quote()
    age = (now - q["time"]).total_seconds()
    row = dict(ts_utc=now.strftime("%Y-%m-%d %H:%M:%S"), bid=q["bid"], ask=q["ask"],
               spread_pips=round((q["ask"] - q["bid"]) / pip, 2), tick_age_s=round(age, 1), status="ok")
    if age > STALE_S:
        row["status"] = "stale"
    elif q["ask"] < q["bid"]:
        row["status"] = "crossed"
    return row


def loop(broker, until: pd.Timestamp, pip: float, interval: int = 60, reconnect=None, now=utcnow, sleep=time.sleep) -> int:
    """Sample at every `interval` seconds (+30 s after the boundary) until `until` (naive UTC). Returns 0 at the end of the window,
    1 if the feed failed for FAILS_BEFORE_GIVING_UP samples in a row. Failures are logged as rows so gaps are visible."""
    fails = 0
    while True:
        t = now()
        if t >= until:
            return 0
        nxt = t.floor(f"{interval}s") + pd.Timedelta(seconds=interval + SAMPLE_AT_S)
        sleep(max(0.0, (nxt - now()).total_seconds()))
        t = now()
        if t >= until:
            return 0
        try:
            row = sample(broker, t, pip)
            fails = 0
        except Exception as e:                       # a dead tunnel, an uninitialised terminal...: log the gap, then try to heal
            fails += 1
            row = dict(ts_utc=t.strftime("%Y-%m-%d %H:%M:%S"), bid="", ask="", spread_pips="", tick_age_s="", status=f"error:{type(e).__name__}")
            if fails >= FAILS_BEFORE_RECONNECT and reconnect is not None:
                try:
                    reconnect()
                except Exception:
                    pass
        append(row)
        if fails >= FAILS_BEFORE_GIVING_UP:
            return 1


def summary(model=None) -> list[str]:
    """Report lines: live quote spread by UTC hour over every quotes-*.csv ('ok' rows only), next to the model hour if given."""
    files = sorted(config.TE_HOME.glob("quotes-*.csv"))
    if not files:
        return ["quote log: no quotes-*.csv yet (te.py quotes runs 07:00-13:00 UTC from cron)"]
    df = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    ok = df[df.status == "ok"].copy()
    bad = len(df) - len(ok)
    if ok.empty:
        return [f"quote log: {len(df)} rows, none usable ({bad} stale/error)"]
    ok["hour"] = pd.to_datetime(ok.ts_utc).dt.hour
    g = ok.groupby("hour").spread_pips
    parts = []
    for h in g.size().index:
        m = f" model {model(int(h)):.2f}" if model else ""
        parts.append(f"{int(h)}h med {g.median()[h]:.2f} p90 {g.quantile(.9)[h]:.2f}{m} n={int(g.size()[h])}")
    return [f"quote log (independent of trades) spread by UTC hour, pips, {len(files)} day(s), {len(ok)} ok rows, {bad} stale/error: " + "  ".join(parts)]
