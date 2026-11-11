"""Broker wrapper against a fake MetaTrader5 module (the real one is only reachable on the PS4)."""
import time
from types import SimpleNamespace as NS
import _util
from _util import check, done
import numpy as np, pandas as pd
from executor.broker import Mt5Broker, DryBroker, utcnow, MAGIC

OFF = 7200   # fake broker server is UTC+2
class Fake:
    TIMEFRAME_M5 = 5; ORDER_TYPE_BUY = 0; ORDER_TYPE_SELL = 1; TRADE_ACTION_DEAL = 1; TRADE_ACTION_SLTP = 2
    ORDER_TIME_GTC = 0; ORDER_FILLING_FOK = 0; ORDER_FILLING_IOC = 1; TRADE_RETCODE_DONE = 10009
    POSITION_TYPE_BUY = 0; DEAL_ENTRY_OUT = 1; DEAL_REASON_SL = 4
    def __init__(s, slip=0.0, stops=0):
        s.sent = []; s.pos = []; s.slip = slip; s.deals = []; s.stops = stops
    def initialize(s): return True
    def last_error(s): return (0, "ok")
    def symbol_select(s, sym, on): return True
    def symbol_info(s, sym): return NS(digits=3, filling_mode=2, point=0.001, trade_stops_level=s.stops, trade_freeze_level=0, trade_mode=s.sym_mode)
    def symbol_info_tick(s, sym): return NS(time=int(time.time()) + OFF - s.tick_age, bid=150.000, ask=150.012)
    def account_info(s): return NS(_asdict=lambda: dict(trade_mode=0, server="Broker-Demo", login=123, trade_allowed=True, balance=10000.0, margin_free=10000.0, currency="USD"))
    def copy_rates_from_pos(s, sym, tf, pos, n):
        now = int(utcnow().timestamp()); cur = now - now % 300
        t = np.arange(cur - 300 * (n - 1), cur + 1, 300) if n > 1 else np.array([cur])
        r = np.zeros(len(t), dtype=[("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"), ("close", "f8")])
        r["time"] = t + OFF; r["open"] = 150.0; r["high"] = 150.1; r["low"] = 149.9; r["close"] = 150.0
        return r
    def positions_get(s, **k): return [p for p in s.pos if k.get("ticket") in (None, p.ticket)]
    def order_send(s, req):
        s.sent.append(req)
        if req["action"] == s.TRADE_ACTION_DEAL and "position" not in req:
            price = req["price"] + s.slip * (1 if req["type"] == 0 else -1)
            s.pos.append(NS(ticket=11, magic=MAGIC, type=req["type"], price_open=price, time=int(time.time()) + OFF, volume=req["volume"], sl=req["sl"]))
            return NS(retcode=10009, price=price, order=11, comment="")
        if req["action"] == s.TRADE_ACTION_SLTP:
            s.pos[0].sl = req["sl"]
        else:
            s.pos.clear()
        return NS(retcode=10009, price=req.get("price", 0), order=12, comment="")
    algo = True; check_ret = 0; connected = True; sym_mode = 4; pending = []; tick_age = 0; SYMBOL_TRADE_MODE_FULL = 4
    def terminal_info(s): return NS(trade_allowed=s.algo, connected=s.connected)
    def orders_get(s, **k): return s.pending
    def order_check(s, *a, **req):
        if a: return None   # real Wine build: "Unnamed arguments not allowed"
        return NS(retcode=s.check_ret, comment="fake")
    def history_deals_get(s, a, b):
        # mt5linux evals repr(args) on the Wine side, where `datetime` is not imported: only plain numbers survive
        if not (isinstance(a, int) and isinstance(b, int)):
            raise NameError("name 'datetime' is not defined")
        return s.deals

m = Fake(); b = Mt5Broker(m, "USDJPY"); b.start()
check("server offset detected (+2h)", b.offset == OFF, str(b.offset))
bars = b.closed_bars()
check("bars converted to UTC and forming bar dropped", len(bars) >= 690 and bars.index[-1] + pd.Timedelta(minutes=5) <= utcnow() + pd.Timedelta(seconds=2), str(bars.index[-1]))
check("account dict for the demo lock", b.account()["trade_mode"] == 0)
f = b.open(1, 0.30, 0.01)
req = m.sent[0]
check("long order: market buy at ask, sl = ask - stop_dist, magic set", req["price"] == 150.012 and abs(req["sl"] - 149.712) < 1e-9 and req["magic"] == MAGIC and req["volume"] == 0.01)
check("no SLTP modify when filled at the requested price", len(m.sent) == 1)
check("position visible", b.position()["side"] == 1)
b.close(f["ticket"])
check("close sends an opposite deal with position ticket", m.sent[-1]["type"] == 1 and m.sent[-1]["position"] == 11 and b.position() is None)
m2 = Fake(slip=0.004); b2 = Mt5Broker(m2, "USDJPY", offset_hours=2); b2.start()
f2 = b2.open(-1, 0.30, 0.01)
check("slipped fill: SL re-anchored to the real fill price", len(m2.sent) == 2 and abs(m2.sent[1]["sl"] - round(f2["price"] + 0.30, 3)) < 1e-9, f"fill {f2['price']} sl {m2.sent[-1].get('sl')}")
m3 = Fake(stops=400); b3 = Mt5Broker(m3, "USDJPY", offset_hours=2); b3.start()   # broker minimum stop = 400 points = 0.400
try:
    b3.open(1, 0.30, 0.01); refused = False
except RuntimeError as e:
    refused = "below the broker minimum" in str(e)
check("stop closer than the broker's stops level is refused before any order is sent", refused and m3.sent == [], str(m3.sent))
b3.open(1, 0.50, 0.01)
check("stop beyond the broker's stops level is sent", len(m3.sent) == 1)
try:
    Mt5Broker(Fake(), "USDJPY", offset_hours=3).start(); ok = False
except ConnectionError:
    ok = True
check("login-file offset that contradicts the server is refused", ok)
d = DryBroker(Fake(), "USDJPY"); d.start(); n0 = len(d.mt5.sent)
d.open(1, 0.3, 0.01); d.close(1)
check("DryBroker sends nothing to the server", len(d.mt5.sent) == n0)
from executor.broker import make_broker
check("make_broker without --orders is a DryBroker", type(make_broker(Fake(), "USDJPY", None, False)) is DryBroker)
check("make_broker with --orders is the real Mt5Broker", type(make_broker(Fake(), "USDJPY", None, True)) is Mt5Broker)
m4 = Fake(); b4 = Mt5Broker(m4, "USDJPY"); b4.start()
check("last_exit with no deals sends plain-int range (no datetime over the bridge)", b4.last_exit() is None)
m4.deals = [NS(magic=MAGIC, symbol="USDJPY", entry=m4.DEAL_ENTRY_OUT, time=int(time.time()) + OFF, price=149.7, reason=m4.DEAL_REASON_SL)]
check("preflight PASS when Algo Trading is on and the server accepts the order", b4.preflight(0.01)[0] == "PASS", str(b4.preflight(0.01)))
m4.algo = False
r = b4.preflight(0.01)
check("preflight FAIL when terminal Algo Trading is off (the 10027 case)", r[0] == "FAIL" and "Algo Trading is off" in r[1], str(r))
m4.algo = True; m4.check_ret = 10018
check("preflight WARN (not FAIL) when the market is closed", b4.preflight(0.01)[0] == "WARN")
m4.check_ret = 10019
check("preflight FAIL when the server rejects the order", b4.preflight(0.01)[0] == "FAIL")
m4.check_ret = 0
x = b4.last_exit()
check("last_exit returns the latest OUT deal, reason stop for SL", x is not None and x["reason"] == "stop" and x["price"] == 149.7, str(x))

# component health (the checks `te.py status` runs after the order preflight); forced to "FX open" so the test is the same on weekends
REAL_FX_OPEN = Mt5Broker.fx_market_expected_open
Mt5Broker.fx_market_expected_open = staticmethod(lambda now: True)
m5 = Fake(); b5 = Mt5Broker(m5, "USDJPY"); b5.start()
levels = lambda: [l for l, _ in b5.health()]
check("health: all PASS on a healthy terminal", levels().count("PASS") == len(levels()) and len(levels()) >= 8, str(b5.health()))
m5.connected = False
check("health: FAIL when the terminal lost the broker connection", "FAIL" in levels()); m5.connected = True
m5.pending = [NS(ticket=1)]
check("health: FAIL when a pending order exists", "FAIL" in levels()); m5.pending = []
m5.sym_mode = 0
check("health: FAIL when the symbol is not fully tradable", "FAIL" in levels()); m5.sym_mode = 4
m5.tick_age = 600
check("health: FAIL on a 10-minute-old tick while FX should be open", "FAIL" in levels()); m5.tick_age = 0
Mt5Broker.fx_market_expected_open = staticmethod(lambda now: False)
m5.tick_age = 600
check("health: stale tick is only WARN while FX is closed", "FAIL" not in levels() and "WARN" in levels()); m5.tick_age = 0
Mt5Broker.fx_market_expected_open = REAL_FX_OPEN
ts = pd.Timestamp
check("fx_market_expected_open: Sat closed, Wed open, Sun 21:00 closed, Sun 22:00 open, Fri 22:00 closed, Fri 21:00 open",
      not REAL_FX_OPEN(ts("2026-10-24 12:00")) and REAL_FX_OPEN(ts("2026-10-28 12:00")) and not REAL_FX_OPEN(ts("2026-10-25 21:00"))
      and REAL_FX_OPEN(ts("2026-10-25 22:00")) and not REAL_FX_OPEN(ts("2026-10-23 22:00")) and REAL_FX_OPEN(ts("2026-10-23 21:00")))

# order outcome classes: answered-and-refused vs unanswered
from executor.broker import OrderRejected, TRANSIENT_RETCODES
class RejMt5(Fake):
    ret = 10027; none = False
    def order_send(s, req): return None if s.none else NS(retcode=s.ret, price=0, order=0, comment="nope")
m6 = RejMt5(); b6 = Mt5Broker(m6, "USDJPY"); b6.start()
try:
    b6.open(1, 0.30, 0.01); got = None
except OrderRejected as e:
    got = e
check("a server answer with retcode != done raises OrderRejected carrying retcode and comment", got is not None and got.retcode == 10027 and got.comment == "nope", repr(got))
m6.none = True
try:
    b6.open(1, 0.30, 0.01); got = None
except OrderRejected:
    got = "wrong"
except RuntimeError as e:
    got = e
check("no answer at all raises a plain RuntimeError, NOT OrderRejected (outcome unknown)", isinstance(got, RuntimeError) and not isinstance(got, OrderRejected), repr(got))
check("requote/price-changed/off-quotes are transient; AutoTrading-off and invalid volume are not",
      {10004, 10020, 10021} <= TRANSIENT_RETCODES and not ({10027, 10014, 10019, 10018} & TRANSIENT_RETCODES))
m7 = Fake(); b7 = Mt5Broker(m7, "USDJPY"); b7.start()
check("nothing_exposed: True when flat with no pending orders", b7.nothing_exposed())
m7.pending = [NS(ticket=5)]
check("nothing_exposed: False with a pending order", not b7.nothing_exposed()); m7.pending = []
b7.open(1, 0.30, 0.01)
check("nothing_exposed: False with an open position", not b7.nothing_exposed())
old_mt5 = b7.mt5; fresh_m = Fake()
check("reconnect swaps in a fresh bridge object and redoes the start-up checks", b7.reconnect(lambda: fresh_m) and b7.mt5 is fresh_m)
def dead(): raise EOFError("tunnel down")
check("reconnect returns False (never raises) while the bridge is still down", b7.reconnect(dead) is False)
# reconnect_readonly: the quote logger's reconnect must not re-initialise or re-login the shared terminal
class Conn:
    closed = 0
    def close(s): Conn.closed += 1
class Tracked(Fake):
    def __init__(s): super().__init__(); s.calls = []; s._MetaTrader5__conn = Conn()
    def initialize(s): s.calls.append("initialize"); return True
    def login(s, *a, **k): s.calls.append("login"); return True
    def symbol_select(s, sym, on): s.calls.append("symbol_select"); return True
old_t, new_t = Tracked(), Tracked(); b8 = Mt5Broker(old_t, "USDJPY")
check("reconnect_readonly swaps the connection and closes the old one", b8.reconnect_readonly(lambda: new_t) and b8.mt5 is new_t and Conn.closed == 1)
check("reconnect_readonly never calls initialize, login or symbol_select on the new or old connection", not (old_t.calls or new_t.calls), str(new_t.calls))
Conn.closed = 0; b9 = Mt5Broker(Tracked(), "USDJPY")
check("reconnect_readonly returns False and keeps the old connection while the bridge is down", b9.reconnect_readonly(dead) is False and Conn.closed == 0)
b10 = Mt5Broker(Fake(), "USDJPY"); nt = Tracked()
check("reconnect_readonly works when the old object has no closable connection (best-effort close)", b10.reconnect_readonly(lambda: nt) and b10.mt5 is nt)
done()
