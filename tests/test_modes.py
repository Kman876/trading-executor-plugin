"""Two modes, one owner per day (2026-11-03): M1 z-fade reversion and M2 momentum continuation must never both act."""
import json
import numpy as np
import pandas as pd
import _util
from _util import check, done
from executor import config, modes, opus_trader as ot

P = dict(n=24, k=1.5, er_max=1.0, er_n=24, stop=3.0, tgt=False, max_trades=2)
WIN = pd.Timestamp("2026-10-29 08:00")
DAY = "2026-10-29"
INFO = dict(window_open=WIN, cutoff=pd.Timestamp("2026-10-29 12:00"), flat_at=pd.Timestamp("2026-10-29 12:55"))


def bars(step, upto="2026-10-29 09:55"):
    """Flat 157.00 overnight, then from 08:00 a steady `step` per bar (a grind when step is large). o/h/l hug the close."""
    idx = pd.date_range("2026-10-28 00:00", upto, freq="5min")
    c = np.full(len(idx), 157.0)
    i0 = idx.get_loc(WIN)
    for k in range(i0, len(idx)):
        c[k] = 157.0 + step * (k - i0 + 1)
    o = np.concatenate(([157.0], c[:-1]))
    return pd.DataFrame(dict(open=o, high=np.maximum(o, c) + 0.003, low=np.minimum(o, c) - 0.003, close=c), index=idx)


asks = []
def ask(p, cwd):
    asks.append(p)
    return 'x\n{"action":"WAIT","reason":"no sweep"}'
def fresh():
    for f in (config.ARMED, config.DECISIONS, config.MODE_OWNER):
        f.unlink(missing_ok=True)
    asks.clear()
    return modes.ModeDecider(params=P, ask=ask, chart=False)
def at(b):
    t = b.index[-1]
    return t + pd.Timedelta(minutes=5), dict(bid=b.close.iloc[-1], ask=round(b.close.iloc[-1] + 0.014, 3), time=t + pd.Timedelta(minutes=5))

UP, DN, FLAT = bars(0.012), bars(-0.012), bars(0.0005)
ev = modes.m2_event(UP, WIN, 0.01)
check("a 24-bar grind of ~29 pips with no pullback is a momentum event, side long", ev and ev["event"] and ev["side"] == 1 and ev["net_pips"] >= 25 and ev["adverse_pips"] <= 5, str(ev))
check("a flat morning is not an event", not modes.m2_event(FLAT, WIN, 0.01)["event"])
check("the M1 z-fade ER cap is tightened below the frozen inert 1.0", fresh().params["er_max"] == 0.5 and P["er_max"] == 1.0)

d = fresh(); now, q = at(UP)
s = d.entry(UP, q, now, INFO)
check("M1 neutral + event at the 10:00 decision bar: M2 enters LONG with the move, Opus is NOT asked", s is not None and s.side == 1 and not asks, str(s))
want_stop = round(float(UP.tail(12).low.min()) - 0.01, 3)
check("M2 stop = lowest low of the last 12 closed bars minus 1 pip; target parked far away", abs(s.stop_price - want_stop) < 1e-9 and s.tp_price > s.ref_price + 5 * (s.ref_price - s.stop_price), f"{s.stop_price} vs {want_stop}")
check("the day is owned by M2", modes.owner(DAY) == modes.M2)
nxt = bars(0.012, "2026-10-29 10:00"); now2, q2 = at(nxt)
check("later the same day M1 is OFF: no Opus call, no second M2 attempt", d.entry(nxt, q2, now2, INFO) is None and not asks and not config.ARMED.exists())
check("M1 cannot claim a day M2 owns; M2 can re-claim its own day", not modes.claim(DAY, modes.M1, "x") and modes.claim(DAY, modes.M2, "again"))

d = fresh(); nowd, qd = at(DN)
s = d.entry(DN, qd, nowd, INFO)
check("a down-grind gives M2 SHORT, stop above the 12-bar high", s is not None and s.side == -1 and s.stop_price > float(DN.tail(12).high.max()), str(s))

d = fresh(); ot._save_armed(dict(bar=str(UP.index[-2]), side=-1, level=157.3, stop=157.5, tp=157.0, reason="z-fade armed earlier", tol=0.01, ext=157.4))
now, q = at(UP); s = d.entry(UP, q, now, INFO)
check("M1 already armed at 10:00: M2 does NOT start, the day belongs to M1", modes.owner(DAY) == modes.M1 and (s is None or s.side == -1))

d = fresh(); now, q = at(FLAT)
d.entry(FLAT, q, now, INFO)
check("no event at the decision bar: M2 stays out, M1 path runs", modes.owner(DAY) != modes.M2)

d = fresh(); early = bars(0.012, "2026-10-29 09:50"); now, q = at(early)
check("before the decision bar the momentum check never runs (no peeking at a half-formed move)", d.entry(early, q, now, INFO) is None and modes.owner(DAY) != modes.M2)
late = bars(0.012, "2026-10-29 10:00"); d = fresh(); now, q = at(late)
d.entry(late, q, now, INFO)
check("a missed decision bar is not retried later: M2 never starts after 10:00", modes.owner(DAY) != modes.M2)
d = fresh(); modes.claim(DAY, modes.M1, "z-fade setup armed or entered")      # M1 armed earlier, the retest failed, the arm was cancelled
now, q = at(UP); s = d.entry(UP, q, now, INFO)
check("M1 armed then cancelled before 10:00 (no armed setup, no trade): M1 is neutral, M2 claims the day and enters long", s is not None and s.side == 1 and modes.owner(DAY) == modes.M2, str(s))

# --- through the real Engine: the rails still bind M2 (stop band, spread, R:R floor, 1 trade/day ledger) and M1 is silent afterwards
from executor.engine import Engine
from executor.risk import Limits
import test_parity as tp
class FB:
    def __init__(self, b): self.b, self.opens, self.pos = b, [], None
    def closed_bars(self): return self.b
    def quote(self): px = float(self.b.close.iloc[-1]); return dict(bid=px, ask=round(px + 0.014, 3), time=self.b.index[-1] + pd.Timedelta(minutes=5))
    def position(self): return self.pos
    def last_exit(self): return None
    def nothing_exposed(self): return self.pos is None
    def open(self, side, stop_dist, volume, tp_dist=None):
        q = self.quote(); px = q["ask"] if side > 0 else q["bid"]
        self.opens.append(dict(side=side, stop_dist=stop_dist, tp_dist=tp_dist)); self.pos = dict(ticket=1, side=side, price=px)
        return dict(price=px, time=q["time"], ticket=1, bid=q["bid"], ask=q["ask"], ref_open_bid=q["bid"])
config.EVENTS.write_text(""); config.LEDGER.unlink(missing_ok=True); config.DAY_START.unlink(missing_ok=True)
d = fresh(); fb = FB(UP)
e = Engine(tp.STRAT, fb, limits=Limits.for_opus(), orders=True, dry_run_flag=False, decider=d)
st = e.step(UP.index[-1] + pd.Timedelta(minutes=5, seconds=5))
check("Engine: the M2 signal becomes exactly one order, long, with a stop and a far target", st == "entered" and len(fb.opens) == 1 and fb.opens[0]["side"] == 1 and fb.opens[0]["tp_dist"] > 5 * fb.opens[0]["stop_dist"], f"{st} {fb.opens}")
check("Engine: the day ledger counts it, so even a second M2/M1 attempt is blocked by the 1-trade cap", e.trades_today == 1 and e.cap == 1)
done()
