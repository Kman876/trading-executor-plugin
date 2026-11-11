"""Wall-clock loop around Engine.step. Wakes a few seconds after every 5-minute boundary."""
from __future__ import annotations

import socket
import time

import pandas as pd

from . import journal
from .broker import utcnow
from .engine import Engine

LAG_S = 3          # wait this long after the boundary so the broker has finalised the closed bar
TRANSIENT_MAX = 6  # consecutive failed ticks (30 min) of a vanished bridge before giving up and dying, so the watchdog takes over


def is_transient(e: BaseException) -> bool:
    """A dead tunnel or closed rpyc stream. Code bugs (NameError...), rejected/unanswered orders and config errors are never transient."""
    return isinstance(e, (EOFError, ConnectionError, TimeoutError, socket.timeout, BrokenPipeError))


def once(engine: Engine, now: pd.Timestamp | None = None) -> str:
    now = now or utcnow()
    status = engine.step(now)
    if engine.pending is not None and engine.broker.position() is None:      # position closed since last tick
        ex = engine.broker.last_exit()
        if ex is not None:
            engine.record_exit(ex["time"], ex["price"], ex["reason"])
    return status


def loop(engine: Engine, stop_after: pd.Timestamp | None = None) -> None:
    fails = 0
    while True:
        now = utcnow()
        nxt = now.floor("5min") + pd.Timedelta(seconds=LAG_S)
        if now >= nxt:
            nxt += pd.Timedelta(minutes=5)
        time.sleep(max(0.0, (nxt - utcnow()).total_seconds()))
        try:
            st = once(engine)
            fails = 0
            if st not in ("before_window", "weekend", "outside_entry_window", "no_signal", "waiting", "late_start"):
                journal.event("step", status=st)
        except Exception as e:                     # never die silently
            transient = is_transient(e)
            journal.event("error", error=repr(e)[:400], transient=transient, consecutive=fails + 1)
            if transient and fails + 1 < TRANSIENT_MAX:
                fails += 1                         # the next tick retries; the engine keeps its day state, the ledger stops a second trade
                rec = getattr(engine, "reconnect", None)
                if rec is not None:
                    try:
                        ok = bool(rec())
                    except Exception:
                        ok = False
                    journal.event("reconnect", ok=ok)
                continue
            raise                                  # code bug, unanswered order or a bridge that never returns: the cron watchdog repairs/alerts
        if stop_after is not None and utcnow() >= stop_after:
            return
