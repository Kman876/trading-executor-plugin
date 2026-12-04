#!/usr/bin/env python3
"""G7: every day in learning-data.jsonl is scored, and every stated reward recomputes from the row itself.

A reward the agent could write by hand is not a measurement. This re-derives each one from reward.py and the
fills log and fails on any disagreement, so the ledger's claim "the dataset is scored" is checked, not trusted.
"""
import csv, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from executor import reward  # noqa: E402

TE = Path(__import__("os").environ.get("TE_HOME", Path.home() / ".trading-executor"))
JL = TE / "improve" / "learning-data.jsonl"
MIN_ROWS = int(__import__("os").environ.get("TE_MIN_SCORED", 8))

fails, rows = [], []
try:
    fills = {r["day"]: r for r in csv.DictReader(open(TE / "fills-opus.csv")) if str(r.get("dry_run", "")).strip() != "True"}
except OSError:
    fills = {}

for n, ln in enumerate(JL.read_text().splitlines() if JL.exists() else [], 1):
    if not ln.strip():
        continue
    try:
        o = json.loads(ln)
    except ValueError:
        fails.append("line %d is not valid JSON" % n); continue
    if not isinstance(o, dict) or not o.get("day"):
        fails.append("line %d has no day" % n); continue
    rows.append(o)
    miss = [k for k in ("reward", "reward_components", "reward_version") if k not in o]
    if miss:
        fails.append("%s is missing %s" % (o["day"], ", ".join(miss))); continue
    s = reward.score(o, fills.get(o["day"]))
    if s["version"] != o["reward_version"]:
        fails.append("%s was scored by %s, current function is %s" % (o["day"], o["reward_version"], s["version"]))
    elif abs(s["total"] - o["reward"]) > 0.001:
        fails.append("%s states reward %s but recomputes to %s" % (o["day"], o["reward"], s["total"]))
    elif s["components"] != o["reward_components"]:
        fails.append("%s components disagree: %s vs %s" % (o["day"], o["reward_components"], s["components"]))
    if o.get("backfilled") and o.get("mae_r") is not None:
        fails.append("%s is backfilled but claims an mae_r; that number was never recorded" % o["day"])

for d in fills:
    if not any(r["day"] == d for r in rows):
        fails.append("fills-opus.csv has a %s trade with no row in learning-data.jsonl" % d)
if len(rows) < MIN_ROWS:
    fails.append("only %d scored rows; the credit table needs at least %d to be a dataset" % (len(rows), MIN_ROWS))

for f in fails:
    print("FAIL  " + f)
print("REWARDS BACKFILLED OK (%d rows scored by %s)" % (len(rows), reward.VERSION) if not fails else "REWARDS NOT OK (%d problems)" % len(fails))
sys.exit(1 if fails else 0)
