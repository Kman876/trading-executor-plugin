"""Runner loop: transient bridge errors (tunnel blip, rpyc stream closed) are survived by reconnecting; real bugs still crash loudly."""
import json
import _util
from _util import check, done
import pandas as pd
from executor import config, journal, runner

class Stop(BaseException): pass                      # ends the infinite loop in a test

class FakeClock:
    def __init__(self): self.t = pd.Timestamp("2026-10-27 08:00:00")
    def __call__(self): self.t += pd.Timedelta(minutes=5); return self.t
runner.utcnow = FakeClock(); runner.time.sleep = lambda s: None

class Eng:
    """step() raises the scripted exceptions in order, returns 'no_signal' after, and raises Stop when the script says STOP."""
    def __init__(self, script, reconnect_ok=True):
        self.script = list(script); self.calls = 0; self.reconnects = 0; self.pending = None; self.broker = None; self._ok = reconnect_ok
    def step(self, now):
        self.calls += 1
        x = self.script.pop(0) if self.script else "STOP"
        if x == "STOP": raise Stop()
        if isinstance(x, BaseException): raise x
        return x
    def reconnect(self): self.reconnects += 1; return self._ok
def events(kind):
    return [json.loads(l) for l in config.EVENTS.read_text().splitlines() if l.strip() and json.loads(l)["kind"] == kind] if config.EVENTS.exists() else []
def run(eng):
    config.EVENTS.write_text("")
    try:
        runner.loop(eng); return "returned"
    except Stop: return "stopped"
    except BaseException as e: return e

eng = Eng([EOFError("stream has been closed"), ConnectionResetError("reset"), "no_signal"])
r = run(eng)
check("transient errors (EOF, connection reset) are survived and the loop continues", r == "stopped" and eng.calls == 4, f"{r!r} calls={eng.calls}")
check("each transient error triggers a reconnect and is logged as transient", eng.reconnects == 2 and len(events("error")) == 2 and all(x["transient"] for x in events("error")))

eng = Eng([NameError("name 'datetime' is not defined")])
r = run(eng)
check("a code bug (NameError) is NOT retried: it crashes at once, loudly", isinstance(r, NameError) and eng.calls == 1 and eng.reconnects == 0, f"{r!r}")
eng = Eng([RuntimeError("order_send failed: None")])
check("an unanswered order_send (RuntimeError) is NOT retried", isinstance(run(eng), RuntimeError) and eng.calls == 1)
eng = Eng([EOFError("gone")] * 50)
r = run(eng)
check(f"a bridge that never comes back gives up after {runner.TRANSIENT_MAX} consecutive failed ticks, so the watchdog takes over", isinstance(r, EOFError) and eng.calls == runner.TRANSIENT_MAX, f"{r!r} calls={eng.calls}")
eng = Eng([EOFError("gone"), "ok", EOFError("gone"), "ok", EOFError("gone"), "ok", EOFError("gone"), "ok", EOFError("gone"), "ok", EOFError("gone"), "ok", EOFError("gone"), "ok"])
check("failures that recover do not accumulate toward the cap", run(eng) == "stopped" and eng.calls == 15)
eng = Eng([EOFError("gone"), "ok"], reconnect_ok=False)
check("a failed reconnect is logged, the loop still retries on the next tick", run(eng) == "stopped" and [x["ok"] for x in events("reconnect")] == [False])
class NoRec(Eng):
    reconnect = None
eng = NoRec([EOFError("gone"), "ok"])
check("an engine without a reconnect hook (sim/dry) still retries", run(eng) == "stopped" and eng.calls == 3)
done()
