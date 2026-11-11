"""Direction lock (2026-11-02): the backtested z-fade decides the SIDE (first signal of the entry window, locked for the day); Opus only finds the ENTRY on that
side. The prompt says so, and the code enforces it: an Opus BUY/SELL against the locked side is vetoed and logged, never armed. No signal yet = no Opus call."""
import json
import _util
from _util import check, done
import pandas as pd
from executor import config, opus_trader as ot

P = dict(n=24, k=1.5, er_max=1.0, er_n=24, stop=3.0, tgt=False, max_trades=2)
WIN = pd.Timestamp("2026-10-29 08:00")
IDX = pd.date_range("2026-10-28 00:00", "2026-10-29 08:05", freq="5min")


def mk(close_at):
    """Flat 157.86 +/- 1 pip alternating, with overrides {timestamp: close}; o/h/l hug the close so only the close drives z."""
    c = [157.86 + (0.01 if i % 2 else -0.01) for i in range(len(IDX))]
    for ts, v in close_at.items():
        c[IDX.get_loc(pd.Timestamp(ts))] = v
    return pd.DataFrame(dict(open=c, high=[x + 0.003 for x in c], low=[x - 0.003 for x in c], close=c), index=IDX)


DROP = mk({"2026-10-29 07:00": 158.05, "2026-10-29 08:00": 157.70})                  # a pre-window SHORT spike (must be ignored), then the first in-window signal: LONG
check("first in-window signal is LONG at 08:00, the 07:00 pre-window spike is ignored", (lambda r: r and r[0] == 1 and r[1] < -1.5 and r[2] == WIN)(ot.zfade_direction(DROP, P, WIN)), str(ot.zfade_direction(DROP, P, WIN)))
FLIPPED = mk({"2026-10-29 08:00": 157.70, "2026-10-29 08:05": 158.10})                # a later opposite (SHORT) signal at 08:05
r = ot.zfade_direction(FLIPPED, P, WIN)
check("a later opposite signal does not flip the day: still LONG from 08:00", r is not None and r[0] == 1 and r[2] == WIN, str(r))
UP = mk({"2026-10-29 08:00": 158.02})
check("SHORT when the first in-window signal is a stretch up", (lambda r: r and r[0] == -1 and r[1] > 1.5)(ot.zfade_direction(UP, P, WIN)))
check("no signal yet in the window: None", ot.zfade_direction(mk({}), P, WIN) is None)

# --- the decider with a fake ask
calls = []
def ask(reply):
    def f(prompt, cwd): calls.append(prompt); return reply
    return f
def reset():
    config.ARMED.unlink(missing_ok=True); config.DECISIONS.unlink(missing_ok=True); calls.clear()
BUY = 'x\n' + json.dumps(dict(action="BUY", level=157.69, stop=157.62, tp=158.00, reason="sweep and reclaim"))
SELL = 'x\n' + json.dumps(dict(action="SELL", level=157.72, stop=157.80, tp=157.40, reason="sweep and reject"))
INFO = dict(window_open=WIN, cutoff=pd.Timestamp("2026-10-29 12:00"), flat_at=pd.Timestamp("2026-10-29 12:55"))
NOW = IDX[-1] + pd.Timedelta(minutes=5)
Q = dict(bid=157.70, ask=157.714, time=NOW)
last = lambda f, b=DROP: f.entry(b, Q, NOW, INFO)
logs = lambda: [json.loads(x) for x in config.DECISIONS.read_text().splitlines()] if config.DECISIONS.exists() else []

reset(); d = ot.OpusDecider(ask=ask(SELL), chart=False, params=P); last(d)
check("LONG locked, Opus says SELL: NOT armed, veto logged, Opus was asked once", not config.ARMED.exists() and [x["kind"] for x in logs()] == ["entry", "direction_veto"] and len(calls) == 1, str([x["kind"] for x in logs()]))
check("the veto row records the locked direction", logs()[-1]["direction"] == 1 and "against the locked" in logs()[-1]["reason"])
reset(); d = ot.OpusDecider(ask=ask(BUY), chart=False, params=P); last(d)
a = json.loads(config.ARMED.read_text()) if config.ARMED.exists() else {}
check("LONG locked, Opus says BUY: armed on the long side", a.get("side") == 1 and a.get("level") == 157.69, str(a))
check("the entry row logs direction, the z-fade bar and z", (lambda x: x["direction"] == 1 and x["zfade_bar"] == str(WIN) and x["zfade_z"] < -1.5)(logs()[0]), str(logs()[0])[:160])
p = calls[0]
check("prompt states the lock: LONG, from the z-fade, entry only, no flipping, no other side", all(s in p for s in ("DIRECTION IS LOCKED", "today's direction is LONG", "z-score stretch fade", "may not take the other side", "ENTRY for a LONG")))
reset(); d = ot.OpusDecider(ask=ask(SELL), chart=False, params=P); last(d, UP)
check("SHORT locked, Opus says SELL (levels valid for the lower quote): prompt says SHORT", "today's direction is SHORT" in calls[0])
reset(); d = ot.OpusDecider(ask=ask(BUY), chart=False, params=P); last(d, mk({}))
check("no z-fade signal yet: Opus is not even asked, nothing armed or logged", not calls and not config.ARMED.exists() and not logs())
reset(); d = ot.OpusDecider(ask=ask(BUY), chart=False); last(d, mk({}))
check("no params (v3 behaviour): asked, no lock text in the prompt", len(calls) == 1 and "DIRECTION IS LOCKED" not in calls[0])
reset(); d = ot.OpusDecider(ask=ask(BUY), chart=False, params=P); last(d)
calls.clear(); last(d)
check("an already-armed setup is checked on its retest without asking Opus again", not calls)
done()
