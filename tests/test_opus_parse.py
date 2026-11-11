"""G1: Opus's reply is parsed strictly; anything unusable becomes WAIT/HOLD, never an order. Also the context builders (levels, prompt, chart)."""
import json
import _util
from _util import check, done
import numpy as np, pandas as pd
from executor import config, opus_trader as ot

Q = dict(bid=157.800, ask=157.814, time=pd.Timestamp("2026-10-28 08:25"))
def parse(text, pos=False):
    try:
        return ot.parse_reply(text, pos, Q)
    except ot.ReplyError as e:
        return e
J = lambda **k: json.dumps(k)

d = parse("some analysis\n" + J(action="BUY", stop=157.60, level=157.72, tp=158.10, reason="reclaim"))
check("valid BUY parses with side, levels and entry ref = ask", isinstance(d, dict) and d["side"] == 1 and d["stop"] == 157.60 and d["level"] == 157.72 and d["tp"] == 158.10 and d["ref"] == Q["ask"], str(d))
d = parse(J(action="sell", stop=157.99, level=157.90, tp=157.50, reason="x"))
check("valid SELL (lower-case action) parses with entry ref = bid", isinstance(d, dict) and d["side"] == -1 and d["ref"] == Q["bid"], str(d))
check("WAIT parses without levels", parse(J(action="WAIT", stop=None, tp=None, reason="no sweep")) == dict(action="WAIT", reason="no sweep"))
check("HOLD and CLOSE parse while in a position", parse(J(action="HOLD", reason="r"), pos=True)["action"] == "HOLD" and parse(J(action="CLOSE", reason="r"), pos=True)["action"] == "CLOSE")
check("JSON in a code fence line still parses", isinstance(parse("```\n" + J(action="WAIT", reason="r") + "\n```"), dict))

bad = {
  "prose with no JSON": "I think we should buy.",
  "empty reply": "",
  "BUY without stop": J(action="BUY", level=157.72, tp=158.1, reason="r"),
  "BUY without tp": J(action="BUY", level=157.72, stop=157.6, reason="r"),
  "BUY stop above price": J(action="BUY", level=157.72, stop=157.9, tp=158.2, reason="r"),
  "BUY tp below price": J(action="BUY", level=157.72, stop=157.6, tp=157.7, reason="r"),
  "SELL stop below price": J(action="SELL", level=157.90, stop=157.6, tp=157.2, reason="r"),
  "SELL tp above price": J(action="SELL", level=157.90, stop=158.2, tp=158.0, reason="r"),
  "BUY without level": J(action="BUY", stop=157.6, tp=158.1, reason="r"),
  "BUY level above price (not a retest of a reclaimed level)": J(action="BUY", stop=157.6, level=157.95, tp=158.1, reason="r"),
  "BUY level below the stop": J(action="BUY", stop=157.6, level=157.5, tp=158.1, reason="r"),
  "SELL level below price": J(action="SELL", stop=158.2, level=157.7, tp=157.2, reason="r"),
  "string stop": J(action="BUY", level=157.72, stop="157.6", tp=158.1, reason="r"),
  "NaN stop": '{"action":"BUY","stop":NaN,"tp":158.1,"reason":"r"}',
  "negative stop": J(action="BUY", level=157.72, stop=-1, tp=158.1, reason="r"),
  "bool stop": J(action="BUY", level=157.72, stop=True, tp=158.1, reason="r"),
  "unknown action": J(action="LONG", stop=157.6, tp=158.1, reason="r"),
  "CLOSE while flat": J(action="CLOSE", reason="r"),
  "HOLD while flat": J(action="HOLD", reason="r"),
  "two conflicting lines": J(action="WAIT", reason="a") + "\n" + J(action="BUY", level=157.72, stop=157.6, tp=158.1, reason="b"),
}
for name, text in bad.items():
    check(f"rejected: {name}", isinstance(parse(text), ot.ReplyError), str(parse(text)))
check("rejected: BUY while in a position", isinstance(parse(J(action="BUY", level=157.72, stop=157.6, tp=158.1, reason="r"), pos=True), ot.ReplyError))
check("rejected: WAIT while in a position (only HOLD/CLOSE)", isinstance(parse(J(action="WAIT", reason="r"), pos=True), ot.ReplyError))
check("identical repeated JSON lines are fine", isinstance(parse(J(action="WAIT", reason="r") + "\n" + J(action="WAIT", reason="r")), dict))

# context builders on synthetic bars (3 days of M5)
idx = pd.date_range("2026-10-25 22:00", "2026-10-28 08:20", freq="5min")
rng = np.random.default_rng(3); c = 157.9 + np.cumsum(rng.normal(0, 0.01, len(idx)))
bars = pd.DataFrame(dict(open=np.r_[c[0], c[:-1]], high=c + 0.01, low=c - 0.01, close=c), index=idx)
now = pd.Timestamp("2026-10-28 08:25:05")
lv = "\n".join(ot.levels(bars, now))
check("levels() has Asia, today and previous-day lines", "Asia" in lv and "today so far" in lv and "previous trading day (Tue 2026-10-27)" in lv, lv)
info = dict(window_open=pd.Timestamp("2026-10-28 08:00"), cutoff=pd.Timestamp("2026-10-28 12:00"), flat_at=pd.Timestamp("2026-10-28 12:55"))
pr = ot.build_prompt(bars, Q, now, None, info, ["08:20 entry WAIT: nothing"], None, 0.01)
check("prompt carries tables for M5, M15 and H1, the levels, history, the rails and the JSON format", all(k in pr for k in ("M5, last 36", "M15, last 32", "H1, last 24", "Reference levels", "08:20 entry WAIT", "one trade per day", '"action":"BUY"|"SELL"|"WAIT"')))
posd = dict(side=1, price=157.817, time=pd.Timestamp("2026-10-28 08:05"), sl=157.6725, tp=157.95)
pr2 = ot.build_prompt(bars, Q, now, posd, info, [], None, 0.01)
check("in-position prompt asks HOLD/CLOSE and shows the stop/tp", "HOLD" in pr2 and "CLOSE" in pr2 and "157.673" in pr2 and "BUY" not in pr2.split("End with exactly one JSON line")[1])
png = ot.render_chart(bars, now, posd, config.TE_HOME / "charts" / "t.png")
check("chart PNG is rendered and non-trivial", png is not None and png.stat().st_size > 20000, str(png))
check("config.decider_name defaults to zfade", config.decider_name() == "zfade")
done()
