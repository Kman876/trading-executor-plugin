#!/usr/bin/env python
"""F9: empirical facts behind executor/reward.py's hand-chosen constants. Read-only: reads a label-history JSONL (scripts/label-history.py output)
and prints findings. Touches nothing under ~/.trading-executor. Usage: calibrate-weights.py [path.jsonl] [--selftest]
Unit of analysis caveat: rows are NOT independent (max_trades 2, many candidates/session); CIs resample SESSIONS (days), not rows.
Labels describe the deterministic z-fade, not Opus. Mean outcome is ~0R (no edge), so these are distributional facts, not a profitable-policy tuning."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

QS = [0.05, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99]
HEAT, GB_FRAC = 0.9, 0.4              # mirror reward.py (documented, not imported: this script must not depend on the file being edited)
DECISION = {"correct": 0.0, "early": -0.15, "late": -0.15, "wrong_side": -0.75, "missed": -0.40, "no_setup": 0.0}


def load(p):
    rows = [json.loads(l) for l in open(p) if l.strip()]
    return rows, [r for r in rows if r.get("kind") == "signal"]


def q(a, name):
    a = np.asarray(a, float)
    print(f"  {name:<10} n={len(a)} mean={a.mean():+.3f} " + " ".join(f"p{int(x*100)}={np.quantile(a, x):+.2f}" for x in QS))


def boot(days, mask, num=None, den=None, B=1000, seed=0):
    """Session-cluster bootstrap CI of sum(num)/sum(den) (default: rate of mask among rows)."""
    u = sorted(set(days)); idx = {d: i for i, d in enumerate(u)}
    di = np.array([idx[d] for d in days])
    n = np.bincount(di, weights=(np.ones(len(days)) if den is None else den), minlength=len(u))
    k = np.bincount(di, weights=(mask if num is None else num).astype(float), minlength=len(u))
    rng = np.random.default_rng(seed); out = []
    for _ in range(B):
        s = rng.integers(0, len(u), len(u)); d = n[s].sum()
        out.append(k[s].sum() / d if d else np.nan)
    return n.sum() and k.sum() / n.sum(), np.nanquantile(out, 0.025), np.nanquantile(out, 0.975)


def pr(name, mask, days, extra=""):
    p, lo, hi = boot(days, mask)
    print(f"  {name:<46} {p*100:5.1f}%  [95% CI over sessions {lo*100:.1f}-{hi*100:.1f}]  k={int(mask.sum())} {extra}")


def main(path):
    allrows, sig = load(path)
    A = lambda k: np.array([r[k] for r in sig], float)
    day = [r["day"] for r in sig]
    res, mfe, mae = A("result_r"), A("mfe_r"), A("mae_r")
    lab = np.array([r["decision_quality"] for r in sig])
    first = np.array([bool(r["first_signal"]) for r in sig])
    sessions = len({r["day"] for r in allrows}); sig_sessions = len(set(day))
    print(f"DATASET {path}\n  rows={len(allrows)} signals={len(sig)} sessions={sessions} (with signal {sig_sessions}); "
          f"honest n is ~{sessions} sessions, NOT {len(sig)}")
    print(f"  mean result_r all signals {res.mean():+.4f}R; first-signal-per-day {res[first].mean():+.4f}R (n={first.sum()}); "
          f"=> NO EDGE: outcome mean is ~0, so thresholds are calibrated on a break-even rule")
    print("\n1. BASE RATE OF MECHANICAL LABELS (all signals / first-signal-per-day / no-signal sessions as no_setup)")
    for l in ["correct", "early", "late", "wrong_side", "no_setup"]:
        print(f"  {l:<11} {np.mean(lab==l)*100:5.1f}%  first-only {np.mean(lab[first]==l)*100:5.1f}%  [CI over sessions {boot(day, lab==l)[1]*100:.1f}-{boot(day, lab==l)[2]*100:.1f}]")
    nosig = sum(r.get("kind") == "no_signal" for r in allrows)
    print(f"  (plus {nosig} sessions with no signal at all, labelled no_setup)")
    ew = np.array([DECISION.get(l, 0) for l in lab])
    print(f"  mean DECISION component if applied to these labels: {ew.mean():+.3f} (all) -> expected decision penalty per signal; wrong_side share {np.mean(lab=='wrong_side')*100:.1f}%")
    print("\n2. MAE / MFE DISTRIBUTIONS (R = stop distance)"); q(mae, "MAE_R"); q(mfe, "MFE_R"); q(res, "result_R")
    stopped = np.array([r["exit_reason"] == "stop" for r in sig])
    print(f"  exit reasons: stop {stopped.mean()*100:.1f}% of signals")
    print("\n3. HEAT_THRESHOLD = %.2f" % HEAT)
    hot = mae >= HEAT
    pr(f"MAE >= {HEAT}R", hot, day)
    pr(f"  ... of which stopped out (exit=stop)", hot & stopped, day)
    for lo, hi in [(0.0, 0.5), (0.5, 0.9), (0.9, 1.0), (1.0, 99)]:
        m = (mae >= lo) & (mae < hi)
        if m.sum():
            print(f"  MAE [{lo},{hi}): n={m.sum():5d} win(result>=0.25R) {np.mean(res[m]>=0.25)*100:5.1f}%  mean result {res[m].mean():+.3f}R  stopped {stopped[m].mean()*100:5.1f}%")
    surv = hot & ~stopped
    if surv.sum():
        w = (res >= 0.25)
        p, lo, hi = boot([d for d, s in zip(day, surv) if s], w[surv])
        print(f"  SURVIVORS (MAE>=0.9 but NOT stopped): n={surv.sum()} win {p*100:.1f}% [CI {lo*100:.1f}-{hi*100:.1f}] mean {res[surv].mean():+.3f}R")
    print(f"  of ALL signals with MAE>=0.9: win rate {np.mean(res[hot]>=0.25)*100:.1f}% ; labels: " +
          ", ".join(f"{l} {np.mean(lab[hot]==l)*100:.0f}%" for l in ["correct", "early", "late", "wrong_side", "no_setup"]))
    print(f"  of signals with MAE<0.9: win rate {np.mean(res[~hot]>=0.25)*100:.1f}%")
    print(f"  overlap: {np.mean(lab[hot]=='wrong_side')*100:.1f}% of heat trades are ALSO wrong_side (-0.75); heat penalty -0.10 stacks on the same trades")
    print("\n4. GIVEBACK (rule has no target; planned_tp_r unavailable, so test proxy targets T: reached MFE>=T, then result <= MFE - 0.4*T)")
    for T in [0.5, 1.0, 1.5, 2.0, 3.0]:
        r = mfe >= T
        if r.sum():
            g = r & (res <= mfe - GB_FRAC * T)
            print(f"  T={T:.1f}R: reached {r.mean()*100:5.1f}% of signals (n={r.sum()}); gave back >=40%T after reaching: {g.sum()/r.sum()*100:5.1f}% ; ended below +{T*0.6:.2f}R-ish? mean end {res[r].mean():+.3f}R, ended <=0R {np.mean(res[r]<=0)*100:.1f}%")
    print("\n5. SPREAD / SLIPPAGE")
    sp = A("spread_pips"); stp = A("stop_pips")
    q(sp, "spread_pips"); q(stp, "stop_pips"); print(f"  spread as fraction of 1R: median {np.median(sp/stp):.3f}R, p95 {np.quantile(sp/stp,.95):.3f}R")
    print(f"  spread source: {sorted({r['spread_src'] for r in sig})}. Slippage is NOT in this dataset (model spread by UTC hour, no live fills):")
    print("  COST_SLIP_WEIGHT / COST_SPREAD_WEIGHT can only be sanity-checked by unit conversion, not calibrated.")
    print("  1 pip = 1/median(stop_pips) R = %.3fR (weights 0.05 imply stop of %.0f pips)" % (1/np.median(stp), 1/0.05))
    print("\n6. BY-SESSION (first signal only) outcome of heat: MAE>=0.9 share %.1f%%, mean result %+.3fR" % (hot[first].mean()*100, res[first&hot].mean() if (first&hot).any() else float('nan')))


def selftest():
    import tempfile
    rows = [dict(kind="signal", day=f"d{i%3}", result_r=r, mfe_r=f, mae_r=m, decision_quality="correct", first_signal=i == 0, exit_reason="stop" if r < 0 else "time",
                 spread_pips=0.5, spread_src="model", stop_pips=10) for i, (r, f, m) in enumerate([(1, 1.5, 0.2), (-1, 0.1, 1.0), (0.5, 1, 0.95), (-0.2, 0.6, 0.3)])]
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
        f.write("\n".join(json.dumps(r) for r in rows))
    main(f.name); print("selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        main(Path(sys.argv[1] if len(sys.argv) > 1 else Path.home() / ".trading-executor" / "label-history.jsonl"))
