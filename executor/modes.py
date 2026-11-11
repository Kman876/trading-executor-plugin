"""Two entry modes, one owner per day (user 2026-11-03). They can never both act: a durable owner file is claimed once per day.

MODE 1 (M1) = the z-fade reversion: the z-fade picks the SIDE (locked for the day, fade the stretch), Opus finds the ENTRY, the retest code confirms it.
  Tightened confirmation: the z-fade only counts as a signal while its efficiency ratio is <= M1_ER_MAX (frozen strategy.json has an inert 1.0).
  M1 owns the day from the moment it arms a setup or enters.
MODE 2 (M2) = momentum continuation, pure code, NO Opus call (nothing to bottleneck on). Decided once, at the close of the bar before London 10:00:
  event = |net move from the 08:00 open| >= 25 pips AND ER >= 0.5 AND adverse excursion <= 5 pips (notes/momentum-backtest-2026-11-03.md, pre-registered).
  M1 must be neutral at that moment: it holds no position, has no armed setup and has made no trade today (the engine only asks us while flat and under the day cap).
  Then M2 claims the day, M1 is off until tomorrow, and the entry is S1: enter with the move at the next open, stop = lowest low (long) / highest high (short)
  of the last 12 closed bars -/+ 1 pip, flat at the session end. One M2 attempt, on that bar only; a refused entry is not retried.
Backtest status: M2 (S1) is INCONCLUSIVE, -0.08R, CI -0.40..+0.28, n=17 (it does not beat ordinary days); the M1 ER cap is a diagnostic, not a pre-registered pass."""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

from . import config, journal
from .opus_trader import OpusDecider, OpusSignal, _load_armed, _save_armed

M1, M2 = "M1", "M2"
K, N_MIN_PIPS, ER_MIN, ADV_MAX_PIPS, LOOK = 24, 25.0, 0.5, 5.0, 12      # pre-registered, mom_backtest.py primary cell
M1_ER_MAX = 0.5
TP_R = 10.0                  # the engine needs a take-profit; S1 has none, so it is parked 10R away and the engine's session-end flatten is the exit
BAR = pd.Timedelta(minutes=5)


def owner(day: str) -> str | None:
    try:
        d = json.loads(config.MODE_OWNER.read_text())
    except (FileNotFoundError, ValueError):
        return None
    return d.get("owner") if d.get("day") == day else None


def claim(day: str, who: str, why: str) -> bool:
    """Take the day for `who`. False if the other mode already holds it. Written atomically; idempotent for the current owner."""
    cur = owner(day)
    if cur is not None:
        return cur == who
    config.ensure_home()
    tmp = config.MODE_OWNER.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(day=day, owner=who, why=why, at=str(pd.Timestamp.utcnow()))))
    os.replace(tmp, config.MODE_OWNER)
    journal.event("mode_claim", day=day, owner=who, why=why)
    return True


def m2_event(bars: pd.DataFrame, window_open: pd.Timestamp, pip: float) -> dict | None:
    """Momentum features from the bars open_i..open_i+K-1 only (same maths as mom_backtest.features/is_event). Returns the feature dict; ev['event'] says if it qualifies."""
    w = bars[(bars.index >= window_open)].iloc[:K]
    if len(w) < K or w.index[0] != window_open:
        return None
    o0 = float(w.open.iloc[0])
    cs = np.concatenate(([o0], w.close.values))
    net = cs[-1] - o0
    if net == 0:
        return None
    d = 1 if net > 0 else -1
    path = np.abs(np.diff(cs)).sum()
    er = abs(net) / path if path > 0 else 0.0
    adv = max(0.0, o0 - float(w.low.min())) if d > 0 else max(0.0, float(w.high.max()) - o0)
    ev = dict(side=d, net_pips=round(abs(net) / pip, 1), er=round(er, 3), adverse_pips=round(adv / pip, 1))
    ev["event"] = ev["net_pips"] >= N_MIN_PIPS and er >= ER_MIN and ev["adverse_pips"] <= ADV_MAX_PIPS
    return ev


class ModeDecider(OpusDecider):
    """OpusDecider whose z-fade side lock is on with the tightened ER cap (M1), plus the M2 switch in front of it.
    no_lock=True (no_direction_lock file): M1 runs without the z-fade side lock (Opus picks direction via STEP 1 bias), M2 still uses its own side."""

    def __init__(self, params: dict, no_lock: bool = False, **kw):
        self._no_lock = no_lock
        super().__init__(params=None if no_lock else {**params, "er_max": min(params["er_max"], M1_ER_MAX)}, **kw)
        self._m2_params = params  # M2 still needs the z-fade params for its own event detection

    def entry(self, bars, quote, now, info) -> OpusSignal | None:
        bar = bars.index[-1]
        day = f"{bar:%Y-%m-%d}"
        decision_bar = info["window_open"] + (K - 1) * BAR            # the bar that closes at London 10:00
        own = owner(day)
        if own is None and _load_armed(day) is not None:             # an M1 setup exists (e.g. armed before a restart): the day is M1's
            claim(day, M1, "z-fade setup already armed")
            own = M1
        if own == M1 and bar == decision_bar and _load_armed(day) is None:   # 2026-11-04: an M1 arm that was cancelled (no trade, no armed setup) left the day locked and M2 never ran
            config.MODE_OWNER.unlink(missing_ok=True)
            journal.event("mode_release", day=day, owner=M1, why="armed setup cancelled, no trade: M1 is neutral at the decision bar")
            own = None
        if own is None and bar == decision_bar:
            ev = m2_event(bars, info["window_open"], self.pip)
            journal.event("m2_check", bar=bar, **(ev or dict(event=False, why="not enough bars")))
            if ev and ev["event"] and _load_armed(day) is None and claim(day, M2, f"momentum event {ev}"):
                return self._m2_signal(bars, quote, bar, ev)
        if owner(day) == M2:
            return None                                              # M2 owns today and has had its one chance
        sig = super().entry(bars, quote, now, info)
        if (sig is not None or _load_armed(day) is not None) and not claim(day, M1, "z-fade setup armed or entered"):
            _save_armed(None)                                        # cannot happen single-threaded; if it ever does, M1 backs off
            return None
        return sig

    def _m2_signal(self, bars, quote, bar, ev) -> OpusSignal | None:
        side, pip = ev["side"], self.pip
        ref = quote["ask"] if side > 0 else quote["bid"]
        last = bars.tail(LOOK)
        stop = float(last.low.min()) - pip if side > 0 else float(last.high.max()) + pip
        risk = (ref - stop) * side
        if risk <= 0:
            journal.event("m2_skip", bar=bar, why="price already through the stop", ref=ref, stop=stop)
            return None
        tp = ref + side * TP_R * risk
        note = f"M2 momentum continuation: {ev['net_pips']} pips since the 08:00 open, ER {ev['er']}, adverse {ev['adverse_pips']} pips"
        config.ensure_home()
        with open(config.DECISIONS, "a") as f:                       # same log as Opus, tagged so reports can split the modes
            f.write(json.dumps(dict(bar=bar, kind="m2", pos=False, action="BUY" if side > 0 else "SELL", mode="M2", stop=stop, tp=tp, ref=ref, reason=note), default=str) + "\n")
        return OpusSignal(side=side, stop_price=stop, tp_price=tp, ref_price=ref, note=note)
