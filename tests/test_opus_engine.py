"""G2: the Engine with Opus deciding. Fake broker + fake/real-decider-with-fake-ask. Every rail must hold no matter what Opus says."""
import json
import subprocess
import _util
from _util import check, done
import numpy as np, pandas as pd
from executor import config, journal, opus_trader as ot
from executor.engine import Engine
from executor.risk import Limits
import test_parity as tp
_util.fresh_home()

BAR = pd.Timedelta(minutes=5)
NOW = pd.Timestamp("2026-10-28 08:25:05")               # bars closed through the 08:20 bar
PRICE = 157.800
SPREAD = 0.014

def make_bars(end):
    idx = pd.date_range(end - BAR * 699, end, freq="5min")
    c = PRICE + np.cumsum(np.random.default_rng(1).normal(0, 0.005, len(idx))); c = c - c[-1] + PRICE
    return pd.DataFrame(dict(open=np.r_[c[0], c[:-1]], high=c + 0.01, low=c - 0.01, close=c), index=idx)

class FakeBroker:
    def __init__(self, end=NOW.floor("5min") - BAR, spread=SPREAD, price=PRICE):
        self.bars = make_bars(end); self.spread = spread; self.price = price
        self.opens, self.closes, self.pos, self.exit = [], [], None, None
    def closed_bars(self): return self.bars
    def quote(self): return dict(bid=self.price, ask=round(self.price + self.spread, 3), time=NOW)
    def position(self): return self.pos
    def last_exit(self): return self.exit
    def nothing_exposed(self): return self.pos is None
    def open(self, side, stop_dist, volume, tp_dist=None):
        q = self.quote(); px = q["ask"] if side > 0 else q["bid"]
        self.opens.append(dict(side=side, stop_dist=stop_dist, tp_dist=tp_dist, volume=volume))
        self.pos = dict(ticket=5, side=side, price=px, time=NOW, sl=px - side * stop_dist, tp=px + side * tp_dist if tp_dist else 0.0)
        return dict(price=px, time=NOW, ticket=5, bid=q["bid"], ask=q["ask"], ref_open_bid=self.price)
    def close(self, ticket):
        q = self.quote(); self.closes.append(ticket); self.exit = dict(time=NOW, price=q["bid"], reason="time"); self.pos = None
        return dict(price=q["bid"], time=NOW)

class Scripted:
    """Stands in for OpusDecider: returns what the test says and counts the calls."""
    def __init__(self, sig=None, manage="HOLD"): self.sig, self.mg, self.entries, self.manages = sig, manage, 0, 0
    def entry(self, bars, quote, now, info): self.entries += 1; return self.sig
    def manage(self, bars, quote, now, pos, info): self.manages += 1; return self.mg

def sig(side=1, stop=None, tp=None, ref=None):
    ref = ref if ref is not None else (PRICE + SPREAD if side > 0 else PRICE)
    stop = stop if stop is not None else ref - side * 0.14
    tp = tp if tp is not None else ref + side * 0.30
    return ot.OpusSignal(side=side, stop_price=stop, tp_price=tp, ref_price=ref, note="test")

def events(kind):
    return [json.loads(l) for l in config.EVENTS.read_text().splitlines() if l.strip() and json.loads(l)["kind"] == kind] if config.EVENTS.exists() else []
def reset():
    config.EVENTS.write_text(""); config.LEDGER.unlink(missing_ok=True); config.STOP_FILE.unlink(missing_ok=True)
    config.FILLS_OPUS.unlink(missing_ok=True); config.FILLS_CSV.unlink(missing_ok=True)
def eng(b, d, orders=True, **lim):
    return Engine(tp.STRAT, b, limits=Limits.for_opus() if not lim else Limits(**{**Limits.for_opus().__dict__, **lim}), orders=orders, dry_run_flag=not orders, decider=d)

# --- 1. a valid Opus BUY becomes one real order with Opus's levels, measured from the FRESH fill price
reset(); b = FakeBroker(); d = Scripted(sig(1)); e = eng(b, d)
st = e.step(NOW)
o = b.opens[0] if b.opens else {}
check("valid BUY: one order, volume 0.01, stop and tp distances from the fill", st == "entered" and len(b.opens) == 1 and o["volume"] == 0.01 and abs(o["stop_dist"] - 0.14) < 1e-9 and abs(o["tp_dist"] - 0.30) < 1e-9, str(o))
check("mode is opus-orders and the ledger holds 1 for that mode", e.mode == "opus-orders" and json.loads(config.LEDGER.read_text()) == {"opus-orders:2026-10-28": 1})
ev = events("entered")[0]
check("entered event carries tp, planned R:R and Opus's note", abs(ev["tp_dist"] - 0.30) < 1e-9 and abs(ev["planned_rr"] - 2.14) < 0.01 and ev["note"] == "test", str(ev))

# --- 2. one trade a day, even after a restart and even if Opus keeps asking
b.pos = None; d.entries = 0
st = e.step(NOW + BAR)
check("same day, second step: capped, Opus is not even called", st == "max_trades" and d.entries == 0 and len(b.opens) == 1, f"{st} calls={d.entries}")
e2 = eng(b, Scripted(sig(1))); st = e2.step(NOW + BAR)
check("a restarted engine (new process state) is still capped by the durable ledger", st == "max_trades" and len(b.opens) == 1, st)

# --- 3. refusals: no order, and the day's slot is NOT used up
def refused(name, signal, kind, **brokerkw):
    reset(); bb = FakeBroker(**brokerkw); dd = Scripted(signal); ee = eng(bb, dd); ee.step(NOW)
    check(name, not bb.opens and ee.trades_today == 0 and (not kind or len(events(kind)) == 1), f"opens={bb.opens} events={[x['kind'] for x in json.loads('[' + ','.join(open(config.EVENTS).read().splitlines()) + ']')] if config.EVENTS.stat().st_size else []}")
refused("stop under 5 pips -> skip_stop_band", sig(1, stop=PRICE + SPREAD - 0.03), "skip_stop_band")
refused("stop over 40 pips -> skip_stop_band", sig(1, stop=PRICE + SPREAD - 0.50, tp=PRICE + 2.0), "skip_stop_band")
refused("R:R 1.0 -> skip_rr", sig(1, tp=PRICE + SPREAD + 0.14), "skip_rr")
refused("Opus's price 5 pips stale -> skip_drift", sig(1, ref=PRICE + SPREAD - 0.05, stop=PRICE - 0.15, tp=PRICE + 0.4), "skip_drift")
refused("stop already beyond price (BUY stop above ask) -> skip_levels", sig(1, stop=PRICE + SPREAD + 0.02, tp=PRICE + 0.5), "skip_levels")
reset(); b = FakeBroker(spread=0.030); d = Scripted(sig(1)); e = eng(b, d); st = e.step(NOW)
check("spread 3 pips: skip_spread logged and Opus is not called", st == "no_signal" and d.entries == 0 and not b.opens and len(events("skip_spread")) == 1, st)
refused("SELL with a wrong-side stop is refused too", sig(-1, stop=PRICE - 0.15, tp=PRICE - 0.5), "skip_levels")

# --- 4. window and state gates
reset(); b = FakeBroker(end=pd.Timestamp("2026-10-28 12:05") - BAR); d = Scripted(sig(1)); e = eng(b, d)
st = e.step(pd.Timestamp("2026-10-28 12:05:05"))
check("after the entry cutoff Opus is not asked and nothing is bought", st == "outside_entry_window" and d.entries == 0 and not b.opens, st)
reset(); b = FakeBroker(end=pd.Timestamp("2026-10-28 07:30") - BAR); d = Scripted(sig(1)); e = eng(b, d)
st = e.step(pd.Timestamp("2026-10-28 07:30:05"))
check("before the window opens Opus is not asked", st == "before_window" and d.entries == 0 and not b.opens, st)
reset(); config.STOP_FILE.write_text("x"); b = FakeBroker(); d = Scripted(sig(1)); e = eng(b, d); st = e.step(NOW)
check("kill switch: no Opus call, no order", st == "kill_switch" and d.entries == 0 and not b.opens, st)
reset(); b = FakeBroker(end=pd.Timestamp("2026-10-28 12:55") - BAR); b.pos = dict(ticket=5, side=1, price=157.8, time=NOW, sl=157.6, tp=158.1)
d = Scripted(sig(1), manage="HOLD"); e = eng(b, d, hold_to_exit=False); st = e.step(pd.Timestamp("2026-10-28 12:55:05"))
check("legacy rails (TE_RR=legacy): the force-flat bar closes the position even if Opus would HOLD, without asking", st == "session_end" and b.closes == [5] and d.manages == 0, st)
reset(); b = FakeBroker(end=pd.Timestamp("2026-10-28 12:55") - BAR); b.pos = dict(ticket=5, side=1, price=157.8, time=NOW, sl=157.6, tp=158.1)
d = Scripted(sig(1), manage="HOLD"); e = eng(b, d); st = e.step(pd.Timestamp("2026-10-28 12:55:05"))
check("hold-to-exit: the force-flat bar does NOT close the position; the broker-side stop and tp end it", st == "holding" and b.closes == [] and d.manages == 0, st)

# --- 5. in a position: one look per closed bar, CLOSE flattens, HOLD does not
reset(); b = FakeBroker(); b.pos = dict(ticket=5, side=1, price=157.8, time=NOW, sl=157.6, tp=158.1); d = Scripted(sig(1), manage="HOLD"); e = eng(b, d)
st = e.step(NOW); e.step(NOW + pd.Timedelta(seconds=30))
check("in position: asked once for this closed bar, HOLD leaves it open, no new entry", st == "in_position" and d.manages == 1 and not b.closes and d.entries == 0, f"manages={d.manages}")
d.mg = "CLOSE"; b.bars = make_bars(NOW.floor("5min")); e.step(NOW + BAR)
check("CLOSE flattens through the broker", b.closes == [5] and b.pos is None and len(events("flatten")) == 1, str(b.closes))

# --- 6. dry mode never sends an order
reset(); b = FakeBroker(); d = Scripted(sig(1)); e = eng(b, d, orders=False); e.step(NOW)
check("orders=False: would_enter logged, broker.open never called", not b.opens and len(events("would_enter")) == 1 and e.mode == "opus-dry")

# --- 7. the REAL OpusDecider with a fake `ask`: crashes/timeouts/garbage mean no trade and no engine crash
def run_real(ask):
    reset(); config.DECISIONS.unlink(missing_ok=True); bb = FakeBroker(); ee = eng(bb, ot.OpusDecider(ask=ask, chart=False)); return bb, ee, ee.step(NOW)
def boom(p, cwd): raise subprocess.TimeoutExpired("claude", 170)
bb, ee, st = run_real(boom)
check("claude call times out: status no_signal, no order, opus_error logged, ledger untouched", st == "no_signal" and not bb.opens and len(events("opus_error")) == 1 and ee.trades_today == 0, st)
bb, ee, st = run_real(lambda p, cwd: "I would buy here, looks good")
check("unparseable reply: no order, error recorded in opus_decisions.jsonl", st == "no_signal" and not bb.opens and "error" in json.loads(config.DECISIONS.read_text().splitlines()[-1]))
config.ARMED.unlink(missing_ok=True)
bb, ee, st = run_real(lambda p, cwd: 'analysis\n{"action":"BUY","level":157.74,"stop":157.66,"tp":158.20,"reason":"swept and reclaimed"}')
rec = json.loads(config.DECISIONS.read_text().splitlines()[-1])
check("good reply through the real decider ARMS the setup (no order at market): decision logged with levels and reason, ledger untouched",
      not bb.opens and ee.trades_today == 0 and config.ARMED.exists() and rec["action"] == "BUY" and rec["stop"] == 157.66 and rec["level"] == 157.74 and rec["reason"] == "swept and reclaimed", str(rec)[:200])
config.ARMED.unlink(missing_ok=True)
seen = []
def spy(p, cwd): seen.append(p); return '{"action":"WAIT","reason":"x"}'
run_real(spy); run_real(spy)
check("the prompt is built from market data only (no file paths to secrets, no login)", all("password" not in p.lower() and "login" not in p.lower() for p in seen) and len(seen) == 2)

# --- 8. fills: an Opus exit is written to fills-opus.csv with its note, never to the z-fade fills.csv
reset(); b = FakeBroker(); d = Scripted(sig(1)); e = eng(b, d); e.step(NOW)
b.pos = None; b.exit = dict(time=NOW + BAR, price=158.10, reason="target")
import executor.runner as runner
runner.once(e, NOW + BAR)
f = pd.read_csv(config.FILLS_OPUS)
check("exit writes fills-opus.csv (R, planned_rr, note) and leaves fills.csv alone", len(f) == 1 and f.reason[0] == "target" and f.note[0] == "test" and f.planned_rr[0] > 2 and not config.FILLS_CSV.exists(), str(f.to_dict("records")))

# --- 8. the real 2026-10-28 08:40 BUY (blind replay): bid 157.757 / ask 157.771, stop 157.648, tp 157.990 must pass every rail; a fill 1.5 pips worse must not
reset(); b = FakeBroker(price=157.757); d = Scripted(sig(1, stop=157.648, tp=157.990, ref=157.771)); e = eng(b, d); st = e.step(NOW)
o = b.opens[0] if b.opens else {}
check("10-28 replay BUY at its original R:R 1.78 is now REFUSED by the 2.0 floor (OpusDecider pushes tp to CONFIRM_RR before the engine sees it)",
      not b.opens and len(events("skip_rr")) == 1 and abs(events("skip_rr")[0]["rr"] - 1.78) < 0.01, str(events("skip_rr")))
reset(); b = FakeBroker(price=157.757); d = Scripted(sig(1, stop=157.648, tp=158.0785, ref=157.771)); e = eng(b, d); st = e.step(NOW)
o = b.opens[0] if b.opens else {}
check("the same 10-28 BUY with a 2.5R target passes: 12.3-pip stop, R:R 2.5 measured from the fill",
      st == "entered" and abs(o["stop_dist"] - 0.123) < 1e-9 and abs(events("entered")[0]["planned_rr"] - 2.5) < 0.01, str(o))
refused("same BUY but the ask slipped to 157.792 (R:R 1.99) -> skip_rr, the day's slot is kept", sig(1, stop=157.648, tp=158.0785, ref=157.771), "skip_rr", price=157.778)
done()
