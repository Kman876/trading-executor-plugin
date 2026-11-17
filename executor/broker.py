"""MT5 access through the mt5linux rpyc bridge (Windows Python + MetaTrader5 running under Wine on the PS4).
`mt5` is any object exposing the MetaTrader5 module API, so tests pass a fake."""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

MAGIC = 7401
# MT5 trade retcodes where the price moved or the feed blinked: worth another try on the same bar (requote, price changed, off quotes, too many requests, connection)
TRANSIENT_RETCODES = frozenset({10004, 10020, 10021, 10024, 10031})
BARS = 700
BAR = pd.Timedelta(minutes=5)


def utcnow() -> pd.Timestamp:
    return pd.Timestamp.now(tz="UTC").tz_localize(None)


class OrderRejected(RuntimeError):
    """The server ANSWERED and filled nothing (retcode != done). An unanswered request stays a plain RuntimeError: it may or may not have filled."""
    def __init__(self, retcode, comment):
        super().__init__(f"order_send failed: {(retcode, comment)}")
        self.retcode, self.comment = retcode, comment


def connect_bridge(host: str = "127.0.0.1", port: int = 18812):
    from mt5linux import MetaTrader5          # only importable where mt5linux is installed
    return MetaTrader5(host=host, port=port)


class Mt5Broker:
    def __init__(self, mt5, symbol: str, offset_hours: float | None = None):
        self.mt5, self.symbol = mt5, symbol
        self.offset = None if offset_hours is None else int(offset_hours * 3600)

    # ------------------------------------------------------------------ setup / safety info
    def start(self, login: dict | None = None) -> None:
        if not self.mt5.initialize():
            raise ConnectionError(f"mt5 initialize failed: {self.mt5.last_error()}")
        if login and login.get("password") and login.get("login"):
            if not self.mt5.login(int(login["login"]), password=login["password"], server=login.get("server", "")):
                raise ConnectionError(f"mt5 login failed: {self.mt5.last_error()}")
        if not self.mt5.symbol_select(self.symbol, True):
            raise ConnectionError(f"symbol {self.symbol} not available at this broker")
        det = self.detect_offset()
        if self.offset is None and det is None:
            raise ConnectionError("cannot detect server time offset (market closed?); set server_utc_offset_hours in the login file")
        if self.offset is not None and det is not None and det != self.offset:
            raise ConnectionError(f"server offset mismatch: login file {self.offset}s vs detected {det}s")
        if self.offset is None:
            self.offset = det

    def reconnect(self, factory, login: dict | None = None) -> bool:
        """Replace a dead bridge connection (tunnel blip) with a fresh one and redo the start-up checks. Never raises."""
        try:
            self.mt5 = factory()
            self.start(login)
            return True
        except Exception:
            return False

    def reconnect_readonly(self, factory) -> bool:
        """For READ-ONLY users (quote logger): swap in a fresh bridge connection and close the old one, WITHOUT initialize/login/symbol_select. A live runner
        shares the same MT5 terminal; re-logging it mid-order is exactly the interference a logger must never cause. Never raises."""
        try:
            new = factory()
        except Exception:
            return False
        old, self.mt5 = self.mt5, new
        try:                                  # mt5linux keeps its rpyc connection in a name-mangled attribute and its __del__ does nothing
            conn = getattr(old, "_MetaTrader5__conn", None)
            if conn is not None:
                conn.close()
        except Exception:
            pass
        return True

    def nothing_exposed(self) -> bool:
        """True only if the account holds no position and no pending order for this symbol/magic: safe to treat a rejection as 'nothing happened'."""
        return self.position() is None and not (self.mt5.orders_get(symbol=self.symbol) or ())

    def account(self) -> dict:
        ai = self.mt5.account_info()
        return None if ai is None else dict(ai._asdict())

    def detect_offset(self) -> int | None:
        t = self.mt5.symbol_info_tick(self.symbol)
        if t is None:
            return None
        diff = t.time - time.time()
        off = round(diff / 1800) * 1800
        return int(off) if abs(diff - off) <= 90 else None       # stale tick (market closed) -> unknown

    def _utc(self, server_epoch) -> pd.Timestamp:
        return pd.Timestamp(int(server_epoch) - self.offset, unit="s")

    # ------------------------------------------------------------------ data
    def closed_bars(self) -> pd.DataFrame:
        r = self.mt5.copy_rates_from_pos(self.symbol, self.mt5.TIMEFRAME_M5, 0, BARS)
        if r is None or len(r) == 0:
            return pd.DataFrame(columns=["open", "high", "low", "close"])
        df = pd.DataFrame(np.array(r))
        df.index = pd.DatetimeIndex([self._utc(t) for t in df["time"]], name="utc")
        df = df[["open", "high", "low", "close"]]
        return df[df.index + BAR <= utcnow() + pd.Timedelta(seconds=1)]     # drop the still-forming bar

    def _forming_open(self) -> float:
        r = self.mt5.copy_rates_from_pos(self.symbol, self.mt5.TIMEFRAME_M5, 0, 1)
        return float(r[0]["open"])

    def quote(self) -> dict:
        t = self.mt5.symbol_info_tick(self.symbol)
        return dict(bid=float(t.bid), ask=float(t.ask), time=self._utc(t.time))

    # ------------------------------------------------------------------ positions
    def position(self):
        ps = [p for p in (self.mt5.positions_get(symbol=self.symbol) or ()) if p.magic == MAGIC]
        if not ps:
            return None
        p = ps[0]
        return dict(ticket=p.ticket, side=1 if p.type == self.mt5.POSITION_TYPE_BUY else -1, price=float(p.price_open),
                    time=self._utc(p.time), sl=float(getattr(p, "sl", 0) or 0), tp=float(getattr(p, "tp", 0) or 0))

    def _filling(self):
        mode = self.mt5.symbol_info(self.symbol).filling_mode
        return self.mt5.ORDER_FILLING_FOK if mode & 1 else self.mt5.ORDER_FILLING_IOC

    def _send(self, req: dict) -> dict:
        res = self.mt5.order_send(req)
        if res is None:
            raise RuntimeError("order_send failed: None")
        if res.retcode != self.mt5.TRADE_RETCODE_DONE:
            raise OrderRejected(res.retcode, res.comment)
        return dict(price=float(res.price), ticket=res.order)

    @staticmethod
    def fx_market_expected_open(now: pd.Timestamp) -> bool:
        """FX trades from Sunday 22:00 UTC to Friday 22:00 UTC."""
        wd = now.weekday()
        return not (wd == 5 or (wd == 4 and now.hour >= 22) or (wd == 6 and now.hour < 22))

    def health(self, max_tick_age: int = 90) -> list[tuple[str, str]]:
        """Component checks past 'the bridge answers'. Returns [(PASS|WARN|FAIL, message)]. A stale feed is a FAIL only while FX is expected open."""
        out: list[tuple[str, str]] = []
        add = lambda ok, good, bad, soft=False: out.append(("PASS", good) if ok else ("WARN" if soft else "FAIL", bad))
        now = utcnow(); open_now = self.fx_market_expected_open(now)
        ti = self.mt5.terminal_info()
        add(bool(ti.connected), "terminal connected to the broker server", "terminal is NOT connected to the broker server (no network or login lost)")
        acc = self.account() or {}
        add(acc.get("trade_allowed", False), "account is allowed to trade", "account trade_allowed=False (server-side block)")
        add(float(acc.get("balance", 0)) > 0 and float(acc.get("margin_free", 0)) > 0, f"balance {acc.get('balance')} {acc.get('currency', '')}, free margin {acc.get('margin_free')}",
            f"no balance or no free margin (balance {acc.get('balance')}, free {acc.get('margin_free')})")
        info = self.mt5.symbol_info(self.symbol)
        add(info.trade_mode == self.mt5.SYMBOL_TRADE_MODE_FULL, f"{self.symbol} is fully tradable", f"{self.symbol} trade_mode={info.trade_mode} (not FULL: orders will be refused)", soft=not open_now)
        t = self.mt5.symbol_info_tick(self.symbol)
        age = abs(t.time - self.offset - time.time()) if t is not None else None
        add(age is not None and age <= max_tick_age, f"tick is fresh ({age:.0f}s old)" if age is not None else "", f"tick is stale or missing (age {age}s)" if age is not None else "no tick for the symbol",
            soft=not open_now)
        bars = self.closed_bars()
        late = (now - (bars.index[-1] + BAR)).total_seconds() if len(bars) else None
        add(len(bars) >= 0.9 * BARS and late is not None and late <= 600, f"{len(bars)} closed M5 bars, newest {late:.0f}s ago" if late is not None else "",
            f"bar history short or late ({len(bars)} bars, newest {late}s ago)", soft=not open_now)
        orders = self.mt5.orders_get()
        add(not orders, "no pending orders", f"{len(orders or ())} pending order(s) exist; the executor only ever sends market orders")
        try:
            self.last_exit(); out.append(("PASS", "deal history readable over the bridge (the call that crashed on 2026-10-26)"))
        except Exception as e:
            out.append(("FAIL", f"deal history call fails: {str(e).splitlines()[0][:120]}"))
        return out

    def preflight(self, volume: float, stop_dist: float = 0.30) -> tuple[str, str]:
        """Ask the server whether it would accept the order open() sends, without sending it. Returns (PASS|WARN|FAIL, detail)."""
        if not self.mt5.terminal_info().trade_allowed:
            return "FAIL", "terminal Algo Trading is off (MT5 trade_allowed=False): every order_send would fail with 10027"
        info = self.mt5.symbol_info(self.symbol)
        ask = self.quote()["ask"]
        stop_dist = max(stop_dist, info.trade_stops_level * info.point * 2)
        # keyword form: this Wine MT5 build rejects order_check(dict) with "Unnamed arguments not allowed" (order_send(dict) is fine)
        res = self.mt5.order_check(action=self.mt5.TRADE_ACTION_DEAL, symbol=self.symbol, volume=volume, type=self.mt5.ORDER_TYPE_BUY,
                                   price=ask, sl=round(ask - stop_dist, info.digits), deviation=20, magic=MAGIC, comment="te-check",
                                   type_time=self.mt5.ORDER_TIME_GTC, type_filling=self._filling())
        if res is None:
            return "FAIL", f"order_check returned nothing: {self.mt5.last_error()}"
        if res.retcode in (0, self.mt5.TRADE_RETCODE_DONE):
            return "PASS", f"server would accept a {volume} lot buy with a stop (order_check, nothing sent)"
        if res.retcode == 10018:
            return "WARN", "market closed: order_check cannot confirm the server accepts orders (terminal Algo Trading is on)"
        return "FAIL", f"order_check rejected the order: {(res.retcode, res.comment)}"

    def open(self, side: int, stop_dist: float, volume: float, tp_dist: float | None = None) -> dict:
        q = self.quote()
        price = q["ask"] if side > 0 else q["bid"]
        info = self.mt5.symbol_info(self.symbol)
        digits = info.digits
        min_stop = max(info.trade_stops_level, info.trade_freeze_level) * info.point
        if stop_dist < min_stop:
            raise RuntimeError(f"stop distance {stop_dist:.5f} is below the broker minimum {min_stop:.5f}; order not sent")
        sl = round(price - side * stop_dist, digits)
        tp = {"tp": round(price + side * tp_dist, digits)} if tp_dist else {}
        ref = self._forming_open()
        out = self._send(dict(action=self.mt5.TRADE_ACTION_DEAL, symbol=self.symbol, volume=volume,
                              type=self.mt5.ORDER_TYPE_BUY if side > 0 else self.mt5.ORDER_TYPE_SELL, price=price, sl=sl, **tp,
                              deviation=20, magic=MAGIC, comment="te", type_time=self.mt5.ORDER_TIME_GTC,
                              type_filling=self._filling()))
        pos = self.position()
        if pos and abs(pos["price"] - price) > 10 ** -digits:       # keep the stop exactly stop_dist from the real fill
            self._send(dict(action=self.mt5.TRADE_ACTION_SLTP, symbol=self.symbol, position=pos["ticket"],
                            sl=round(pos["price"] - side * stop_dist, digits), magic=MAGIC,
                            **({"tp": round(pos["price"] + side * tp_dist, digits)} if tp_dist else {})))
        self._require_stop(pos["ticket"] if pos else out["ticket"])
        return dict(price=pos["price"] if pos else out["price"], time=pos["time"] if pos else q["time"], ticket=pos["ticket"] if pos else out["ticket"],
                    bid=q["bid"], ask=q["ask"], ref_open_bid=ref)

    def modify_stop(self, ticket, sl: float) -> None:
        """Move the broker-side stop of an open position. The target is sent back unchanged (an SLTP request with no tp clears it)."""
        pos = self.position()
        digits = self.mt5.symbol_info(self.symbol).digits
        req = dict(action=self.mt5.TRADE_ACTION_SLTP, symbol=self.symbol, position=ticket, sl=round(sl, digits), magic=MAGIC)
        if pos and pos.get("tp"):
            req["tp"] = round(pos["tp"], digits)
        self._send(req)

    def _require_stop(self, ticket) -> None:
        """Guardrail: a position without a broker-side stop is closed at once and the run stops (the stop must not depend on this process)."""
        ps = self.mt5.positions_get(ticket=ticket) or ()
        if ps and float(ps[0].sl) > 0:
            return
        if ps:
            self.close(ticket)
        raise RuntimeError("position opened without a broker-side stop; it was closed and the run is stopping")

    def close(self, ticket) -> dict:
        pos = self.position()
        q = self.quote()
        side = -pos["side"]
        out = self._send(dict(action=self.mt5.TRADE_ACTION_DEAL, symbol=self.symbol, volume=self._volume_of(ticket), type=self.mt5.ORDER_TYPE_BUY if side > 0 else self.mt5.ORDER_TYPE_SELL,
                              position=ticket, price=q["ask"] if side > 0 else q["bid"], deviation=20, magic=MAGIC, comment="te-close",
                              type_time=self.mt5.ORDER_TIME_GTC, type_filling=self._filling()))
        return dict(price=out["price"], time=q["time"])

    def _volume_of(self, ticket) -> float:
        return float([p for p in self.mt5.positions_get(ticket=ticket)][0].volume)

    def last_exit(self):
        now = int(utcnow().timestamp()) + self.offset   # plain ints only: mt5linux evals repr(args) on the Wine side, where `datetime` is not imported
        deals = self.mt5.history_deals_get(now - 3 * 86400, now + 86400)
        outs = [d for d in (deals or ()) if d.magic == MAGIC and d.symbol == self.symbol and d.entry == self.mt5.DEAL_ENTRY_OUT]
        if not outs:
            return None
        d = max(outs, key=lambda x: x.time)
        return dict(time=self._utc(d.time), price=float(d.price), reason="stop" if d.reason == self.mt5.DEAL_REASON_SL else "target" if d.reason == getattr(self.mt5, "DEAL_REASON_TP", None) else "time")


class DryBroker(Mt5Broker):
    """Real market data, virtual orders. Nothing is ever sent to the server. Stops are checked against closed bars."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.v: dict | None = None
        self.vexit: dict | None = None

    def position(self):
        if self.v is None:
            return None
        bars = self.closed_bars()
        seen = bars[bars.index >= self.v["bar"]]
        p = self.v
        hit = (seen.low.min() <= p["stop"]) if p["side"] > 0 else (seen.high.max() >= p["stop"]) if len(seen) else False
        tgt = p.get("tp") is not None and len(seen) and ((seen.high.max() >= p["tp"]) if p["side"] > 0 else (seen.low.min() <= p["tp"]))
        if hit or tgt:                                          # both in one bar: the stop is assumed first (conservative)
            self.vexit = dict(time=utcnow(), price=p["stop"] if hit else p["tp"], reason="stop" if hit else "target")
            self.v = None
            return None
        return dict(ticket=1, side=p["side"], price=p["price"], time=p["time"], sl=p["stop"], tp=p.get("tp") or 0.0)

    def open(self, side, stop_dist, volume, tp_dist=None):
        q = self.quote()
        price = q["ask"] if side > 0 else q["bid"]
        self.v = dict(side=side, price=price, stop=price - side * stop_dist, tp=price + side * tp_dist if tp_dist else None, time=q["time"], bar=q["time"].floor("5min"))
        self.vexit = None
        return dict(price=price, time=q["time"], ticket=1, bid=q["bid"], ask=q["ask"], ref_open_bid=self._forming_open())

    def modify_stop(self, ticket, sl: float) -> None:
        self.v["stop"] = sl

    def close(self, ticket):
        q = self.quote()
        price = q["bid"] if self.v["side"] > 0 else q["ask"]
        self.vexit = dict(time=q["time"], price=price, reason="time")
        self.v = None
        return dict(price=price, time=q["time"])

    def last_exit(self):
        return self.vexit


def make_broker(mt5, symbol: str, offset_hours: float | None, orders: bool) -> Mt5Broker:
    """The ONLY place that decides whether real (demo-account) orders can be sent: only `orders=True` returns Mt5Broker."""
    return (Mt5Broker if orders else DryBroker)(mt5, symbol, offset_hours)
