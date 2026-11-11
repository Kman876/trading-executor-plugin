"""Simulated broker that replays historical bars with the same fill/stop rules as intraday._run_position.
Used for the parity gate and for `te replay`. Not a market model: it only checks the Engine's decisions."""
from __future__ import annotations

import pandas as pd

from . import config

WARM = 700   # closed bars handed to the engine each step (what the live broker also returns)


class SimBroker:
    def __init__(self, bars: pd.DataFrame, spread: pd.Series, pip: float):
        self.bars, self.spread, self.pip = bars, spread, pip
        self.j = 0                       # index of the bar whose open is "now"
        self.pos: dict | None = None
        self.exit: dict | None = None
        self.log: list[dict] = []
        self._ticket = 0

    # time control (driven by the replay loop)
    def set_bar(self, j: int) -> None:
        self.j = j

    def _o(self, j): return float(self.bars.open.iloc[j])

    def gap_check(self) -> None:
        """At the bar open: a stop already breached fills at the open (stop_gap)."""
        if not self.pos:
            return
        j, p = self.j, self.pos
        o, sp = self._o(j), float(self.spread.iloc[j])
        if p["side"] > 0 and o <= p["stop"]:
            self._close(o, "stop_gap")
        elif p["side"] < 0 and o + sp >= p["stop"]:
            self._close(o + sp, "stop_gap")

    def intrabar(self) -> None:
        """Stop touched inside the bar (also the entry bar, as _run_position starts at the fill bar)."""
        if not self.pos:
            return
        j, p = self.j, self.pos
        sp = float(self.spread.iloc[j])
        if p["side"] > 0 and float(self.bars.low.iloc[j]) <= p["stop"]:
            self._close(p["stop"], "stop")
        elif p["side"] < 0 and float(self.bars.high.iloc[j]) + sp >= p["stop"]:
            self._close(p["stop"], "stop")

    def _close(self, price, reason):
        t = self.bars.index[self.j]
        self.exit = dict(time=t if reason == "stop_gap" or reason == "time" else t + pd.Timedelta(minutes=2), price=price, reason=reason)
        self.log.append(dict(side=self.pos["side"], entry_t=self.pos["time"], exit_t=self.bars.index[self.j], entry=self.pos["price"],
                             exit=price, reason=reason))
        self.pos = None

    # engine-facing API
    def closed_bars(self):
        return self.bars.iloc[max(0, self.j - WARM):self.j]   # bars strictly before the current bar's open are closed

    def quote(self):
        o, sp = self._o(self.j), float(self.spread.iloc[self.j])
        return dict(bid=o, ask=o + sp, time=self.bars.index[self.j])

    def position(self):
        return None if self.pos is None else dict(self.pos)

    def open(self, side, stop_dist, volume):
        o, sp = self._o(self.j), float(self.spread.iloc[self.j])
        price = o + sp if side > 0 else o
        self._ticket += 1
        self.pos = dict(ticket=self._ticket, side=side, price=price, time=self.bars.index[self.j], stop=price - side * stop_dist)
        self.exit = None
        return dict(price=price, time=self.bars.index[self.j], ticket=self._ticket, bid=o, ask=o + sp, ref_open_bid=o)

    def close(self, ticket):
        o, sp = self._o(self.j), float(self.spread.iloc[self.j])
        price = o if self.pos["side"] > 0 else o + sp
        self._close(price, "time")
        return dict(price=price, time=self.bars.index[self.j])

    def last_exit(self):
        return self.exit

    def nothing_exposed(self) -> bool:
        return self.pos is None


def replay(D: dict, strategy: dict, days, limits=None):
    """Drive the real Engine bar by bar over historical days. Returns the SimBroker (its .log holds the trades)."""
    import datetime as dt
    from .engine import Engine, BAR
    intraday = config.research_import()
    sim = SimBroker(D["bars"], D["spread"], D["pip"])
    from .risk import Limits
    eng = Engine(strategy, sim, limits=limits or Limits().unrestricted(), orders=True, dry_run_flag=True, use_ledger=False)
    idx = D["bars"].index
    for day in days:
        if dt.date.weekday(day) >= 5:
            continue
        rs, re_, te, cutoff = intraday.windows(strategy["session"], day)
        lo, hi, r_b = idx.searchsorted(rs), idx.searchsorted(te), idx.searchsorted(re_)
        if hi - lo < 10 or hi - r_b < 6:                  # same early exits as run_day
            continue
        for j in range(r_b + 1, hi):
            sim.set_bar(j)
            sim.gap_check()
            eng.step(idx[j] + pd.Timedelta(seconds=1))
            sim.intrabar()
    return sim
