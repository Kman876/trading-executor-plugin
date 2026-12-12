"""Independent quote logger: one row a minute to its own file, read-only, survives a dead bridge, never touches events.jsonl / fills.csv."""
import _util
_util.fresh_home()
from _util import check, done
import os
import pandas as pd
from executor import config, quotelog


class Clock:
    def __init__(self, t): self.t = pd.Timestamp(t)
    def now(self): return self.t
    def sleep(self, s): self.t += pd.Timedelta(seconds=s)


class OnlyQuote:
    """Any attribute but quote()/reconnect-related raises: proves the logger never calls an order path."""
    def __init__(self, clk, bid=157.800, ask=157.815, age=1, fail=None):
        self.clk, self.bid, self.ask, self.age, self.fail, self.calls = clk, bid, ask, age, fail, []
    def quote(self):
        self.calls.append("quote")
        if self.fail and self.fail(len(self.calls)):
            raise ConnectionError("dead bridge")
        return dict(bid=self.bid, ask=self.ask, time=self.clk.t - pd.Timedelta(seconds=self.age))
    def __getattr__(self, n):
        raise AssertionError(f"quote logger touched broker.{n}")


def rows(day="2026-10-27"):
    p = config.TE_HOME / f"quotes-{day}.csv"
    return pd.read_csv(p) if p.exists() else pd.DataFrame(columns=quotelog.FIELDS)


clk = Clock("2026-10-27 07:00:30"); b = OnlyQuote(clk)
rc = quotelog.loop(b, pd.Timestamp("2026-10-27 07:05:00"), 0.01, now=clk.now, sleep=clk.sleep)
df = rows()
check("loop returns 0 at the end of the window", rc == 0)
check("one row a minute, +30 s after the boundary (07:01:30 .. 07:04:30), clear of the runner's :03 order step", list(df.ts_utc) == [f"2026-10-27 07:0{m}:30" for m in (1, 2, 3, 4)], str(list(df.ts_utc)))
check("row carries bid, ask, spread in pips and tick age", df.iloc[0].bid == 157.8 and df.iloc[0].ask == 157.815 and df.iloc[0].spread_pips == 1.5 and df.iloc[0].tick_age_s == 1.0 and df.iloc[0].status == "ok")
check("read-only: only broker.quote() was ever called", set(b.calls) == {"quote"} and len(b.calls) == 4)
check("its own file only: no events.jsonl and no fills.csv were created", not config.EVENTS.exists() and not config.FILLS_CSV.exists())
check("file name is per UTC day under TE_HOME", (config.TE_HOME / "quotes-2026-10-27.csv").exists() and os.path.dirname(str(quotelog.path_for("2026-10-27"))) == str(config.TE_HOME))

# stale tick (market closed / frozen feed) is flagged, never counted as a spread
clk = Clock("2026-10-28 07:00:30"); b = OnlyQuote(clk, age=600)
quotelog.loop(b, pd.Timestamp("2026-10-28 07:03:00"), 0.01, now=clk.now, sleep=clk.sleep)
d2 = rows("2026-10-28")
check("a tick older than 120 s is logged as stale", len(d2) == 2 and set(d2.status) == {"stale"})
clk = Clock("2026-10-29 07:00:30"); b = OnlyQuote(clk, bid=157.82, ask=157.80)
quotelog.loop(b, pd.Timestamp("2026-10-29 07:02:30"), 0.01, now=clk.now, sleep=clk.sleep)
check("a crossed quote (ask < bid) is flagged", set(rows("2026-10-29").status) == {"crossed"})

# dead bridge: gaps are rows, reconnect after 3 in a row, give up (rc 1) after 10, recovery resets the count
recon = []
clk = Clock("2026-11-02 07:00:30"); b = OnlyQuote(clk, fail=lambda n: True)
rc = quotelog.loop(b, pd.Timestamp("2026-11-02 09:00:00"), 0.01, reconnect=lambda: recon.append(1), now=clk.now, sleep=clk.sleep)
d3 = rows("2026-11-02")
check("10 failed minutes in a row: gives up with rc 1 (cron restarts it)", rc == 1 and len(d3) == 10, f"rc={rc} rows={len(d3)}")
check("failures are logged as error rows, not silent gaps", set(d3.status) == {"error:ConnectionError"} and d3.spread_pips.isna().all())
check("reconnect is attempted from the 3rd consecutive failure on (8 times for 10 failures)", len(recon) == 8, str(len(recon)))
recon = []
clk = Clock("2026-11-03 07:00:30"); b = OnlyQuote(clk, fail=lambda n: n in (1, 2))
rc = quotelog.loop(b, pd.Timestamp("2026-11-03 07:06:00"), 0.01, reconnect=lambda: recon.append(1), now=clk.now, sleep=clk.sleep)
d4 = rows("2026-11-03")
check("2 failures then recovery: rows resume, no reconnect, rc 0", rc == 0 and list(d4.status) == ["error:ConnectionError", "error:ConnectionError", "ok", "ok", "ok"] and not recon, str(list(d4.status)))

# nothing to do once the window is over
clk = Clock("2026-11-04 13:00:01"); b = OnlyQuote(clk)
rc = quotelog.loop(b, pd.Timestamp("2026-11-04 13:00:00"), 0.01, now=clk.now, sleep=clk.sleep)
check("started after the window end: exits 0 without sampling", rc == 0 and b.calls == [] and rows("2026-11-04").empty)

# report summary: median/p90 by UTC hour from usable rows only
lines = quotelog.summary(model=lambda h: 0.5)
check("summary: by-hour spread from ok rows only, with the model next to it", len(lines) == 1 and "7h med 1.50" in lines[0] and "model 0.50" in lines[0] and "stale/error" in lines[0], lines[0] if lines else "")
# the CLI wrappers have no broker to run against here, so pin the one property that matters at source level: neither read-only command can re-login the shared terminal
import pathlib, re
te = (pathlib.Path(__file__).resolve().parent.parent / "scripts" / "te.py").read_text()
def body(name):
    m = re.search(rf"def {name}\(a\):.*?(?=\ndef |\Z)", te, re.S); return m.group(0) if m else ""
cq, cs, rb = body("cmd_quotes"), body("cmd_shadow"), re.search(r"def _readonly_broker\(login\):.*?(?=\ndef |\Z)", te, re.S).group(0)
check("te.py quotes reconnects with reconnect_readonly and never with start()/reconnect()", "reconnect_readonly" in cq and ".start(" not in cq and ".reconnect(" not in cq)
check("te.py shadow and the read-only broker builder never call start(), login() or initialize()", not re.search(r"\.(start|login|initialize|reconnect)\(", cs + rb))
check("te.py quotes and shadow build their broker with _readonly_broker, never make_broker (which can place orders)", "_readonly_broker" in cq and "_readonly_broker" in cs and "make_broker" not in cq + cs)
done()
