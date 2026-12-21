"""Per-bar decision loop. Broker-agnostic: the same Engine drives MT5, the dry-run broker and the parity simulator.

Broker interface (all times are naive UTC pandas Timestamps; bar index = bar OPEN time):
  closed_bars()        -> DataFrame[open,high,low,close] of CLOSED bars, oldest first
  quote()              -> dict(bid, ask, time)
  position()           -> None | dict(ticket, side, price, time)
  open(side, stop_dist, volume) -> dict(price, time, ticket, bid, ask, ref_open_bid)
  close(ticket)        -> dict(price, time)
  last_exit()          -> None | dict(time, price, reason)   most recent closed position today
  nothing_exposed()    -> bool   no open position and no pending order (a rejected order may then be treated as 'did not happen')
  open() raises OrderRejected when the server answered and filled nothing; any other exception means the outcome is unknown
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import time
from pathlib import Path

import pandas as pd

from . import config, journal
from .broker import OrderRejected, TRANSIENT_RETCODES
from .risk import Limits, first_start_of_day, kill_switch_on, ledger_add, ledger_count, ledger_release
from .opus_trader import MAX_DRIFT_PIPS
from .signal_live import ZFadeLive

BAR = pd.Timedelta(minutes=5)
ORDER_TRIES = 3                           # tries per signal when the server answers with a transient rejection (requote, price changed)
RETRY_PAUSE_S = 1.0
MAX_LATENCY = pd.Timedelta(seconds=45)    # a signal acted on later than this is logged as missed, not traded


def is_late_start(first_start, re_: pd.Timestamp) -> bool:
    """True when the runner's first step of the day came after the first eligible signal bar (the bar opening at the entry-window start) could still be
    acted on: window open + one bar + the latency allowance. An unknown start (None) is trusted, as it is for replays and direct test calls."""
    return first_start is not None and pd.Timestamp(first_start) > re_ + BAR + MAX_LATENCY



def _round(x, n):
    return round(x, n) if x == x else None  # NaN -> null in the journal


class Engine:
    def __init__(self, strategy: dict, broker, limits: Limits | None = None, spread_model=None, orders: bool = False,
                 dry_run_flag: bool = True, use_ledger: bool = True, decider=None):
        intraday = config.research_import()
        self.intraday = intraday
        self.s = strategy
        self.sess = strategy["session"]
        self.broker = broker
        self.limits = limits or Limits()
        self.spread_model = spread_model          # callable(hour_utc) -> pips, or None
        self.orders = orders
        self.dry_flag = dry_run_flag
        self.sig = ZFadeLive(strategy["params"])
        self.day: dt.date | None = None
        self.trades_today = 0
        self.last_exit_bar = None
        self.day_ok: bool | None = None
        self.realised_pips = 0.0
        self.pending: dict | None = None
        self.halted = False
        self.rejects = 0
        self.decider = decider                    # None = frozen z-fade; an OpusDecider = Opus decides entries and exits (every rail below still applies)
        self.mode = ("opus-" if decider is not None else "") + ("dry" if dry_run_flag else "orders")
        self._managed_bar = None
        self.use_ledger = use_ledger              # replays/tests switch this off; real runs always keep it on
        self._sampled_bar = None
        self._cap_logged = None
        self._protected_bar = None
        self._no_risk_logged = False
        self._risk0 = None                        # the entry's original stop distance and fill time: what _protect measures R against
        self._entry_t = None

    @property
    def cap(self) -> int:
        """Effective trades/day: the guardrail can only lower the frozen strategy's own max_trades."""
        return min(int(self.s["params"]["max_trades"]), self.limits.max_trades_per_day)

    # ------------------------------------------------------------------ helpers
    def _new_day(self, day: dt.date, now: pd.Timestamp | None = None) -> None:
        self.day, self.last_exit_bar, self.day_ok = day, None, None
        self.first_start = (first_start_of_day(self.mode, day, now) if self.use_ledger else now) if now is not None else None
        self._late_announced, self._late_logged = False, None
        self.trades_today = ledger_count(self.mode, day) if self.use_ledger else 0
        self.realised_pips, self.halted, self.rejects = 0.0, False, 0

    def _floor(self, ts) -> pd.Timestamp:
        return pd.Timestamp(ts).floor("5min")

    def flatten(self, why: str) -> None:
        pos = self.broker.position()
        if pos is None:
            return
        if self.orders:
            fill = self.broker.close(pos["ticket"])
            journal.event("flatten", why=why, price=fill["price"])
        else:
            journal.event("would_flatten", why=why)

    def _protect(self, pos, bars) -> None:
        """Ratchet the broker-side stop: to entry once the trade has seen +be_at_R of favourable excursion, then trail_atr ATR behind the best
        price after +trail_at_R. Never loosened, once per closed bar (what a mid-bar modify can actually do). Dry runs only log the move.

        shortcut: the original stop distance is held in memory, so a runner restarted mid-trade stops ratcheting
        (the stop already set at the broker stays). Persist pending if restarts while holding become common."""
        if bars.empty or self._protected_bar == bars.index[-1]:
            return
        if not self._risk0 or self._entry_t is None:
            if not self._no_risk_logged:
                self._no_risk_logged = True
                journal.event("no_stop_management", reason="no in-memory entry risk (runner restarted mid-trade); the broker-side stop stands")
            return
        self._protected_bar = bars.index[-1]
        side, entry, risk = pos["side"], pos["price"], self._risk0
        seg = bars[bars.index >= self._floor(self._entry_t)]
        if seg.empty:
            return
        best = float(seg.high.max()) if side > 0 else float(seg.low.min())
        prog = side * (best - entry) / risk
        sl = float(pos.get("sl") or 0.0)
        want = sl
        if self.limits.be_at_R and prog >= self.limits.be_at_R:
            want = entry
        if self.limits.trail_at_R and self.limits.trail_atr and prog >= self.limits.trail_at_R and self.sig.atr:
            want = max(want, best - side * self.limits.trail_atr * self.sig.atr) if side > 0 else min(want, best + self.limits.trail_atr * self.sig.atr)
        want = max(want, sl) if side > 0 else min(want, sl)          # ratchet only: the stop never gives room back
        if abs(want - sl) < 1e-9:
            return
        if not self.orders:
            journal.event("would_move_stop", frm=sl, to=want, prog_R=round(prog, 2))
            return
        try:
            self.broker.modify_stop(pos["ticket"], want)
            journal.event("stop_moved", ticket=pos["ticket"], frm=sl, to=round(want, 5), prog_R=round(prog, 2),
                          why="breakeven" if abs(want - entry) < 1e-9 else "trail")
        except Exception as e:                                        # a refused modify must never kill a runner holding a position
            journal.event("stop_move_failed", error=repr(e)[:200], to=round(want, 5), prog_R=round(prog, 2))

    # ------------------------------------------------------------------ one tick of the loop
    def step(self, now: pd.Timestamp) -> str:
        """Call at (or shortly after) every 5-minute boundary. Returns a short status string for logs/tests."""
        day = now.date()
        if self.day != day:
            self._new_day(day, now)
        if dt.date.weekday(day) >= 5:
            return "weekend"
        rs, re_, te, cutoff = self.intraday.windows(self.sess, day)
        force_bar = te - BAR                                  # backtest's time-exit bar: flat at its OPEN
        bars = self.broker.closed_bars()
        new = bars if self.sig.last_ts is None else bars[bars.index > self.sig.last_ts]
        for ts, r in new.iterrows():                          # keep rolling stats current, including outside the window
            self.sig.push(ts, r.open, r.high, r.low, r.close)

        self._sample_spread(bars, now, re_, te)
        if kill_switch_on():
            self.flatten("kill_switch")
            self.halted = True
            return "kill_switch"
        held = self.broker.position() if self.limits.hold_to_exit else None
        if held is not None:
            self._protect(held, bars)                         # breakeven and trail keep working outside the session too
            if now >= force_bar or now < re_:
                return "holding"                              # no time-based flat: this trade ends on its stop or its target
        if now >= force_bar:
            self.flatten("session_end")
            return "session_end"
        if now < re_:
            return "before_window"
        if self.day_ok is None:                               # same sanity check as run_day: enough range bars today
            n_rng = ((bars.index >= rs) & (bars.index < re_)).sum()
            self.day_ok = n_rng >= 0.6 * (re_ - rs) / BAR
            if not self.day_ok:
                journal.event("skip_day", reason="too few range bars", n=int(n_rng))
        if not self.day_ok or self.halted:
            return "day_skipped"

        pos = self.broker.position()
        ex = self.broker.last_exit()
        if pos is None and ex is not None and ex["time"] >= rs:
            self.last_exit_bar = max(self.last_exit_bar or pd.Timestamp.min, self._floor(ex["time"]))
        if pos is not None or bars.empty:
            if pos is not None and self.decider is not None and self._managed_bar != bars.index[-1]:
                self._managed_bar = bars.index[-1]             # one Opus look per closed bar while in a position
                if self.decider.manage(bars, self.broker.quote(), now, pos, self._info(re_, cutoff, te, self.limits)) == "CLOSE":
                    self.flatten("opus_close")
            return "in_position" if pos is not None else "no_bars"

        last = bars.index[-1]                                  # the bar that just closed
        if last + BAR > now + pd.Timedelta(seconds=1):         # clock says it has not closed yet
            return "waiting"
        if not (re_ <= last < cutoff):                         # backtest: i in [range end, last_entry)
            return "outside_entry_window"
        if self.trades_today >= self.cap:
            s = self.sig.evaluate()                            # keep the evidence: what the cap prevented
            if s is not None and self._cap_logged != last:
                self._cap_logged = last
                journal.event("skipped_cap", bar=last, side=s.side, z=s.z, trades_today=self.trades_today, cap=self.cap)
            return "max_trades"
        if self.realised_pips <= -self.limits.daily_loss_pips:
            self.halted = True
            journal.event("halt", reason="daily loss cap", pips=self.realised_pips)
            return "loss_cap"
        if not self.limits.allow_late_start and is_late_start(self.first_start, re_):
            s = self.sig.evaluate()                            # keep the evidence: what a runner on time would have faced
            if not self._late_announced:
                self._late_announced = True
                journal.event("late_start", first_step=self.first_start, cutoff=re_ + BAR + MAX_LATENCY, mode=self.mode,
                              note="the runner's day began after the first eligible signal bar; entries are disabled for today, signals are only logged")
                pre = self._pre_start_signal(bars, re_, last)   # a signal that fired BEFORE this runner existed is the miss that made the day late (E1)
                if pre is not None:
                    journal.event("late_start_signal", bar=pre[0], side=pre[1].side, z=pre[1].z, pre_start=True, mode=self.mode)
            if s is not None and self._late_logged != last:
                self._late_logged = last
                journal.event("late_start_signal", bar=last, side=s.side, z=s.z, mode=self.mode)
            return "late_start"
        if self.last_exit_bar is not None and last <= self.last_exit_bar:
            return "bar_before_exit"                           # backtest resumes scanning at the bar AFTER the exit bar
        if self.decider is not None:
            q = self.broker.quote()
            pip = self.intraday.PIP.get(self.s["pair"], 1e-4)
            if (q["ask"] - q["bid"]) / pip > self.limits.max_spread_pips:        # no point paying for an Opus call that the spread gate would refuse
                journal.event("skip_spread", bar=last, spread_pips=round((q["ask"] - q["bid"]) / pip, 3), max=self.limits.max_spread_pips)
                return "no_signal"
            s = self.decider.entry(bars, q, now, self._info(re_, cutoff, te, self.limits))
            if s is None:
                return "no_signal"
            self._enter(s, last, now)                           # Opus's call takes a while, so the z-fade latency rule does not apply; _enter checks price drift
            return "entered"
        s = self.sig.evaluate()
        if s is None:
            return "no_signal"
        age = now - (last + BAR)
        if age > MAX_LATENCY:
            journal.event("missed_signal", bar=last, age_s=age.total_seconds(), side=s.side, mode=self.mode)
            return "missed"
        self._enter(s, last, now)
        return "entered"

    @staticmethod
    def _info(re_, cutoff, te, limits: Limits | None = None) -> dict:
        lim = limits or Limits()
        return dict(window_open=re_, cutoff=cutoff, flat_at=te - BAR, hold_to_exit=lim.hold_to_exit,
                    be_at_R=lim.be_at_R, trail_at_R=lim.trail_at_R, trail_atr=lim.trail_atr, min_rr=lim.min_rr)

    def _pre_start_signal(self, bars, re_, last):
        """(bar, Signal) for the earliest entry-window bar BEFORE `last` that the frozen signal fired on, or None. Replays a fresh ZFadeLive over the
        bars the broker returned, exactly as shadow.replay does; read-only (touches neither the engine's own signal state nor the ledger)."""
        sig = ZFadeLive(self.s["params"])
        for ts, r in bars.iterrows():
            if ts >= last:
                break
            sig.push(ts, r.open, r.high, r.low, r.close)
            if ts >= re_:
                s = sig.evaluate()
                if s is not None:
                    return ts, s
        return None

    def _sample_spread(self, bars, now, window_open, te) -> None:
        """One live-spread sample per bar from the entry-window open (not from the runner's first step: the 02:00 start would otherwise add pre-open
        samples to the pre-registered cost median, E3/E12) until the session end: the London cost evidence the review needs."""
        if bars.empty or not (window_open <= now < te) or self._sampled_bar == bars.index[-1]:
            return
        self._sampled_bar = bars.index[-1]
        q = self.broker.quote()
        pip = self.intraday.PIP.get(self.s["pair"], 1e-4)
        model = self.spread_model(now.hour) if self.spread_model else float("nan")
        journal.event("spread", bar=bars.index[-1], hour=int(now.hour), pips=round((q["ask"] - q["bid"]) / pip, 3), model=model)

    def _release_rejected(self, e: OrderRejected, s, signal_bar) -> None:
        """The server answered and nothing is open: the attempt did not happen, so the day's slot is given back (logged), up to limits.max_rejects."""
        self.trades_today -= 1
        if self.use_ledger:
            ledger_release(self.mode, self.day)
        self.rejects += 1
        journal.event("order_rejected", bar=signal_bar, side=s.side, retcode=e.retcode, comment=e.comment, rejects=self.rejects, released=True)
        if self.rejects >= self.limits.max_rejects:
            self.halted = True
            journal.event("halt", reason="order rejections", n=self.rejects)

    def _enter(self, s, signal_bar, now) -> None:
        q = self.broker.quote()
        pip = self.intraday.PIP.get(self.s["pair"], 1e-4)
        spread_live = (q["ask"] - q["bid"]) / pip
        stop_dist, tp_dist = s.stop_dist, None
        opus = hasattr(s, "stop_price")
        if opus:                                               # Opus gave absolute levels: re-derive both distances from the FRESH quote
            px = q["ask"] if s.side > 0 else q["bid"]
            if abs(px - s.ref_price) / pip > MAX_DRIFT_PIPS:
                journal.event("skip_drift", bar=signal_bar, side=s.side, seen=s.ref_price, now=px, max_pips=MAX_DRIFT_PIPS)
                return
            stop_dist, tp_dist = (px - s.stop_price) * s.side, (s.tp_price - px) * s.side
            if stop_dist <= 0 or tp_dist <= 0:
                journal.event("skip_levels", bar=signal_bar, side=s.side, px=px, stop=s.stop_price, tp=s.tp_price)
                return
            if self.limits.min_rr and tp_dist < self.limits.min_rr * stop_dist:
                journal.event("skip_rr", bar=signal_bar, side=s.side, rr=round(tp_dist / stop_dist, 2), min=self.limits.min_rr)
                return
        risk_pips = stop_dist / pip
        if not (self.limits.stop_min_pips <= risk_pips <= self.limits.stop_max_pips):
            journal.event("skip_stop_band", bar=signal_bar, side=s.side, risk_pips=round(risk_pips, 2),
                          lo=self.limits.stop_min_pips, hi=self.limits.stop_max_pips)
            return
        if spread_live > self.limits.max_spread_pips:
            journal.event("skip_spread", bar=signal_bar, side=s.side, spread_pips=round(spread_live, 3), max=self.limits.max_spread_pips)
            return
        if not self.orders:
            self._risk0, self._entry_t, self._protected_bar = stop_dist, q["time"], None
            journal.event("would_enter", side=s.side, bar=signal_bar, z=s.z, stop_dist=stop_dist, tp_dist=tp_dist, note=getattr(s, "note", None), bid=q["bid"], ask=q["ask"],
                          risk_pips=round(risk_pips, 2), spread_pips=round(spread_live, 3))
            self.trades_today += 1
            if self.use_ledger:
                ledger_add(self.mode, self.day)
            return
        self.trades_today += 1
        if self.use_ledger:
            ledger_add(self.mode, self.day)                    # recorded BEFORE the order: an attempt counts even if it errors
        fill = None
        for attempt in range(1, ORDER_TRIES + 1):
            try:
                fill = self.broker.open(s.side, stop_dist, self.limits.volume, tp_dist) if opus else self.broker.open(s.side, stop_dist, self.limits.volume)
                break
            except OrderRejected as e:
                if not self.broker.nothing_exposed():          # a position or order may exist: never release, fail loudly
                    raise
                if e.retcode in TRANSIENT_RETCODES and attempt < ORDER_TRIES:
                    journal.event("order_retry", bar=signal_bar, side=s.side, retcode=e.retcode, comment=e.comment, attempt=attempt)
                    time.sleep(RETRY_PAUSE_S)
                    continue
                self._release_rejected(e, s, signal_bar)
                return
        model = self.spread_model(signal_bar.hour) if self.spread_model and not opus else float("nan")   # the bar-open slippage model belongs to the z-fade backtest
        # backtest assumption: long fills at bar-open bid + modelled spread, short at bar-open bid
        expected = fill["ref_open_bid"] + (model * pip if s.side > 0 and model == model else 0.0)
        slip = s.side * (fill["price"] - expected) / pip if model == model else float("nan")
        self.pending = dict(day=self.day, side=s.side, signal_bar=signal_bar, entry_t=fill["time"], entry=fill["price"],
                            stop_dist=stop_dist, tp_dist=tp_dist, note=getattr(s, "note", None), volume=self.limits.volume, bid_at_entry=fill["bid"], ask_at_entry=fill["ask"],
                            risk_pips=risk_pips, risk_usd=self.limits.volume * 100000 * stop_dist / fill["price"],
                            planned_rr=round(tp_dist / stop_dist, 2) if tp_dist else "n/a (no target)", cost_model_pips=(model + self.intraday.MEASURED_MARKUP_PIPS) if model == model else float("nan"),
                            ref_open_bid=fill["ref_open_bid"], spread_pips_live=spread_live, spread_pips_model=model, slip_pips=slip,
                            latency_s=(fill["time"] - (signal_bar + BAR)).total_seconds(), dry_run=self.dry_flag)
        self._risk0, self._entry_t, self._protected_bar = stop_dist, fill["time"], None
        journal.event("entered", **{k: v for k, v in self.pending.items() if k != "day"})

    def record_exit(self, exit_t, exit_price, reason) -> None:
        """Called by the runner when the broker reports the position closed; writes the fills.csv row."""
        if self.pending is None:
            return
        p = self.pending
        pip = self.intraday.PIP.get(self.s["pair"], 1e-4)
        pips = p["side"] * (exit_price - p["entry"]) / pip
        p.update(exit_t=exit_t, exit=exit_price, reason=reason, pips=pips, R=pips / p["risk_pips"] if p.get("risk_pips") else float("nan"),
                 cost_pips=p["spread_pips_live"] + (p["slip_pips"] if p["slip_pips"] == p["slip_pips"] else 0.0))
        self._excursions(p, pip)
        self.realised_pips += pips
        journal.append_fill(p, config.FILLS_OPUS, journal.FILL_FIELDS_OPUS) if self.decider is not None else journal.append_fill(p)
        journal.event("exited", side=p["side"], entry=p["entry"], price=exit_price, why=reason, pips=round(pips, 2), R=round(p["R"], 3), exit_t=str(exit_t),
                      result="win" if pips > 0 else "loss" if pips < 0 else "flat", cost_pips=round(p["cost_pips"], 3), risk_pips=p.get("risk_pips"),
                      planned_rr=p.get("planned_rr"), mfe_R=_round(p.get("mfe_R"), 3), mae_R=_round(p.get("mae_R"), 3), volume=p.get("volume"))  # the black box reads this exit line
        self.pending = None
        self._risk0, self._entry_t, self._no_risk_logged = None, None, False
        self._fire_learning(p)

    def _fire_learning(self, p: dict) -> None:
        """The trade is over, win or lose: start the learning cycle NOW, not on the next clock slot.

        Reinforcement has to follow the trade it is about. The improver used to run at a fixed 08:40, but hold-to-exit
        keeps positions open past the session, so the day's only trade routinely closed hours AFTER its own analysis
        window and waited for the next hourly slot (or 16:00) to be looked at. Scoring the day late is the same bug as
        scoring it never: by the time the lesson lands the next session has already been decided on the old prior.

        The trigger file is the contract: it records the exit that earned the run, and it is what lets the improver
        skip its "wait for te-close or 16:00" guard. The detached spawn is only an optimisation on top of it - if the
        spawn fails, the file is still there and the hourly cron picks the day up exactly as before, so a failure here
        can never lose a day. Nothing in this method may raise: an exit must complete even if the learning cycle
        cannot start.
        """
        try:
            d = config.TE_HOME / "cron"
            d.mkdir(parents=True, exist_ok=True)
            day = str(p.get("day") or pd.Timestamp(p["exit_t"]).date())
            (d / f"exit-{day}.trigger").write_text(
                json.dumps({"day": day, "exit_t": str(p.get("exit_t")), "reason": p.get("reason"),
                            "R": p.get("R"), "pips": p.get("pips"), "dry_run": bool(self.dry_flag)}) + "\n")
            journal.event("learning_triggered", day=day, reason=p.get("reason"), R=p.get("R"))
            if self.dry_flag:            # a dry run writes the trigger for the tests/report but must not deploy code
                return
            plug = os.environ.get("TE_PLUGIN", str(Path.home() / "trading-executor-plugin"))
            script = Path(plug) / "cron" / "te-improve.sh"
            if not script.exists():
                journal.event("telemetry_error", error=f"learning trigger: {script} missing")
                return
            log = config.TE_HOME / "cron" / "improve-spawn.log"
            with open(log, "ab") as fh:  # detached: the runner never waits for Claude and survives its failures
                subprocess.Popen(["setsid", "bash", str(script)], cwd=plug, stdin=subprocess.DEVNULL,
                                 stdout=fh, stderr=fh, start_new_session=True,
                                 env={**os.environ, "TE_DAY": day, "TE_TRIGGER": "exit"})
        except Exception as e:                                 # a failed learning start must never break an exit
            journal.event("telemetry_error", error=f"learning trigger: {e!r}")

    def _excursions(self, p: dict, pip: float) -> None:
        """MFE/MAE in R from closed bid bars between entry and exit (approximate: ignores the spread on shorts)."""
        try:
            b = self.broker.closed_bars()
            seg = b[(b.index >= self._floor(p["entry_t"])) & (b.index <= pd.Timestamp(p["exit_t"]))]
            if seg.empty or not p.get("risk_pips"):
                return
            risk = p["risk_pips"] * pip
            hi, lo, e = float(seg.high.max()), float(seg.low.min()), p["entry"]
            fav, adv = ((hi - e), (e - lo)) if p["side"] > 0 else ((e - lo), (hi - e))
            p["mfe_R"], p["mae_R"] = max(fav, 0.0) / risk, max(adv, 0.0) / risk
        except Exception as e:                                  # telemetry must never break an exit
            journal.event("telemetry_error", error=repr(e))
