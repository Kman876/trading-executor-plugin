#!/usr/bin/env python
"""Write a minimal learning-data.jsonl row for a day if none exists yet.

Reads fills-opus.csv, the shadow CSV, and label-history's classify() to produce
a row with all required keys. The nightly improver enriches it (hypothesis, sources,
research); if the improver fails, the scorer still has the mechanical fields.

Usage: python -I scripts/ensure-row.py [YYYY-MM-DD]
Exit 0: row written or already exists. Exit 1: error.
"""
from __future__ import annotations
import csv, datetime, json, os, subprocess, sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
from executor import config, reward

DAY = sys.argv[1] if len(sys.argv) > 1 else datetime.date.today().isoformat()
JL = config.TE_HOME / "improve" / "learning-data.jsonl"
JL.parent.mkdir(parents=True, exist_ok=True)

# already have a row for this day?
if JL.exists():
    for ln in JL.read_text().splitlines():
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("day") == DAY:
            print(f"row for {DAY} already exists, skipping")
            sys.exit(0)

# read the fill for this day (non-dry-run)
fill = None
if config.FILLS_OPUS.exists():
    with open(config.FILLS_OPUS, newline="") as fh:
        for f in csv.DictReader(fh):
            if f.get("day") == DAY and str(f.get("dry_run", "")).strip() != "True":
                fill = f
                break

traded = fill is not None

# build the row
row: dict = {
    "day": DAY,
    "traded": traded,
    "result_r": None,
    "exit_reason": None,
    "mfe_r": None,
    "mae_r": None,
    "decision_quality": None,
    "hypothesis": None,
    "hypothesis_status": "untested",
    "sources": [],
    "change": None,
    "code_sha": subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=str(config.TE_HOME.parent / "trading-executor-plugin"), text=True).strip(),
    "planned_tp_r": None,
    "backfilled": True,
    "_provenance_note": f"auto-row from ensure-row.py, enriched by the improver if it runs",
}

if traded:
    for k in ("result_r", "mfe_r", "mae_r"):
        col = k.replace("_r", "").replace("result", "R")
        if col == "R":
            col = "R"
        v = fill.get(col) or fill.get(k)
        if v is not None:
            try:
                row[k] = round(float(v), 4)
            except (ValueError, TypeError):
                pass
    # fix column names: fills-opus.csv uses R, mfe_R, mae_R
    if row["result_r"] is None and fill.get("R"):
        try: row["result_r"] = round(float(fill["R"]), 4)
        except (ValueError, TypeError): pass
    if row["mfe_r"] is None and fill.get("mfe_R"):
        try: row["mfe_r"] = round(float(fill["mfe_R"]), 4)
        except (ValueError, TypeError): pass
    if row["mae_r"] is None and fill.get("mae_R"):
        try: row["mae_r"] = round(float(fill["mae_R"]), 4)
        except (ValueError, TypeError): pass
    row["exit_reason"] = fill.get("reason")
    # planned target in R
    if fill.get("planned_rr"):
        try: row["planned_tp_r"] = round(float(fill["planned_rr"]), 4)
        except (ValueError, TypeError): pass
    # label
    if row["result_r"] is not None and row["mfe_r"] is not None and row["mae_r"] is not None:
        # inline the same thresholds as label-history.py classify()
        R, mfe, mae = row["result_r"], row["mfe_r"], row["mae_r"]
        if R >= 0.25:
            row["decision_quality"] = "correct" if mae < 0.5 else "early"
        elif mfe >= 0.5:
            row["decision_quality"] = "late"
        elif R <= -0.5:
            row["decision_quality"] = "wrong_side"
        else:
            row["decision_quality"] = "scratch"
else:
    row["decision_quality"] = "no_setup"  # default; the improver can override to "missed" after checking

# read shadow CSV for hindsight data (signals the z-fade fired, whether or not a trade was taken)
shadow_path = config.TE_HOME / f"shadow-{DAY}.csv"
shadow_signals = []
if shadow_path.exists():
    try:
        with open(shadow_path, newline="") as fh:
            for sr in csv.DictReader(fh):
                if sr.get("signal") == "1" and sr.get("hs_R"):
                    try:
                        shadow_signals.append({
                            "bar": sr["bar_utc"],
                            "z": round(float(sr.get("z", 0)), 2),
                            "hs_R": round(float(sr["hs_R"]), 3),
                            "hs_reason": sr.get("hs_reason", ""),
                            "first": sr.get("first_signal") == "1",
                            "runner": sr.get("runner", ""),
                        })
                    except (ValueError, TypeError):
                        pass
    except (OSError, csv.Error):
        pass
if shadow_signals:
    row["shadow_signals"] = len(shadow_signals)
    first = next((s for s in shadow_signals if s["first"]), None)
    row["shadow_first_signal"] = first if first else shadow_signals[0]
    row["shadow_best_R"] = max(s["hs_R"] for s in shadow_signals)
    row["shadow_worst_R"] = min(s["hs_R"] for s in shadow_signals)
    # on a no-trade day, check if any signal would have been profitable (setup_existed hint)
    if not traded:
        best = max(s["hs_R"] for s in shadow_signals)
        if best >= 0.25:
            row["shadow_setup_existed"] = True

# compute reward
try:
    s = reward.score(row, fill)
    row["reward"] = s["total"]
    row["reward_components"] = s["components"]
    row["reward_version"] = s["version"]
    if s.get("notes"):
        row["reward_notes"] = s["notes"]
except Exception as e:
    print(f"reward computation failed: {e}", file=sys.stderr)
    row["reward"] = 0.0
    row["reward_components"] = {}
    row["reward_version"] = reward.VERSION

with open(JL, "a") as fh:
    fh.write(json.dumps(row) + "\n")

print(f"wrote {'traded' if traded else 'no-trade'} row for {DAY}")
