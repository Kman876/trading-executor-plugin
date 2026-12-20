"""G8: retest-confirm. An Opus BUY/SELL only ARMS a setup; the code enters at market on a retest that holds (a rejection candle at the level), cancels on a new
extreme or a failed retest, and Opus is never asked to CLOSE. Rule mirrors the backtest RC (12 bars, tolerance 0.25 ATR, cancel on a new extreme)."""
import json
import _util
from _util import check, done
import pandas as pd
from executor import config, opus_trader as ot

BAR = pd.Timedelta(minutes=5)
T0 = pd.Timestamp("2026-10-29 07:30")
FLAT = (157.86, 157.87, 157.85, 157.86)                 # o h l c


def mk(rows):
    idx = pd.date_range(T0, periods=len(rows), freq="5min")
    return pd.DataFrame(rows, index=idx, columns=["open", "high", "low", "close"])


BASE = [FLAT] * 40
SIG = (157.80, 157.87, 157.77, 157.86)                   # sweep to 157.77, reclaim of 157.80 on a green close
S_TS = T0 + BAR * 40
ARMED = dict(bar=str(S_TS), side=1, level=157.80, stop=157.75, tp=158.10, reason="sweep and reclaim", tol=0.006, ext=157.77)
ARMED_S = dict(bar=str(S_TS), side=-1, level=157.90, stop=157.95, tp=157.60, reason="sweep and reject", tol=0.006, ext=157.93)
UP = (157.84, 157.85, 157.83, 157.845)                  # stays above level + tol
HOLD_BAR = (157.82, 157.85, 157.803, 157.84)            # trades to the level, closes back above it, green: confirmed
state = lambda armed, rows: ot.retest_state(armed, mk(BASE + [SIG] + rows))[0]

check("long: price still above the retest zone: wait", state(ARMED, [UP]) == "wait")
check("long: retest with a green close back above the level: enter, retest low returned", ot.retest_state(ARMED, mk(BASE + [SIG, UP, HOLD_BAR]))[::2] == ("enter", 157.803))
check("long: retest that closes THROUGH the level is a failed retest: cancel", state(ARMED, [UP, (157.81, 157.82, 157.79, 157.795)]) == "cancel")
check("long: touch with a RED candle even if it closes above the level is no rejection: cancel", state(ARMED, [(157.83, 157.84, 157.803, 157.81)]) == "cancel")
check("long: new low beyond the sweep wick before any retest: cancel", state(ARMED, [UP, (157.84, 157.85, 157.76, 157.845)]) == "cancel")
check("long: a confirmation that is not on the newest bar is stale: cancel", state(ARMED, [HOLD_BAR, UP]) == "cancel")
check("long: 11 bars without a retest still wait, the 12th cancels", state(ARMED, [UP] * 11) == "wait" and state(ARMED, [UP] * 12) == "cancel")
check("long: the 12th bar can still confirm", state(ARMED, [UP] * 11 + [HOLD_BAR]) == "enter")
check("no bar after the arming bar yet: wait", ot.retest_state(ARMED, mk(BASE + [SIG]))[0] == "wait")
DOWN = (157.88, 157.89, 157.87, 157.875)
check("short: retest from below with a red close back under the level: enter", ot.retest_state(ARMED_S, mk(BASE + [SIG, DOWN, (157.885, 157.897, 157.87, 157.875)]))[::2] == ("enter", 157.897))
check("short: new high beyond the wick: cancel", state(ARMED_S, [DOWN, (157.88, 157.94, 157.87, 157.875)]) == "cancel")
check("short: touch that closes above the level (failed): cancel", state(ARMED_S, [(157.88, 157.91, 157.87, 157.905)]) == "cancel")

# --- option B (2026-10-30): the arming bar itself can be the rejection; enter on the NEXT bar
TAP_S = (157.88, 157.896, 157.86, 157.87)                # short: high 157.896 taps the level 157.90 from below (no pierce), red, closes under it
ARM_S = dict(ARMED_S, ext=157.896)
HOLD_S = (157.87, 157.88, 157.84, 157.85)                # next bar: no new high, closes under the level
bs = lambda rows: mk(BASE + [TAP_S] + rows)
check("B short: rejection arming bar + a next bar that holds: enter, rejection extreme returned", ot.retest_state(ARM_S, bs([HOLD_S]))[::2] == ("enter", 157.896))
check("B short: no bar after the rejection bar yet: wait", ot.retest_state(ARM_S, bs([]))[0] == "wait")
check("B short: next bar makes a new high beyond the rejection: cancel", ot.retest_state(ARM_S, bs([(157.87, 157.90, 157.85, 157.86)]))[0] == "cancel")
check("B short: next bar closes back through the level: cancel", ot.retest_state(ARM_S, bs([(157.87, 157.895, 157.86, 157.905)]))[0] == "cancel")
check("B short: confirmation two bars later is stale: cancel", ot.retest_state(ARM_S, bs([HOLD_S, HOLD_S]))[0] == "cancel")
check("B short: arming bar that PIERCES the level by more than tol is a sweep, not a rejection: v2 rules (wait)", ot.retest_state(dict(ARM_S, ext=157.93), mk(BASE + [(157.88, 157.93, 157.86, 157.87), HOLD_S]))[0] == "wait")
check("B short: a GREEN arming bar is no rejection: v2 rules (wait)", ot.retest_state(ARM_S, mk(BASE + [(157.86, 157.896, 157.85, 157.87)] + [HOLD_S]))[0] == "wait")
TAP_L = (157.82, 157.84, 157.804, 157.835)               # long: low 157.804 taps level 157.80 from above, green, closes above
HOLD_L = (157.835, 157.85, 157.82, 157.845)
check("B long: rejection arming bar + a next bar that holds: enter", ot.retest_state(dict(ARMED, ext=157.804), mk(BASE + [TAP_L, HOLD_L]))[::2] == ("enter", 157.804))

# --- shallow retest (2026-11-11): price pulls back >= 50% of the displacement move without touching the level
# Long: arm at 157.80, price runs to 157.90 (0.10 move), then pulls back to 157.85 (50% of move), green close above level
RUN1 = (157.84, 157.87, 157.835, 157.86)                   # bar 1 after arm: stays above, no touch
RUN2 = (157.86, 157.90, 157.855, 157.895)                  # bar 2: extends to 157.90 (peak)
SHALLOW = (157.85, 157.86, 157.85, 157.86)                   # bar 3: open 157.85, close 157.86 (green), low 157.85 = 50% pullback of 0.10 move, above level
check("shallow long: 50% pullback with green close above level after 2+ bars: enter",
      ot.retest_state(ARMED, mk(BASE + [SIG, RUN1, RUN2, SHALLOW]))[0] == "enter")
check("shallow long: reason mentions 'shallow retest'",
      "shallow retest" in ot.retest_state(ARMED, mk(BASE + [SIG, RUN1, RUN2, SHALLOW]))[1])
# Not enough pullback (only 30%)
SHALLOW_SMALL = (157.89, 157.895, 157.87, 157.88)          # pulls back 0.03 of 0.10 = 30%, not enough
check("shallow long: < 50% pullback: wait", ot.retest_state(ARMED, mk(BASE + [SIG, RUN1, RUN2, SHALLOW_SMALL]))[0] == "wait")
# Shallow but red candle — no confirmation
SHALLOW_RED = (157.87, 157.87, 157.85, 157.855)             # pulls back 50% but closes below open (red)
check("shallow long: red candle is no shallow confirmation: wait", ot.retest_state(ARMED, mk(BASE + [SIG, RUN1, RUN2, SHALLOW_RED]))[0] == "wait")
# Shallow on bar 1 (only 1 bar after arm, needs SHALLOW_MIN_BARS=2): too early
check("shallow long: only 1 bar after arm, too early for shallow: wait",
      ot.retest_state(ARMED, mk(BASE + [SIG, (157.84, 157.90, 157.85, 157.87)]))[0] == "wait")
# Shallow confirmation that is stale (not the latest bar)
check("shallow long: stale shallow confirmation: cancel",
      ot.retest_state(ARMED, mk(BASE + [SIG, RUN1, RUN2, SHALLOW, UP]))[0] == "cancel")
# Short shallow retest
RUN_S1 = (157.88, 157.885, 157.84, 157.85)                 # bar 1 after arm: extends down
RUN_S2 = (157.85, 157.855, 157.82, 157.825)                # bar 2: peak (low) at 157.82
SHALLOW_S = (157.83, 157.87, 157.835, 157.845)             # bar 3: pullback from 157.82 to 157.87, 50% of 0.08 move, red(close<open), below level
SHALLOW_S_HELD = (157.83, 157.87, 157.835, 157.825)        # red and below level
check("shallow short: 50% pullback with red close below level: enter",
      ot.retest_state(ARMED_S, mk(BASE + [SIG, RUN_S1, RUN_S2, SHALLOW_S_HELD]))[0] == "enter")

# --- the real decider with a fake `ask`
calls = []
def ask(reply):
    def f(prompt, cwd): calls.append(prompt); return reply
    return f
BUY = 'analysis\n' + json.dumps(dict(action="BUY", level=157.80, stop=157.75, tp=158.10, reason="sweep and reclaim"))
def reset():
    config.ARMED.unlink(missing_ok=True); config.DECISIONS.unlink(missing_ok=True); calls.clear()
Q = lambda ask_=157.852: dict(bid=round(ask_ - 0.014, 3), ask=ask_, time=S_TS + BAR)
INFO = dict(window_open=pd.Timestamp("2026-10-29 08:00"), cutoff=pd.Timestamp("2026-10-29 12:00"), flat_at=pd.Timestamp("2026-10-29 12:55"))
NOW = S_TS + BAR * 2
rows = lambda tail: mk(BASE + [SIG] + tail)

reset(); d = ot.OpusDecider(ask=ask(BUY), chart=False)
out = d.entry(rows([]).iloc[:], Q(), S_TS + BAR, INFO)
a = json.loads(config.ARMED.read_text())
check("Opus BUY on the reclaim bar does NOT trade: returns no signal, arms the setup with level, stop, tp and the sweep extreme", out is None and a["level"] == 157.80 and a["side"] == 1 and a["ext"] == 157.77 and len(calls) == 1, str(a))
out = d.entry(rows([UP]), Q(), NOW, INFO)
check("armed and waiting: Opus is NOT asked again and no signal", out is None and len(calls) == 1)
out = d.entry(rows([UP, HOLD_BAR]), Q(157.842), NOW + BAR, INFO)
last = json.loads(config.DECISIONS.read_text().splitlines()[-1])
check("confirmed retest: signal with Opus's stop, tp >= CONFIRM_RR from the fill, still no new Opus call, setup disarmed, RETEST-ENTER logged",
      out is not None and out.side == 1 and out.stop_price == 157.75 and (out.tp_price - 157.842) >= ot.CONFIRM_RR * (157.842 - 157.75) - 1e-9 and len(calls) == 1
      and not config.ARMED.exists() and last["action"] == "RETEST-ENTER", f"{out} {last}")
reset(); d = ot.OpusDecider(ask=ask(BUY.replace("158.1", "157.95")), chart=False)
d.entry(rows([]), Q(), S_TS + BAR, INFO); out = d.entry(rows([UP, HOLD_BAR]), Q(157.842), NOW + BAR, INFO)
check("a tp too close for the fill is pushed out to CONFIRM_RR so the engine's R:R floor still passes", out is not None and abs((out.tp_price - 157.842) / (157.842 - out.stop_price) - ot.CONFIRM_RR) < 1e-6, str(out))
reset(); d = ot.OpusDecider(ask=ask(BUY), chart=False)
d.entry(rows([]), Q(), S_TS + BAR, INFO); lim = 157.80 + ot.CHASE_ATR * json.loads(config.ARMED.read_text())["tol"] / ot.RETEST_ATR
out = d.entry(rows([UP, HOLD_BAR]), Q(round(lim + 0.002, 3)), NOW + BAR, INFO)
check("chase guard (2026-11-24): a confirmed retest whose fill is more than CHASE_ATR past the level is cancelled, not entered",
      out is None and not config.ARMED.exists() and "chase" in json.loads(config.DECISIONS.read_text().splitlines()[-1])["reason"])
reset(); d = ot.OpusDecider(ask=ask(BUY), chart=False)
d.entry(rows([]), Q(), S_TS + BAR, INFO); out = d.entry(rows([UP, (157.81, 157.82, 157.79, 157.795)]), Q(), NOW + BAR, INFO)
check("failed retest: cancelled and logged, no signal, and Opus may be asked again on the next bar", out is None and not config.ARMED.exists()
      and json.loads(config.DECISIONS.read_text().splitlines()[-1])["action"] == "RETEST-CANCEL")
out = d.entry(rows([UP, (157.81, 157.82, 157.79, 157.795), UP]), Q(), NOW + BAR * 2, INFO)
check("after a cancel the next bar asks Opus again", len(calls) == 2)
reset(); d = ot.OpusDecider(ask=ask(BUY), chart=False)
d.entry(rows([]), Q(), S_TS + BAR, INFO)
old = dict(a, bar="2026-10-28 08:10:00"); config.ARMED.write_text(json.dumps(old))
d.entry(rows([UP]), Q(), NOW, INFO)
check("an armed setup from a previous day is ignored (Opus is asked again)", len(calls) == 2)
reset(); d = ot.OpusDecider(ask=ask('{"action":"CLOSE","reason":"x"}'), chart=False)
check("manage never closes and never calls Opus: the broker stop and tp manage the trade", d.manage(rows([UP]), Q(), NOW, dict(side=1, price=157.85, time=NOW, sl=157.75, tp=158.1), INFO) == "HOLD" and not calls)
# --- displacement breakout mode (2026-11-03): no retest, enter now, rails still bind
BRK = lambda **kw: 'analysis\n' + json.dumps(dict(action="BUY", level=157.80, stop=157.75, tp=158.10, mode="breakout", reason="displacement breakout", **kw))
reset(); d = ot.OpusDecider(ask=ask(BRK()), chart=False)
out = d.entry(rows([]), Q(), S_TS + BAR, INFO)
last = json.loads(config.DECISIONS.read_text().splitlines()[-1])
check("breakout mode: signal at once with Opus's stop, nothing armed, BREAKOUT-ENTER logged", out is not None and out.side == 1 and out.stop_price == 157.75 and not config.ARMED.exists() and last["action"] == "BREAKOUT-ENTER", f"{out} {last}")
reset(); d = ot.OpusDecider(ask=ask(BRK().replace("158.1", "157.95")), chart=False)
out = d.entry(rows([]), Q(157.852), S_TS + BAR, INFO)
check("breakout mode: a tp too close is pushed out to CONFIRM_RR like the retest path", out is not None and abs((out.tp_price - 157.852) / (157.852 - out.stop_price) - ot.CONFIRM_RR) < 1e-6, str(out))
reset(); d = ot.OpusDecider(ask=ask(BRK().replace("breakout", "market")), chart=False)
out = d.entry(rows([]), Q(), S_TS + BAR, INFO)
check("an unknown mode is a bad reply: no signal, nothing armed", out is None and not config.ARMED.exists())
reset(); d = ot.OpusDecider(ask=ask(BUY), chart=False)
d.entry(rows([]), Q(), S_TS + BAR, INFO)
check("no mode key still means retest: armed, no immediate signal", config.ARMED.exists() and json.loads(config.ARMED.read_text())["side"] == 1)

# --- top-down prompt (2026-11-03): two-way, 'displacement' is the breakout mode
SELL = 'analysis\n' + json.dumps(dict(action="SELL", level=157.90, stop=157.96, tp=157.70, reason="bearish"))
reset(); d = ot.OpusDecider(ask=ask(SELL), chart=False)
out = d.entry(rows([]), dict(bid=157.838, ask=157.852, time=S_TS + BAR), S_TS + BAR, INFO)
last = json.loads(config.DECISIONS.read_text().splitlines()[-1])
check("unlocked + SELL answer, two-way: kept, armed short, no veto", out is None and config.ARMED.exists() and json.loads(config.ARMED.read_text())["side"] == -1 and last["kind"] != "long_only_veto", str(last))
ot.LONG_ONLY = True
try:
    reset(); d = ot.OpusDecider(ask=ask(SELL), chart=False)
    out = d.entry(rows([]), dict(bid=157.838, ask=157.852, time=S_TS + BAR), S_TS + BAR, INFO)
    last = json.loads(config.DECISIONS.read_text().splitlines()[-1])
    check("LONG_ONLY=True still ignores SELL and logs long_only_veto", out is None and not config.ARMED.exists() and last["kind"] == "long_only_veto", str(last))
finally:
    ot.LONG_ONLY = False
reset(); d = ot.OpusDecider(ask=ask(BRK().replace('"breakout"', '"displacement"')), chart=False)
out = d.entry(rows([]), Q(), S_TS + BAR, INFO)
check("mode 'displacement' is accepted as the breakout mode", out is not None and out.side == 1)
reset(); ot.OpusDecider(ask=ask(BUY), chart=False).entry(rows([]), Q(), S_TS + BAR, INFO)
check("the prompt is top-down: H1 BIAS first, two setups named, 'No valid setup' wording", all(k in calls[0] for k in ("STEP 1, H1 BIAS", "RETEST + REJECTION", "DISPLACEMENT", "No valid setup")) and calls[0].index("STEP 1, H1 BIAS") < calls[0].index("STEP 3, M5 SETUP"))

done()
