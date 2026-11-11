"""G3: take-profit support in the broker layer. The z-fade path (no tp) must send exactly what it sent before."""
import time
from types import SimpleNamespace as NS
import _util
from _util import check, done
import numpy as np
from executor.broker import Mt5Broker, DryBroker, utcnow, MAGIC

from _fakemt5 import Fake, OFF

m = Fake(); b = Mt5Broker(m, "USDJPY", offset_hours=2); b.start()
f = b.open(1, 0.30, 0.01, tp_dist=0.60)
r = m.sent[0]
check("BUY with tp: request carries sl = ask-0.30 and tp = ask+0.60", abs(r["sl"] - 149.712) < 1e-9 and abs(r["tp"] - 150.612) < 1e-9, str(r))
p = b.position()
check("position() exposes the broker-side sl and tp", abs(p["sl"] - 149.712) < 1e-9 and abs(p["tp"] - 150.612) < 1e-9, str(p))
m = Fake(); b = Mt5Broker(m, "USDJPY", offset_hours=2); b.start(); b.open(1, 0.30, 0.01)
check("BUY without tp (the z-fade call): no tp key in the request, exactly as before", "tp" not in m.sent[0] and abs(m.sent[0]["sl"] - 149.712) < 1e-9, str(m.sent[0]))
m = Fake(); b = Mt5Broker(m, "USDJPY", offset_hours=2); b.start(); b.open(-1, 0.20, 0.01, tp_dist=0.50)
r = m.sent[0]
check("SELL with tp: sl above and tp below the bid", abs(r["sl"] - 150.200) < 1e-9 and abs(r["tp"] - 149.500) < 1e-9, str(r))
m = Fake(slip=0.004); b = Mt5Broker(m, "USDJPY", offset_hours=2); b.start(); f = b.open(-1, 0.20, 0.01, tp_dist=0.50)
mod = m.sent[1]
check("slipped fill: the SLTP re-anchor moves BOTH sl and tp to the real fill", mod["action"] == 2 and abs(mod["sl"] - round(f["price"] + 0.20, 3)) < 1e-9 and abs(mod["tp"] - round(f["price"] - 0.50, 3)) < 1e-9, str(mod))
m = Fake(nosl=True); b = Mt5Broker(m, "USDJPY", offset_hours=2); b.start()
try:
    b.open(1, 0.30, 0.01, tp_dist=0.60); stopped = False
except RuntimeError as e:
    stopped = "without a broker-side stop" in str(e)
check("a position that comes back without a broker-side stop is still closed and the run stops (tp does not excuse it)", stopped and m.pos == [])

m = Fake(); b = Mt5Broker(m, "USDJPY", offset_hours=2); b.start()
for reason, want in ((4, "stop"), (5, "target"), (0, "time")):
    m.deals = [NS(magic=MAGIC, symbol="USDJPY", entry=1, time=int(time.time()) + OFF, price=150.5, reason=reason)]
    check(f"last_exit maps deal reason {reason} to {want!r}", b.last_exit()["reason"] == want, str(b.last_exit()))

def dry(stop, tp, side=1):
    m = Fake(); d = DryBroker(m, "USDJPY", offset_hours=2); d.start(); d.open(side, stop, 0.01, tp_dist=tp)
    d.v["bar"] -= __import__("pandas").Timedelta(minutes=10)      # bars are checked from the entry bar on; the fake feed's bars are already closed
    return d, d.position()
d, p = dry(0.30, 0.30)
check("DryBroker: neither level touched -> still open, shows sl and tp", p is not None and abs(p["tp"] - 150.312) < 1e-9 and abs(p["sl"] - 149.712) < 1e-9, str(p))
d, p = dry(0.30, 0.05)
check("DryBroker: tp touched by a bar -> closed at the tp price, reason target", p is None and d.last_exit()["reason"] == "target" and abs(d.last_exit()["price"] - 150.062) < 1e-9, str(d.last_exit()))
d, p = dry(0.05, 0.30)
check("DryBroker: stop touched -> closed at the stop, reason stop", p is None and d.last_exit()["reason"] == "stop", str(d.last_exit()))
d, p = dry(0.05, 0.05)
check("DryBroker: stop and tp in the same bar -> the stop is assumed first", p is None and d.last_exit()["reason"] == "stop", str(d.last_exit()))
m = Fake(); d = DryBroker(m, "USDJPY", offset_hours=2); d.start(); d.open(1, 0.30, 0.01)
check("DryBroker without tp behaves as before (no target ever)", d.position() is not None and "tp" in d.position() and d.position()["tp"] == 0.0)
done()
