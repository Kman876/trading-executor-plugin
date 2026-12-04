#!/usr/bin/env python3
"""Score every day in learning-data.jsonl, and add a row for each historical fill that has none.

The reward table is only a credit-assignment tool if it has more than one row in it, so the seven fills that
predate the structured schema are written here as backfilled rows. What was never measured stays null: mae_r
and code_sha are null on a backfilled row (commit 7f8d75b changed what mae_r MEANS, so copying the old column
across would pool two different measurements), and `backfilled: true` says so in the data itself.

Idempotent: re-running rewrites the reward fields from the current reward.py and leaves everything else alone.
Writes a .bak-rewards copy of the file before the first change.
"""
import csv, json, os, shutil, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from executor import reward  # noqa: E402

TE = Path(os.environ.get("TE_HOME", Path.home() / ".trading-executor"))   # honour TE_HOME so the tests never touch the real trading files
JL = TE / "improve" / "learning-data.jsonl"
FILLS = TE / "fills-opus.csv"
num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)


def fills_by_day():
    try:
        rows = list(csv.DictReader(open(FILLS)))
    except OSError:
        return {}
    out = {}
    for r in rows:   # FIRST non-dry-run fill per day, matching the wrapper (cron/te-improve.sh uses f[0])
        if r.get("day") and str(r.get("dry_run", "")).strip() != "True":
            out.setdefault(r["day"], r)
    return out


def f(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if x != x else round(x, 4)          # NaN -> None


def mechanical_label(result_r, mfe_r):
    """The price-only label for a historical day, using scripts/label-history.py's definitions so the two cannot drift.

    These rows were never judged as-of, and leaving them "unscored" is NOT the honest default: since r3 an unknown
    label at -0.75 AND caps realized at -1.0, which turned the real 2026-11-17 target-hit (+1.63R) into -1.76 and
    would have taught the trader that its best day was its worst. That cap exists to stop a LIVE agent dodging
    classification; it must not be charged against history nobody classified.

    mae_r is null for every backfilled row (pre-7f8d75b it measured something else), so `correct` and `early` cannot
    be separated - they differ only by MAE. Where that is ambiguous we take `early` (-0.15), the WORSE of the two,
    so missing data can never flatter the record. Labels that need only result_r and mfe_r are exact.
    """
    if result_r is None:
        return "unknowable"            # a named label with its own stated cost, never an absence
    if mfe_r is None:
        return "unknowable"
    if result_r >= 0.25:
        return "early"                 # correct|early undecidable without mae_r; take the worse
    if mfe_r >= 0.5:
        return "late"                  # it was in profit and did not keep it
    if result_r <= -0.5:
        return "wrong_side"            # lost real money and never went in favour
    return "scratch"                   # small result, never in profit: same as label-history classify()


def load_classify():
    """label-history.py's own thresholds + classify(), lifted by AST exactly like cron/te-improve.sh R6 (no pandas import, no drift)."""
    import ast
    src = (Path(__file__).resolve().parent / "label-history.py").read_text()
    keep = [n for n in ast.parse(src).body if (isinstance(n, ast.Assign) and "WIN_R" in ast.unparse(n.targets[0]))
            or (isinstance(n, ast.FunctionDef) and n.name == "classify")]
    ns = {}
    exec(compile(ast.Module(keep, []), "label-history.py", "exec"), ns)
    return ns["classify"]


def relabel(r, fl):
    """Traded row with a fill: decision_quality from the fill's R/mfe_R/mae_R, same inputs as the wrapper's R6 check."""
    if not r.get("traded") or not fl:
        return
    cells = [f(fl.get(k)) for k in ("R", "mfe_R", "mae_R")]
    new = "unknowable" if None in cells else load_classify()(*cells)
    if r.get("decision_quality") != new:
        r["decision_quality_prev"] = r.get("decision_quality")
        r["decision_quality"] = new
        r["decision_quality_source"] = "fill_classify"


def row_from_fill(day, fl):
    """A fill with no structured row: record what the csv actually proves and nothing more."""
    return {
        "day": day, "traded": True, "result_r": f(fl.get("R")), "exit_reason": fl.get("reason") or None,
        "mfe_r": f(fl.get("mfe_R")), "mae_r": None,       # pre-7f8d75b mae_R is a different measurement; not carried over
        "decision_quality": mechanical_label(f(fl.get("R")), f(fl.get("mfe_R"))),
        "decision_quality_source": "mechanical_backfill",   # price-only, never a judgement anyone made at the time
        "hypothesis": None, "hypothesis_status": "untested",
        "sources": [], "change": None, "code_sha": None,
        "planned_tp_r": f(fl.get("planned_rr")), "backfilled": True,
        "_provenance_note": "backfilled from fills-opus.csv; mae_r and code_sha were never recorded for this day "
                            "and are null rather than guessed; decision_quality was never judged as-of",
    }


def main():
    fills = fills_by_day()
    lines = JL.read_text().splitlines() if JL.exists() else []
    rows, keep = [], []
    for ln in lines:
        if not ln.strip():
            continue
        try:
            o = json.loads(ln)
        except ValueError:
            keep.append(ln)                            # unparseable: never silently dropped
            continue
        (rows if isinstance(o, dict) and o.get("day") else keep).append(o if isinstance(o, dict) else ln)

    have = {r["day"] for r in rows}
    added = [row_from_fill(d, fl) for d, fl in sorted(fills.items()) if d not in have]
    rows += added

    for r in rows:
        # heat is only meaningful under the post-7f8d75b definition. A row carrying mae_r_corrected exists
        # precisely because its mae_r was superseded, so it is flagged legacy and heat is omitted rather
        # than charged on a number that measured price AFTER the position closed (council F6).
        if "mae_r_definition" not in r:
            if r.get("mae_r_corrected") is not None:
                r["mae_r_definition"] = "legacy_includes_post_exit"
            elif r.get("mae_r") is not None:
                r["mae_r_definition"] = "post_exit_excluded"

    for r in rows:
        # Legacy rows written before the mechanical labeller carry "unscored". Since r3 that is priced as an
        # unknown label (-0.75 plus the realized cap), which is the right price for a LIVE agent refusing to
        # classify and the wrong price for history nobody ever classified. Upgrade them from price alone.
        if r.get("backfilled") and r.get("decision_quality") in (None, "", "unscored"):
            r["decision_quality"] = mechanical_label(r.get("result_r"), r.get("mfe_r"))
            r["decision_quality_source"] = "mechanical_backfill"

    before = {r["day"]: (r.get("decision_quality"), r.get("reward")) for r in rows}
    for r in rows:
        relabel(r, fills.get(r["day"]))

    for r in rows:
        s = reward.score(r, fills.get(r["day"]))
        r["reward"], r["reward_components"], r["reward_version"] = s["total"], s["components"], s["version"]
        if s.get("notes"):
            r["reward_notes"] = s["notes"]

    rows.sort(key=lambda r: r["day"])
    if JL.exists() and not (JL.parent / "learning-data.jsonl.bak-rewards").exists():
        shutil.copy2(JL, JL.parent / "learning-data.jsonl.bak-rewards")
    JL.parent.mkdir(parents=True, exist_ok=True)
    out = [json.dumps(r, ensure_ascii=False) for r in rows] + [k if isinstance(k, str) else json.dumps(k) for k in keep]
    JL.write_text("\n".join(out) + "\n")
    print("rows: %d (%d added from fills-opus.csv), all scored with reward %s" % (len(rows), len(added), reward.VERSION))
    for r in rows:
        b = before.get(r["day"], (None, None))
        print("  %s  %s -> %s  reward %s -> %+7.4f  %s" % (r["day"], b[0], r.get("decision_quality"), b[1], r["reward"], reward.largest_penalty(r["reward_components"]) or "no penalty"))


if __name__ == "__main__":
    main()
