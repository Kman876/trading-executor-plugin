"""Hard limits. These live outside the signal code on purpose: nothing the strategy says can bypass them."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace

from . import config

# MetaTrader5 ACCOUNT_TRADE_MODE_*: 0 demo, 1 contest, 2 real
TRADE_MODE_DEMO = 0


class Refused(Exception):
    """Raised when the account is not a whitelisted demo account. CLI maps this to exit code 3."""


@dataclass(frozen=True)
class Limits:
    """Hard guardrails. They are applied on top of the frozen strategy and can only make it trade LESS, never more.
    R:R is deliberately NOT a gate: the strategy has no profit target and every target tested in the backtest was worse
    than none (council 2026-10-24). R and realised payoff are measured and logged instead."""
    volume: float = 0.01            # lots, fixed (1R in dollars still varies with the stop; it is logged per trade)
    max_positions: int = 1
    max_trades_per_day: int = 1     # attempts, counted in a durable ledger (a restart cannot allow a second trade)
    daily_loss_pips: float = 60.0   # backstop only: with 1 trade/day and a 40-pip stop band it cannot normally bind
    max_spread_pips: float = 1.5    # skip (and log) the entry if the live spread is wider; ~1.5 is where the backtest edge hits zero
    stop_min_pips: float = 8.0      # 1R (= 3 ATR) outside this band is treated as bad data, not as an edge filter
    stop_max_pips: float = 40.0
    max_rejects: int = 3            # definitive order rejections per day before the engine stops trying (no hammering the server)
    min_rr: float = 0.0             # Opus mode: net R:R floor ((tp - spread) / (stop + spread)); 0 = off (the frozen z-fade has no target)
    allow_late_start: bool = False  # G13: a runner whose day began after the first eligible signal bar never enters; only a human flag turns this on
    hold_to_exit: bool = False      # an OPEN position outlives the session flat and ends only on its stop or its target (the entry cutoff is untouched)
    be_at_R: float = 0.0            # move the stop to entry once the trade has seen this much favourable excursion in R; 0 = off
    trail_at_R: float = 0.0         # start trailing after this much favourable excursion in R; 0 = off
    trail_atr: float = 0.0          # trail this many ATR behind the best price, ratchet only

    @staticmethod
    def for_opus() -> "Limits":
        """Rails for the discretionary trader: same lot, 1 trade/day and kill switch; a tighter stop floor (sweep entries have tight stops), a little
        more spread room, and no late-start guard (that guard belongs to the fixed signal bar).

        Exit management (2026-11-17, 2633-trade sweep over 2016-08..2026-10 in the researcher's cache): a 2.0 R:R floor, no time-based flat for an
        open position, breakeven at +1.0R and a 3-ATR ratchet trail after +2.0R. The four go together: holding past the session WITHOUT the
        breakeven and the trail was the worst variant tested (expR -0.0121, maxDD -154.8R vs +0.0121 / -96.3R with them).
        TE_RR=legacy restores the pre-2026-11-17 rails (1.5 floor, flat at the session end, no stop management)."""
        if os.environ.get("TE_RR", "").lower() == "legacy":
            return Limits(stop_min_pips=5.0, max_spread_pips=2.0, min_rr=1.5, allow_late_start=True)
        return Limits(stop_min_pips=5.0, max_spread_pips=2.0, min_rr=2.0, allow_late_start=True,
                      hold_to_exit=True, be_at_R=1.0, trail_at_R=2.0, trail_atr=3.0)

    def unrestricted(self) -> "Limits":
        """For parity/replay tests only: the guardrails off, so the engine can be compared with the raw backtest."""
        return replace(self, max_trades_per_day=99, max_spread_pips=float("inf"), stop_min_pips=0.0, stop_max_pips=float("inf"), allow_late_start=True,
                       hold_to_exit=False, be_at_R=0.0, trail_at_R=0.0, trail_atr=0.0)


def _ledger() -> dict:
    try:
        return json.loads(config.LEDGER.read_text())
    except (FileNotFoundError, ValueError):
        return {}


def ledger_count(mode: str, day) -> int:
    return int(_ledger().get(f"{mode}:{day}", 0))


def ledger_add(mode: str, day) -> int:
    """Record a trade ATTEMPT before the order is sent, so a crash between order and bookkeeping cannot cause a second trade."""
    config.ensure_home()
    d = _ledger()
    d[f"{mode}:{day}"] = int(d.get(f"{mode}:{day}", 0)) + 1
    tmp = config.LEDGER.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=0))
    os.replace(tmp, config.LEDGER)
    return d[f"{mode}:{day}"]


def first_start_of_day(mode: str, day, now):
    """The first time a runner of this mode stepped on `day` (naive UTC Timestamp). Written once, then returned unchanged, so a crash-restart
    later in the day cannot make an on-time day look late, nor a late day look on time."""
    import pandas as pd
    config.ensure_home()
    try:
        d = json.loads(config.DAY_START.read_text())
    except (FileNotFoundError, ValueError):
        d = {}
    k = f"{mode}:{day}"
    if k not in d:
        d[k] = pd.Timestamp(now).isoformat()
        tmp = config.DAY_START.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=0))
        os.replace(tmp, config.DAY_START)
    return pd.Timestamp(d[k])


def ledger_release(mode: str, day) -> int:
    """Give an attempt back after the server definitively rejected the order and nothing is open (never below 0)."""
    config.ensure_home()
    d = _ledger()
    d[f"{mode}:{day}"] = max(0, int(d.get(f"{mode}:{day}", 0)) - 1)
    tmp = config.LEDGER.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=0))
    os.replace(tmp, config.LEDGER)
    return d[f"{mode}:{day}"]


def check_account(info: dict, login: dict) -> None:
    """Demo-only lock. `info` is account_info() as a dict. Every condition must hold or this raises Refused."""
    if info is None:
        raise Refused("no account info from the bridge")
    if info.get("trade_mode") != TRADE_MODE_DEMO:
        raise Refused(f"account trade_mode={info.get('trade_mode')} is not DEMO (0); live trading is not supported")
    allowed = [s.strip().lower() for s in login.get("allowed_servers", "").split(",") if s.strip()]
    if not allowed:
        raise Refused("allowed_servers missing in the login file (list the demo server names you trust)")
    if str(info.get("server", "")).lower() not in allowed:
        raise Refused(f"server {info.get('server')!r} is not in allowed_servers")
    if str(login.get("login", "")) and str(info.get("login")) != str(login["login"]):
        raise Refused("logged-in account number differs from the login file")


def kill_switch_on() -> bool:
    return config.STOP_FILE.exists()
