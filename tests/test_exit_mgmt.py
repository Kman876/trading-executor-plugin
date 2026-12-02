"""Exit management (2026-11-17): hold-to-exit, breakeven at +1R, 3-ATR ratchet trail after +2R.

Rails under test (Limits.for_opus): an OPEN position is never flattened by the clock; the broker-side stop is ratcheted
to entry at +be_at_R and then trailed trail_atr ATR behind the best price after +trail_at_R, never loosened.
The ENTRY cutoff is untouched: no late entry is ever allowed by any of this.
"""
import _util
from _util import check, done
import numpy as np, pandas as pd
from executor import config, journal  # noqa: F401
from executor import opus_trader as ot
from executor.engine import Engine
from executor.risk import Limits
import test_parity as tp
import json

BAR = pd.Timedelta(minutes=5)
DAY = "2026-10-28"
ENTRY_T = pd.Timestamp(f"{DAY} 08:25:05")        # inside the London entry window
PRICE, SPREAD = 157.800, 0.014
ATR = 0.010                                       # flat-ish bars: true range 0.010 every bar, so the EWM ATR converges to 0.010


def flat_bars(end, px=PRICE, n=700):
    """Bars with a constant 1-pip range, so ATR is known exactly and no excursion happens on its own."""
    idx = pd.date_range(end - BAR * (n - 1), end, freq="5min")
    c = np.full(len(idx), px)
    return pd.DataFrame(dict(open=c, high=c + ATR / 2, low=c - ATR / 2, close=c), index=idx)


class Broker:
    """Fake broker that records every stop modification."""

    def __init__(self, price=PRICE):
        self.bars = flat_bars(ENTRY_T.floor("5min") - BAR, price)
        self.price, self.pos, self.exit, self.opens, self.closes, self.mods = price, None, None, [], [], []

    def closed_bars(self): return self.bars
    def quote(self): return dict(bid=self.price, ask=round(self.price + SPREAD, 3), time=pd.Timestamp(self.bars.index[-1]) + BAR)
    def position(self): return self.pos
    def last_exit(self): return self.exit
    def nothing_exposed(self): return self.pos is None

    def open(self, side, stop_dist, volume, tp_dist=None):
        q = self.quote(); px = q["ask"] if side > 0 else q["bid"]
        self.opens.append(dict(side=side, stop_dist=stop_dist, tp_dist=tp_dist))
        self.pos = dict(ticket=7, side=side, price=px, time=q["time"], sl=px - side * stop_dist, tp=px + side * tp_dist if tp_dist else 0.0)
        return dict(price=px, time=q["time"], ticket=7, bid=q["bid"], ask=q["ask"], ref_open_bid=self.price)

    def close(self, ticket):
        q = self.quote(); self.closes.append(ticket)
        self.exit = dict(time=q["time"], price=q["bid"], reason="time"); self.pos = None
        return dict(price=q["bid"], time=q["time"])

    def modify_stop(self, ticket, sl):
        self.mods.append(round(float(sl), 5)); self.pos["sl"] = float(sl)

    def add_bar(self, high=None, low=None, close=None):
        """Append one closed bar and move the live quote to its close."""
        nxt = self.bars.index[-1] + BAR
        c = close if close is not None else self.price
        self.bars.loc[nxt] = dict(open=self.price, high=high if high is not None else c + ATR / 2,
                                  low=low if low is not None else c - ATR / 2, close=c)
        self.price = c
        return nxt + BAR + pd.Timedelta(seconds=5)       # a 'now' a few seconds after that bar closed


class Decider:
    def __init__(self, sig): self.sig, self.manages = sig, 0
    def entry(self, bars, quote, now, info): return self.sig
    def manage(self, bars, quote, now, pos, info): self.manages += 1; return "HOLD"


def sig(side=1, risk=0.100, rr=2.5, ref=None):
    ref = ref if ref is not None else (round(PRICE + SPREAD, 3) if side > 0 else PRICE)   # a long fills on the ask, a short on the bid
    return ot.OpusSignal(side=side, stop_price=ref - side * risk, tp_price=ref + side * rr * risk, ref_price=ref, note="test")


def reset():
    config.EVENTS.write_text(""); config.LEDGER.unlink(missing_ok=True); config.STOP_FILE.unlink(missing_ok=True)
    config.FILLS_OPUS.unlink(missing_ok=True); config.FILLS_CSV.unlink(missing_ok=True)


def events(kind):
    return [json.loads(l) for l in config.EVENTS.read_text().splitlines() if l.strip() and json.loads(l)["kind"] == kind]


def eng(b, d, **lim):
    return Engine(tp.STRAT, b, limits=Limits(**{**Limits.for_opus().__dict__, **lim}), orders=True, dry_run_flag=False, decider=d)


def entered(side=1, risk=0.100, **lim):
    """A live long/short at a known 1R, with the engine stepped once so the position exists."""
    reset(); b = Broker(); d = Decider(sig(side, risk)); e = eng(b, d, **lim)
    st = e.step(ENTRY_T)
    assert b.opens, f"setup failed to enter: {st}"
    return b, e


# --- 1. the rails are what the 2026-11-17 sweep chose
L = Limits.for_opus()
check("for_opus: 2.0 R:R floor, hold to exit, breakeven 1.0R, trail 3 ATR after 2.0R",
      (L.min_rr, L.hold_to_exit, L.be_at_R, L.trail_at_R, L.trail_atr) == (2.0, True, 1.0, 2.0, 3.0), str(L))
import os
os.environ["TE_RR"] = "legacy"
Lg = Limits.for_opus()
del os.environ["TE_RR"]
check("TE_RR=legacy restores the old rails (1.5 floor, flat at the session end, no stop management)",
      (Lg.min_rr, Lg.hold_to_exit, Lg.be_at_R, Lg.trail_at_R) == (1.5, False, 0.0, 0.0), str(Lg))

# --- 2. breakeven: nothing moves below +1R, the stop goes to entry at +1R, and it never goes back
b, e = entered()
entry, risk = b.pos["price"], 0.100
now = b.add_bar(high=entry + 0.080, close=entry + 0.070)      # +0.80R: too early
e.step(now)
check("under +1.0R the stop is not touched", b.mods == [] and abs(b.pos["sl"] - (entry - risk)) < 1e-9, str(b.mods))
now = b.add_bar(high=entry + 0.101, close=entry + 0.090)      # +1.01R
e.step(now)
check("at +1.0R the stop moves to entry (breakeven)", len(b.mods) == 1 and abs(b.pos["sl"] - entry) < 1e-9, str(b.mods))
check("the move is journalled as a breakeven with the excursion in R",
      len(events("stop_moved")) == 1 and events("stop_moved")[0]["why"] == "breakeven" and events("stop_moved")[0]["prog_R"] >= 1.0, str(events("stop_moved")))
now = b.add_bar(high=entry + 0.102, close=entry + 0.010)      # price falls back: the stop must not follow it down
e.step(now)
check("ratchet only: a pullback never moves the stop back down", abs(b.pos["sl"] - entry) < 1e-9 and len(b.mods) == 1, str(b.mods))

# --- 3. trail: after +2R the stop sits trail_atr ATR behind the best price
b, e = entered()
entry = b.pos["price"]
now = b.add_bar(high=entry + 0.210, close=entry + 0.200)      # +2.1R
e.step(now)
want = (entry + 0.210) - 3.0 * e.sig.atr                      # the live ATR, which the wide bar itself widened
check("after +2.0R the stop trails 3 ATR behind the best HIGH, not behind the close",
      b.mods and abs(b.pos["sl"] - want) < 1e-9 and b.pos["sl"] > entry, f"sl={b.pos['sl']} want={want} mods={b.mods}")
check("the trail move is journalled as a trail", events("stop_moved")[-1]["why"] == "trail", str(events("stop_moved")[-1]))
prev = b.pos["sl"]
now = b.add_bar(high=entry + 0.215, close=entry + 0.212)       # a new best: the trail follows up
e.step(now)
check("a new best price ratchets the trail up", b.pos["sl"] > prev, f"{prev} -> {b.pos['sl']}")

# --- 3b. MFE/MAE ignore price after the exit (2026-12-02: a breakeven stop at 13:12 was logged as MAE 1.61R because the 13:10 bar crashed on past it)
for side in (1, -1):
    b, e = entered(side=side)
    entry, risk = b.pos["price"], e._risk0
    b.add_bar(high=entry + 0.030, low=entry - 0.030, close=entry)
    b.add_bar(high=entry + 0.300, low=entry - 0.300, close=entry)  # the exit happens inside this bar, then price runs on
    p = dict(e.pending, exit_t=b.bars.index[-1] + pd.Timedelta(seconds=162), exit=entry)
    e._excursions(p, 0.01)
    check(f"side {side}: the part of the exit bar after the exit is not counted",
          abs(p["mae_R"] - 0.030 / risk) < 0.02 and abs(p["mfe_R"] - 0.030 / risk) < 0.02, f"mae={p.get('mae_R')} mfe={p.get('mfe_R')}")
    p["exit"] = entry - side * risk                               # a real stop-out is still a full 1R MAE
    e._excursions(p, 0.01)
    check(f"side {side}: the exit price itself counts", abs(p["mae_R"] - 1.0) < 1e-6, f"mae={p.get('mae_R')}")
    p["exit_t"] = b.bars.index[0] - BAR                           # no full bar between entry and exit: the exit price alone decides
    e._excursions(p, 0.01)
    check(f"side {side}: an exit inside the entry bar still gets MFE/MAE", abs(p["mae_R"] - 1.0) < 1e-6 and p["mfe_R"] == 0.0, f"mae={p.get('mae_R')} mfe={p.get('mfe_R')}")

# --- 4. a SHORT trails the other way
b, e = entered(side=-1)
entry = b.pos["price"]
now = b.add_bar(low=entry - 0.260, close=entry - 0.250)       # past +2R on a 0.100 stop
e.step(now)
want = (entry - 0.260) + 3.0 * e.sig.atr
check("short: the stop trails 3 ATR above the best LOW and sits below entry",
      b.mods and abs(b.pos["sl"] - want) < 1e-3 and b.pos["sl"] < entry, f"sl={b.pos['sl']} want={want}")

# --- 5. hold to exit: the session flat never closes the position, and the entry cutoff is still enforced
b, e = entered()
st = e.step(pd.Timestamp(f"{DAY} 12:55:05"))                  # the old force-flat bar
check("the session-end bar does not close a held position", st == "holding" and b.closes == [], st)
st = e.step(pd.Timestamp(f"{DAY} 23:30:05"))                  # hours past the session, same day
check("hours after the session the position is still held, nothing is closed", st == "holding" and b.closes == [], st)
st = e.step(pd.Timestamp("2026-10-29 03:00:05"))              # next morning, before the window opens
check("the next morning before the window the position is still held", st == "holding" and b.closes == [], st)

# --- 6. with the legacy rails the old behaviour is intact
b, e = entered(hold_to_exit=False, be_at_R=0.0, trail_at_R=0.0)
st = e.step(pd.Timestamp(f"{DAY} 12:55:05"))
check("legacy: the session-end bar still flattens", st == "session_end" and b.closes == [7], st)

# --- 7. the entry cutoff is untouched: a flat engine never enters late, hold-to-exit or not
reset(); b = Broker(); d = Decider(sig(1)); e = eng(b, d)
b.bars = flat_bars(pd.Timestamp(f"{DAY} 12:30"))               # bars run past the 12:00 cutoff, nothing open
st = e.step(pd.Timestamp(f"{DAY} 12:35:05"))
check("no entry after the 12:00 cutoff even with hold-to-exit on", st == "outside_entry_window" and not b.opens, st)

# --- 8. a runner restarted mid-trade stops ratcheting but says so and leaves the broker stop alone
b, e = entered()
entry, sl0 = b.pos["price"], b.pos["sl"]
e._risk0, e._entry_t = None, None                              # what a fresh process looks like
now = b.add_bar(high=entry + 0.300, close=entry + 0.290)
e.step(now)
check("restarted mid-trade: no stop is moved and the reason is journalled",
      b.mods == [] and abs(b.pos["sl"] - sl0) < 1e-9 and len(events("no_stop_management")) == 1, str(b.mods))

# --- 9. a refused modify never kills a runner that is holding a position
b, e = entered()
entry = b.pos["price"]
b.modify_stop = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("invalid stops"))
now = b.add_bar(high=entry + 0.110, close=entry + 0.100)
st = e.step(now)
check("a broker that refuses the modify is logged, not raised", st in ("in_position", "holding") and len(events("stop_move_failed")) == 1, st)

done()
