"""G8: audit trail and report."""
import json, subprocess, sys, os
import _util
_util.fresh_home()
from _util import check, done
import pandas as pd
from executor import config, journal, opus_trader as ot
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import te, io, contextlib

def report():
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = te.cmd_opus_report(None)
    return rc, buf.getvalue()
rc, out = report()
check("opus-report on empty logs runs and says so", rc == 0 and "OPUS-REPORT" in out and "no Opus calls logged yet" in out and "no Opus trades yet" in out, out)
# a real decider call with a fake ask writes a full audit record
idx = pd.date_range("2026-10-26 08:00", "2026-10-28 08:20", freq="5min")
import numpy as np
c = 157.8 + np.cumsum(np.random.default_rng(2).normal(0, .005, len(idx))); bars = pd.DataFrame(dict(open=np.r_[c[0], c[:-1]], high=c + .01, low=c - .01, close=c), index=idx)
q = dict(bid=float(c[-1]), ask=float(c[-1]) + .014, time=idx[-1] + pd.Timedelta(minutes=5))
info = dict(window_open=pd.Timestamp("2026-10-28 08:00"), cutoff=pd.Timestamp("2026-10-28 12:00"), flat_at=pd.Timestamp("2026-10-28 12:55"))
d = ot.OpusDecider(ask=lambda p, cwd: '{"action":"WAIT","reason":"no sweep yet"}', chart=False)
d.entry(bars.iloc[:-5], q, pd.Timestamp("2026-10-28 08:00:05"), info)
rec = json.loads(config.DECISIONS.read_text().splitlines()[-1])
check("decision record has bar, kind, action, reason, latency, raw reply", all(k in rec for k in ("bar", "kind", "action", "reason", "latency_s", "raw")) and rec["action"] == "WAIT", str(rec))
seen = []
d2 = ot.OpusDecider(ask=lambda p, cwd: seen.append(p) or '{"action":"WAIT","reason":"still nothing"}', chart=False)
d2.entry(bars, dict(q), pd.Timestamp("2026-10-28 08:25:05"), info)       # a later bar on the same day
check("a later call sees the earlier call's reason (continuity), never a same-or-later bar's", "no sweep yet" in seen[0])
d3 = ot.OpusDecider(ask=lambda p, cwd: seen.append(p) or '{"action":"WAIT","reason":"x"}', chart=False)
d3.entry(bars.iloc[:-30], dict(q), pd.Timestamp("2026-10-28 08:25:05"), info)
check("a replay at an EARLIER bar does not see the later call (no look-ahead)", "no sweep yet" not in seen[1])
config.FILLS_OPUS.write_text("day,side,entry,exit,reason,pips,R,planned_rr,mfe_R,mae_R,note\n2026-10-28,1,157.8,158.1,target,30,2.0,2.1,2.0,0.1,reclaim\n")
rc, out = report()
check("opus-report lists calls, actions and the trade with its note", "calls 3" in out and "WAIT 3" in out and "reclaim" in out and "opus trades: 1" in out, out)
check("the z-fade fills.csv is untouched by any of this", not config.FILLS_CSV.exists())

# --- G10: every call is reproducible and attributable (council 2026-10-28: freeze the prompt, log everything)
LONG = "analysis " * 400 + '\n{"action":"WAIT","reason":"trigger: close back above 157.75"}'          # > 1500 chars before the JSON line
d4 = ot.OpusDecider(ask=lambda p, cwd: LONG, chart=False)
d4.entry(bars, dict(q), pd.Timestamp("2026-10-28 08:35:05"), info)
rec = json.loads(config.DECISIONS.read_text().splitlines()[-1])
check("record carries prompt_sha, model and the rails in force", len(str(rec.get("prompt_sha", ""))) == 12 and rec.get("model") == ot.MODEL and rec.get("rails", {}).get("min_rr") == 2.0 and rec["rails"].get("max_spread_pips") == 2.0, str({k: rec.get(k) for k in ("prompt_sha", "model", "rails")}))
check("record carries the quote the decision was made on", rec.get("bid") == q["bid"] and rec.get("ask") == q["ask"] and rec.get("spread_pips") == 1.4, str({k: rec.get(k) for k in ("bid", "ask", "spread_pips")}))
check("raw reply is kept whole (the named trigger sits in the analysis, not the last 1500 chars)", len(rec["raw"]) == len(LONG), str(len(rec.get("raw", ""))))
pf = sorted(config.PROMPTS_DIR.glob("*.txt")) if config.PROMPTS_DIR.exists() else []
check("the exact prompt sent is saved, one file per call", len(pf) >= 1 and "discretionary trader" in pf[-1].read_text() and "Reference levels" in pf[-1].read_text(), str(pf[-1:]))
check("prompt_sha is stable for the same prompt text and changes when the text changes", ot.prompt_sha() == ot.prompt_sha() and ot.prompt_sha() != ot.prompt_sha(extra="x"))
rc, out = report()
check("opus-report prints REVIEW FLAGS: prompt versions, consecutive stop-outs, no-trade days", "REVIEW FLAGS" in out and "prompt versions seen: 1" in out and "consecutive stop-outs: 0" in out and "days without a trade" in out, out)
config.FILLS_OPUS.write_text("day,side,entry,exit,reason,pips,R,planned_rr,mfe_R,mae_R,note\n2026-10-28,1,157.8,157.7,stop,-10,-1.0,2.1,0.2,1.0,a\n2026-10-29,1,157.8,157.7,stop,-10,-1.0,2.1,0.1,1.0,b\n")
rc, out = report()
check("two stop-outs in a row trip the ABORT flag", "consecutive stop-outs: 2" in out and "ABORT RULE TRIPPED" in out, out)
done()
