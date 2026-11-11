"""G4/G5: kill switch, force-flat at 12:55 London, max trades/day, loss cap, dry-run never sends orders.
G9: R/risk guardrails (1 trade/day durable ledger, spread gate, stop band, skip logging, per-trade R telemetry)."""
import datetime as dt
import _util
from _util import check, done
import pandas as pd
from executor import config, sim, journal
from executor.engine import Engine
from executor.risk import Limits
import json
import test_parity as tp

OPEN = Limits().unrestricted()          # parity-style limits: guardrails off

intraday = config.research_import()
bars = tp.synthetic()
D = intraday.build_D("USDJPY", bars, {h: 1.0 for h in range(24)}, "synthetic")
days = sorted({d for d in bars.index.date if dt.date.weekday(d) < 5})[3:]
base = pd.DataFrame(sim.replay(D, tp.STRAT, days).log)
first = pd.Timestamp(base.entry_t.iloc[0])
day0 = first.date()
rs, re_, te, cutoff = intraday.windows("london", day0)

def drive(eng, s, until_ts):
    """Step bar by bar for day0 up to and including the bar opening at until_ts."""
    idx = D["bars"].index
    st = None
    for j in range(idx.searchsorted(re_) + 1, idx.searchsorted(until_ts) + 1):
        s.set_bar(j); s.gap_check()
        st = eng.step(idx[j] + pd.Timedelta(seconds=1)); s.intrabar()
    return st

# --- force flat: position still open at the last bar is closed at that bar's open
s = sim.SimBroker(D["bars"], D["spread"], D["pip"]); eng = Engine(tp.STRAT, s, orders=True, limits=OPEN, use_ledger=False)
drive(eng, s, re_ + pd.Timedelta(minutes=5))
s.pos = dict(ticket=9, side=1, price=150.0, time=re_, stop=0.0)             # park a never-stopping position
st = drive(eng, s, te - pd.Timedelta(minutes=5))
check("force-flat closes at the 12:55-London bar", s.pos is None and st == "session_end", f"status={st} reason={(s.log[-1]['reason'] if s.log else None)}")
check("force-flat exit time is te-5min", bool(s.log) and pd.Timestamp(s.log[-1]["exit_t"]) == te - pd.Timedelta(minutes=5))

# --- kill switch flattens and halts
s = sim.SimBroker(D["bars"], D["spread"], D["pip"]); eng = Engine(tp.STRAT, s, orders=True, limits=OPEN, use_ledger=False)
drive(eng, s, re_ + pd.Timedelta(minutes=10))
s.pos = dict(ticket=9, side=1, price=150.0, time=re_, stop=0.0)
config.STOP_FILE.write_text("x")
idx = D["bars"].index; j = idx.searchsorted(re_ + pd.Timedelta(minutes=15))
s.set_bar(j); st = eng.step(idx[j] + pd.Timedelta(seconds=1))
check("kill switch flattens an open position", s.pos is None and st == "kill_switch", f"status={st}")
check("kill switch blocks new entries for the day", eng.step(idx[j + 1] + pd.Timedelta(seconds=1)) == "kill_switch")
config.STOP_FILE.unlink()

# --- max trades per day (override params to 1)
one = dict(tp.STRAT, params=dict(tp.P, max_trades=1))
t1 = pd.DataFrame(sim.replay(D, one, days).log)
per_day = t1.groupby(pd.to_datetime(t1.entry_t).dt.date).size()
check("max_trades=1 never produces 2 entries in a day", per_day.max() == 1 and len(t1) < len(base), f"{len(t1)} vs {len(base)} trades")

# --- daily loss cap halts before the entry
s = sim.SimBroker(D["bars"], D["spread"], D["pip"]); eng = Engine(tp.STRAT, s, orders=True, limits=Limits(daily_loss_pips=10, stop_min_pips=0, stop_max_pips=1e9, max_spread_pips=1e9), use_ledger=False)
eng._new_day(day0); eng.realised_pips = -11.0
drive(eng, s, first + pd.Timedelta(minutes=5))
check("loss cap blocks the entry that the backtest takes", len(s.log) == 0 and s.pos is None and eng.halted)

# --- dry-run default: a broker that explodes on open/close is never touched
class Boom(sim.SimBroker):
    def open(self, *a, **k): raise AssertionError("open called in dry-run")
    def close(self, *a, **k): raise AssertionError("close called in dry-run")
s = Boom(D["bars"], D["spread"], D["pip"]); eng = Engine(tp.STRAT, s, orders=False, limits=OPEN, use_ledger=False)
try:
    drive(eng, s, te - pd.Timedelta(minutes=5)); ok = eng.trades_today >= 1
except AssertionError as e:
    ok = False
check("dry-run (orders=False) never sends orders but still sees the signal", ok, f"would-enter count {eng.trades_today}")

# --- latency guard: stale signal is logged as missed, not traded
s = sim.SimBroker(D["bars"], D["spread"], D["pip"]); eng = Engine(tp.STRAT, s, orders=True, limits=OPEN, use_ledger=False)
drive(eng, s, first - pd.Timedelta(minutes=5))
s.set_bar(idx.searchsorted(first)); st = eng.step(first + pd.Timedelta(seconds=120))
check("signal acted on 2 minutes late is missed, not traded", st == "missed" and s.pos is None, f"status={st}")

# ======================= G9: guardrails =======================
def events(kind):
    return [json.loads(l) for l in config.EVENTS.read_text().splitlines() if l.strip() and json.loads(l)["kind"] == kind] if config.EVENTS.exists() else []
def reset():
    config.EVENTS.write_text(""); config.LEDGER.unlink(missing_ok=True)
NOBAND = dict(stop_min_pips=0.0, stop_max_pips=1e9)                   # isolate one guardrail at a time

# 1 trade/day: the default cap equals the max_trades=1 variant of the backtest, trade for trade
reset()
cap1 = pd.DataFrame(sim.replay(D, tp.STRAT, days, limits=Limits(max_spread_pips=1e9, **NOBAND)).log)
check("default cap = 1 trade/day (strategy max_trades=2 is lowered, not raised)",
      len(cap1) == len(t1) and cap1.groupby(pd.to_datetime(cap1.entry_t).dt.date).size().max() == 1, f"{len(cap1)} vs max_trades=1 variant {len(t1)}")
check("a cap above the strategy's own max_trades does not add trades",
      len(pd.DataFrame(sim.replay(D, tp.STRAT, days, limits=Limits(max_trades_per_day=5, max_spread_pips=1e9, **NOBAND)).log)) == len(base))

reset()
sim.replay(D, tp.STRAT, days, limits=Limits(max_spread_pips=1e9, **NOBAND))
check("signals blocked by the cap are logged as skipped_cap", len(events("skipped_cap")) >= 1, f"{len(events('skipped_cap'))} bar-signals logged (2nd-trade entries the cap removed: {len(base) - len(t1)})")

# durable ledger: a restarted process on the same day cannot take a second trade
reset()
L1 = Limits(max_spread_pips=1e9, **NOBAND)
s = sim.SimBroker(D["bars"], D["spread"], D["pip"]); e1 = Engine(tp.STRAT, s, orders=True, limits=L1, dry_run_flag=False)
drive(e1, s, first + pd.Timedelta(minutes=5))
n_first = len(events("entered"))
check("first trade of the day is taken and written to the ledger", n_first == 1 and json.loads(config.LEDGER.read_text()).get(f"orders:{day0}") == 1, str(config.LEDGER.read_text()))
s.pos = None; s.exit = None                                              # position gone (closed/stopped)
e2 = Engine(tp.STRAT, s, orders=True, limits=L1, dry_run_flag=False)     # "restart": fresh process, empty memory
drive(e2, s, te - pd.Timedelta(minutes=10))
check("restart on the same day cannot place a second trade", len(events("entered")) == 1 and e2.trades_today == 1 and s.pos is None, f"entries={len(events('entered'))}")
check("dry and orders ledgers are separate", ledger_count_ok := (json.loads(config.LEDGER.read_text()).get(f"dry:{day0}") is None))

# spread gate: a wide quote skips the entry and logs it; the same day trades normally at a normal spread
reset()
Dw = intraday.build_D("USDJPY", bars, {h: 2.0 for h in range(24)}, "synthetic")
s = sim.SimBroker(Dw["bars"], Dw["spread"], Dw["pip"]); e = Engine(tp.STRAT, s, orders=True, limits=Limits(**NOBAND), use_ledger=False)
drive(e, s, first + pd.Timedelta(minutes=5))
check("spread above the limit blocks the entry", s.pos is None and len(events("skip_spread")) >= 1 and len(events("entered")) == 0, f"skips={len(events('skip_spread'))}")
check("a skipped entry does not consume the day's trade", e.trades_today == 0)
check("spread skip event carries spread and limit", all({"spread_pips", "max"} <= set(x) for x in events("skip_spread")))

# stop-size band
reset()
s = sim.SimBroker(D["bars"], D["spread"], D["pip"]); e = Engine(tp.STRAT, s, orders=True, limits=Limits(max_spread_pips=1e9, stop_min_pips=1e6, stop_max_pips=1e9), use_ledger=False)
drive(e, s, first + pd.Timedelta(minutes=5))
check("stop distance outside the band blocks the entry", s.pos is None and len(events("skip_stop_band")) >= 1)
reset()
s = sim.SimBroker(D["bars"], D["spread"], D["pip"]); e = Engine(tp.STRAT, s, orders=True, limits=Limits(max_spread_pips=1e9, stop_min_pips=0.0, stop_max_pips=1e-6), use_ledger=False)
drive(e, s, first + pd.Timedelta(minutes=5))
check("stop wider than the max blocks the entry", s.pos is None and len(events("skip_stop_band")) >= 1)

# spread telemetry during the window
reset()
s = sim.SimBroker(D["bars"], D["spread"], D["pip"]); e = Engine(tp.STRAT, s, orders=True, limits=OPEN, use_ledger=False, spread_model=lambda h: 0.5)
drive(e, s, re_ + pd.Timedelta(minutes=30))
sp = events("spread")
check("a live-spread sample is logged once per bar in the window", len(sp) >= 5 and len({x["bar"] for x in sp}) == len(sp), f"{len(sp)} samples")
check("spread samples carry pips, hour and model", all({"pips", "hour", "model"} <= set(x) for x in sp))

# per-trade R telemetry in fills.csv
reset(); config.FILLS_CSV.unlink(missing_ok=True)
s = sim.SimBroker(D["bars"], D["spread"], D["pip"]); e = Engine(tp.STRAT, s, orders=True, limits=OPEN, use_ledger=False, spread_model=lambda h: 1.0)
drive(e, s, first + pd.Timedelta(minutes=5))
pos = s.position(); fill_ok = pos is not None and e.pending is not None
if fill_ok:
    ex = s.close(pos["ticket"]); e.record_exit(ex["time"], ex["price"], "time")
row = pd.read_csv(config.FILLS_CSV).iloc[0] if config.FILLS_CSV.exists() else None
check("fills.csv row has R, risk, planned R:R, MFE/MAE and cost fields", row is not None and all(k in row.index for k in ("risk_pips", "risk_usd", "planned_rr", "R", "mfe_R", "mae_R", "cost_pips", "cost_model_pips")))
if row is not None:
    check("realised R = pips / risk_pips", abs(row.R - row.pips / row.risk_pips) < 1e-6, f"R={row.R:.3f} pips={row.pips:.2f} risk={row.risk_pips:.2f}")
    check("planned R:R is recorded as not applicable (no target)", str(row.planned_rr).startswith("n/a"))
    check("MFE >= 0 and MAE >= 0", row.mfe_R >= 0 and row.mae_R >= 0)

# ======================= order rejection handling =======================
# 2026-10-26: the server rejected the first real order (10027). The attempt was already counted, so the day's only slot was gone and the runner died.
from types import SimpleNamespace as NS
from executor.broker import OrderRejected
import executor.engine as engine_mod
engine_mod.RETRY_PAUSE_S = 0.0
class Rej(sim.SimBroker):
    """open() fails following a script: an exception instance is raised, None means 'really open'. ghost=True leaves a position behind first."""
    def __init__(self, *a, script=(), ghost=False, **k):
        super().__init__(*a, **k); self.script = list(script); self.opens = 0; self.ghost = ghost
    def open(self, side, stop_dist, volume):
        self.opens += 1
        x = self.script.pop(0) if self.script else None
        if x is not None:
            if self.ghost: self.pos = dict(ticket=9, side=side, price=150.0, time=re_, stop=0.0)
            raise x
        return super().open(side, stop_dist, volume)
def ledger_n(): return json.loads(config.LEDGER.read_text()).get(f"orders:{day0}", 0) if config.LEDGER.exists() else 0
def fresh(script=(), ghost=False, limits=None):
    reset(); s = Rej(D["bars"], D["spread"], D["pip"], script=script, ghost=ghost)
    return s, Engine(tp.STRAT, s, orders=True, limits=limits or Limits(max_spread_pips=1e9, **NOBAND), dry_run_flag=False)

s, e = fresh([OrderRejected(10027, "AutoTrading disabled by client")])
try:
    drive(e, s, first); crashed = False
except Exception as ex:
    crashed = True
rj = events("order_rejected")
check("definitive rejection (10027, nothing filled) does not crash the engine", not crashed)
check("...releases the day's slot: ledger and trades_today back to 0", ledger_n() == 0 and e.trades_today == 0 and s.pos is None, f"ledger={ledger_n()} trades={e.trades_today}")
check("...and logs order_rejected with retcode and released=True", len(rj) == 1 and rj[0]["retcode"] == 10027 and rj[0]["released"] is True, str(rj))
check("...counts the rejection", e.rejects == 1)

for i in range(2):                                                   # two more rejections on the same day
    s.script = [OrderRejected(10027, "AutoTrading disabled by client")]
    e._enter(NS(side=1, stop_dist=0.2, z=2.0), first, first + pd.Timedelta(seconds=3))
check("third rejection of the day halts the engine (no hammering the server)", e.rejects == 3 and e.halted and len(events("halt")) == 1 and ledger_n() == 0)

s, e = fresh([OrderRejected(10004, "Requote"), OrderRejected(10020, "Price changed"), None])
drive(e, s, first + pd.Timedelta(minutes=5))
check("transient rejections (requote, price changed) are retried on the same bar and then fill", s.opens == 3 and s.pos is not None and len(events("order_retry")) == 2 and len(events("entered")) == 1, f"opens={s.opens}")
check("...a retried order still counts exactly once in the ledger", ledger_n() == 1 and e.trades_today == 1 and e.rejects == 0, f"ledger={ledger_n()}")

s, e = fresh([OrderRejected(10027, "AutoTrading disabled by client")])
drive(e, s, first + pd.Timedelta(minutes=5))
check("a rejected first attempt does not lose the day: the next bar's signal still trades, once", len(events("order_rejected")) == 1 and len(events("entered")) == 1 and ledger_n() == 1 and s.pos is not None, f"rej={len(events('order_rejected'))} entered={len(events('entered'))} ledger={ledger_n()}")

s, e = fresh([OrderRejected(10004, "Requote")] * 3)
drive(e, s, first)
check("retries are capped (3 tries), then the attempt is released, not crashed", s.opens == 3 and s.pos is None and ledger_n() == 0 and e.rejects == 1, f"opens={s.opens} ledger={ledger_n()}")

s, e = fresh([RuntimeError("order_send failed: None")])
try:
    drive(e, s, first + pd.Timedelta(minutes=5)); raised = False
except RuntimeError:
    raised = True
check("an UNANSWERED order (no server reply, may have filled) still crashes loudly and keeps the slot", raised and ledger_n() == 1 and e.trades_today == 1, f"ledger={ledger_n()}")

s, e = fresh([OrderRejected(10006, "Rejected")], ghost=True)
try:
    drive(e, s, first + pd.Timedelta(minutes=5)); raised = False
except OrderRejected:
    raised = True
check("a rejection while a position exists is never released (exposure unknown)", raised and ledger_n() == 1, f"ledger={ledger_n()}")

reset()
s = sim.SimBroker(D["bars"], D["spread"], D["pip"]); e = Engine(tp.STRAT, s, orders=True, limits=Limits(max_spread_pips=1e9, **NOBAND), dry_run_flag=False)
drive(e, s, first + pd.Timedelta(minutes=5))
check("regression: a normal fill is unchanged (1 entry, ledger 1, no rejection events)", len(events("entered")) == 1 and ledger_n() == 1 and not events("order_rejected") and e.rejects == 0)

# ---- G13: a runner whose day started AFTER the first eligible signal bar must not enter (it logs the signals instead); restarts do not count as late
from executor.engine import is_late_start, BAR as EBAR, MAX_LATENCY as EMAXLAT
ld = next(d for d in days if (lambda b: len(b) and pd.Timestamp(b.iloc[0].entry_t) - intraday.windows("london", d)[1] >= pd.Timedelta(minutes=60))(base[pd.to_datetime(base.entry_t).dt.date == d]))
lrs, lre, lte, lcut = intraday.windows("london", ld)
lent = pd.Timestamp(base[pd.to_datetime(base.entry_t).dt.date == ld].iloc[0].entry_t)         # the on-time entry bar of that day (>= 1 h after the window opens)
LIM = Limits(max_spread_pips=1e9, **NOBAND)
def drive_from(eng, s, start_ts, until_ts):
    idx = D["bars"].index; st = None
    for j in range(idx.searchsorted(start_ts), idx.searchsorted(until_ts) + 1):
        s.set_bar(j); s.gap_check(); st = eng.step(idx[j] + pd.Timedelta(seconds=1)); s.intrabar()
    return st
def g13_reset():
    reset(); config.DAY_START.unlink(missing_ok=True)
def g13_engine(limits=LIM, ledger=False):
    s = sim.SimBroker(D["bars"], D["spread"], D["pip"])
    return s, Engine(tp.STRAT, s, orders=True, limits=limits, dry_run_flag=False, use_ledger=ledger)

check("G13 setup: found a day whose first entry is >= 1 h after the window opens", lent - lre >= pd.Timedelta(minutes=60), str(lent - lre))
g13_reset(); s, e = g13_engine(); st = drive_from(e, s, lre + EBAR, lent)
check("control: a runner on time (first step 5 min after the window opens) takes that day's entry", len(events("entered")) == 1 and not events("late_start"), f"status={st}")
g13_reset(); s, e = g13_engine(); st = drive_from(e, s, lre + pd.Timedelta(minutes=30), lent + pd.Timedelta(minutes=5))
check("late start (first step 30 min into the window): no order is sent and the ledger is untouched", s.pos is None and not events("entered") and e.trades_today == 0 and not s.log, f"status={st}")
check("late start: ONE late_start event naming the first step and the cutoff, signals logged as late_start_signal", len(events("late_start")) == 1 and len(events("late_start_signal")) >= 1 and "first_step" in events("late_start")[0] and "cutoff" in events("late_start")[0], str(events("late_start")))
check("late start: the engine reports the status late_start", st == "late_start")
g13_reset(); s, e = g13_engine(Limits(max_spread_pips=1e9, allow_late_start=True, **NOBAND)); st = drive_from(e, s, lre + pd.Timedelta(minutes=30), lent + pd.Timedelta(minutes=5))
check("explicit human override (allow_late_start=True) lets a late runner trade", len(events("entered")) == 1 and not events("late_start"), f"status={st}")
cut = lre + EBAR + EMAXLAT
check("boundary: first step at the cutoff (window open + 5 min + 45 s) is on time, 1 s later is late, no start time is trusted",
      not is_late_start(cut, lre) and is_late_start(cut + pd.Timedelta(seconds=1), lre) and not is_late_start(None, lre))
# a restart must not turn an on-time day into a late one (the first start of the day is persisted with the ledger)
g13_reset(); s, e = g13_engine(ledger=True); e.step(lre + EBAR + pd.Timedelta(seconds=1))                 # runner 1: on time, then it "crashes"
s2, e2 = g13_engine(ledger=True); st2 = drive_from(e2, s2, lre + pd.Timedelta(minutes=30), lent + pd.Timedelta(minutes=5))
check("restart: a second runner stepping at 08:30 after an on-time first start of the day is NOT late and trades", len(events("entered")) == 1 and not events("late_start"), f"status={st2}")
g13_reset(); s, e = g13_engine(ledger=True); e.step(lre + pd.Timedelta(minutes=30))                          # runner 1 starts late and "crashes"
s2, e2 = g13_engine(ledger=True); st2 = drive_from(e2, s2, lre + pd.Timedelta(minutes=45), lent + pd.Timedelta(minutes=5))
check("restart: a late day stays late after a restart (the first start is remembered, a later restart cannot launder it)", not events("entered") and st2 == "late_start", f"status={st2}")
# ---- review fixes (2026-10-27): a miss BEFORE the late runner existed is counted; events carry the mode; the cost sample starts at the window open
g13_reset(); s, e = g13_engine(); drive_from(e, s, lent + pd.Timedelta(minutes=10), lent + pd.Timedelta(minutes=10))        # first step AFTER the day's first signal bar
pre = [x for x in events("late_start_signal") if x.get("pre_start")]
check("late start after the signal: the signal that fired BEFORE the runner existed is logged once as late_start_signal (pre_start) so the miss is counted",
      len(events("late_start")) == 1 and len(pre) == 1 and pd.Timestamp(pre[0]["bar"]) < lent and pre[0]["side"] in (-1, 1), str(events("late_start_signal")))
check("late-start events carry the mode (orders here), so a dry-run runner can be told apart in the review",
      events("late_start")[0].get("mode") == "orders" and pre[0].get("mode") == "orders")
g13_reset(); s = sim.SimBroker(D["bars"], D["spread"], D["pip"]); e = Engine(tp.STRAT, s, orders=True, limits=LIM, dry_run_flag=True, use_ledger=False)
drive_from(e, s, lent + pd.Timedelta(minutes=10), lent + pd.Timedelta(minutes=10))
check("a dry-run runner's late-start events say mode=dry", events("late_start") and all(x.get("mode") == "dry" for x in events("late_start") + events("late_start_signal")))
g13_reset(); s, e = g13_engine(); drive_from(e, s, lre + EBAR, lre + EBAR)
check("control: an on-time runner logs no pre_start signal", not [x for x in events("late_start_signal") if x.get("pre_start")])
g13_reset(); s, e = g13_engine(); st_pre = drive_from(e, s, lre - pd.Timedelta(minutes=40), lre - pd.Timedelta(minutes=10))
check("spread samples are NOT taken before the entry window opens (an early 02:00 runner must not move the pre-registered cost median)", st_pre == "before_window" and not events("spread"), f"status={st_pre} {events('spread')}")
g13_reset(); s, e = g13_engine(); drive_from(e, s, lre + EBAR, lre + EBAR)
check("spread samples ARE taken from the window open", len(events("spread")) == 1)
# the "ledger untouched" claim, checked with the REAL ledger on (use_ledger=True) by comparing the file bytes before and after a whole late day
g13_reset(); led_before = config.LEDGER.read_bytes() if config.LEDGER.exists() else None
s, e = g13_engine(ledger=True); drive_from(e, s, lre + pd.Timedelta(minutes=30), lent + pd.Timedelta(minutes=30))
led_after = config.LEDGER.read_bytes() if config.LEDGER.exists() else None
check("late day with the real ledger on: the ledger file is byte-for-byte unchanged and no order was sent", led_before == led_after and not s.log and not events("entered"), f"{led_before!r} -> {led_after!r}")
g13_reset(); s, e = g13_engine(ledger=True); drive_from(e, s, lre + EBAR, lent)
check("control for the ledger check: an ON-TIME day with the real ledger on does write the ledger (so the byte comparison above can detect a write)", config.LEDGER.exists() and b"orders:" in config.LEDGER.read_bytes())
g13_reset()
done()
