"""Fake MetaTrader5 module shared by the Opus broker/switch tests."""
import time
from types import SimpleNamespace as NS
import numpy as np
from executor.broker import utcnow, MAGIC

OFF = 7200
class Fake:
    TIMEFRAME_M5 = 5; ORDER_TYPE_BUY = 0; ORDER_TYPE_SELL = 1; TRADE_ACTION_DEAL = 1; TRADE_ACTION_SLTP = 2
    ORDER_TIME_GTC = 0; ORDER_FILLING_FOK = 0; ORDER_FILLING_IOC = 1; TRADE_RETCODE_DONE = 10009
    POSITION_TYPE_BUY = 0; DEAL_ENTRY_OUT = 1; DEAL_REASON_SL = 4; DEAL_REASON_TP = 5
    def __init__(s, slip=0.0, nosl=False): s.sent, s.pos, s.slip, s.deals, s.nosl = [], [], slip, [], nosl
    def initialize(s): return True
    def symbol_select(s, a, b): return True
    def symbol_info(s, sym): return NS(digits=3, filling_mode=2, point=0.001, trade_stops_level=0, trade_freeze_level=0)
    def symbol_info_tick(s, sym): return NS(time=int(time.time()) + OFF, bid=150.000, ask=150.012)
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
            s.pos.append(NS(ticket=11, magic=MAGIC, type=req["type"], price_open=price, time=int(time.time()) + OFF, volume=req["volume"],
                            sl=0.0 if s.nosl else req["sl"], tp=req.get("tp", 0.0)))
        elif req["action"] == s.TRADE_ACTION_SLTP:
            s.pos[0].sl = req["sl"]; s.pos[0].tp = req.get("tp", s.pos[0].tp)
        else:
            s.pos.clear()
        return NS(retcode=10009, price=req.get("price", 0), order=11, comment="")
    def account_info(s): return NS(_asdict=lambda: dict(trade_mode=0, server="Broker-Demo", login=123, trade_allowed=True, balance=10000.0, margin_free=10000.0, currency="USD"))
    def history_deals_get(s, a, b): return s.deals

