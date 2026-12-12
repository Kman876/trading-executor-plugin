#!/usr/bin/env python3
"""The learning cycle must start when the trade ends, win or lose.

record_exit -> _fire_learning writes cron/exit-<day>.trigger. cron/te-improve.sh keys off that file to skip its
"wait for te-close or 16:00" guard, so if this stops being written the system silently goes back to analysing a
day hours after its own trade closed. A dry run must write the trigger (the report reads it) but never spawn a
deploy. Nothing here may raise: an exit completes even when the learning cycle cannot start.
"""
import json, os, sys, tempfile, pathlib

T = tempfile.mkdtemp(prefix="exit-trigger-")
os.environ["TE_HOME"] = T
os.environ["TE_PLUGIN"] = T + "/nonexistent-plugin"      # no te-improve.sh: spawn is skipped, trigger still written
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from executor import config; config.reinit()               # noqa: E402
from executor import engine                                # noqa: E402

fails = []
def chk(what, cond):
    print(("PASS  " if cond else "FAIL  ") + what)
    if not cond:
        fails.append(what)

class Stub:
    dry_flag = True
    _fire_learning = engine.Engine._fire_learning

row = {"day": "2026-12-04", "exit_t": "2026-12-04 07:55:00", "reason": "stop", "R": -1.0, "pips": -7.0}
Stub()._fire_learning(row)
trig = pathlib.Path(T) / "cron" / "exit-2026-12-04.trigger"
chk("a finished trade writes the exit trigger the improver keys off", trig.exists())
d = json.loads(trig.read_text()) if trig.exists() else {}
chk("the trigger names the day, so the improver analyses THAT trade's day", d.get("day") == "2026-12-04")
chk("a loss triggers the cycle too: reason and R are carried, not filtered", d.get("reason") == "stop" and d.get("R") == -1.0)
chk("a dry run is marked, so it can never be read as a live deploy signal", d.get("dry_run") is True)

# A win must trigger exactly the same way: "whether it hit TP or SL" is not a condition, it is both branches.
trig.unlink()
Stub()._fire_learning({**row, "reason": "target", "R": 1.8, "pips": 12.6})
chk("a win triggers the cycle identically", trig.exists() and json.loads(trig.read_text())["R"] == 1.8)

# An unusable row must not break the exit. record_exit has already written the fill; raising here would lose the position.
trig.unlink()
try:
    Stub()._fire_learning({})                              # no day, no exit_t
    chk("a malformed row cannot raise: an exit must finish even if learning cannot start", True)
except Exception as e:
    chk(f"a malformed row cannot raise: an exit must finish even if learning cannot start ({e!r})", False)

print("ALL EXIT TRIGGER TESTS PASS" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
