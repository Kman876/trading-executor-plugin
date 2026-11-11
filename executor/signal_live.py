"""Incremental (bar-by-bar) version of intraday.py's zfade signal.

Conventions copied from intraday.py: a signal is evaluated at a CLOSED bar and acted on at the next bar's open;
rolling stats are causal (window includes the signal bar); stop = stop * ATR(signal bar); ATR is an EWM(span=14, adjust=False)
of the true range. Only the zfade family is implemented: it is the only family the frozen champion uses.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

ALPHA = 2.0 / (14 + 1)


@dataclass
class Signal:
    side: int          # +1 long, -1 short
    z: float
    er: float
    stop_dist: float   # price units: stop * ATR at the signal bar


class ZFadeLive:
    def __init__(self, params: dict):
        if "n" not in params:
            raise ValueError("zfade params expected")
        if params.get("tgt"):
            raise NotImplementedError("target exits are not implemented; the frozen champion has tgt=false")
        self.p = params
        self.n, self.er_n = params["n"], params["er_n"]
        self.closes: deque[float] = deque(maxlen=max(self.n, self.er_n + 1))
        self.atr: float | None = None
        self.prev_close: float | None = None
        self.last_ts = None

    def push(self, ts, o: float, h: float, l: float, c: float) -> None:
        """Feed one CLOSED bar (in time order). Bars already seen (ts <= last_ts) are ignored, so re-feeding is safe."""
        if self.last_ts is not None and ts <= self.last_ts:
            return
        tr = h - l if self.prev_close is None else max(h - l, abs(h - self.prev_close), abs(l - self.prev_close))
        self.atr = tr if self.atr is None else ALPHA * tr + (1 - ALPHA) * self.atr
        self.closes.append(c)
        self.prev_close = c
        self.last_ts = ts

    def ready(self) -> bool:
        return len(self.closes) >= max(self.n, self.er_n + 1) and self.atr is not None

    def stats(self) -> tuple[float, float] | None:
        """(z, efficiency ratio) at the latest pushed bar, with NO threshold applied, or None until enough bars. Read-only; evaluate() uses it."""
        if not self.ready():
            return None
        c = np.fromiter(self.closes, float)
        win = c[-self.n:]
        mu, sd = win.mean(), win.std(ddof=0)
        z = (c[-1] - mu) / sd if sd and not np.isnan(sd) else 0.0
        d = np.abs(np.diff(c))[-self.er_n:]
        net, path = abs(c[-1] - c[-1 - self.er_n]), d.sum()
        er = net / path if path and not np.isnan(path) else 1.0
        return float(z), float(er)

    def evaluate(self) -> Signal | None:
        """Signal at the latest pushed bar, or None. Mirrors the zfade branch of intraday.run_day."""
        st = self.stats()
        if st is None:
            return None
        z, er = st
        if abs(z) >= self.p["k"] and er <= self.p["er_max"]:
            return Signal(side=-1 if z > 0 else 1, z=float(z), er=float(er), stop_dist=float(self.p["stop"] * self.atr))
        return None
