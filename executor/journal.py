"""Append-only logs: events.jsonl (every decision incl. skips) and fills.csv (one row per completed trade)."""
from __future__ import annotations

import csv
import json
import time
from pathlib import Path

from . import config

FILL_FIELDS = ["day", "side", "signal_bar", "entry_t", "exit_t", "entry", "exit", "reason", "stop_dist", "volume",
               "bid_at_entry", "ask_at_entry", "ref_open_bid", "spread_pips_live", "spread_pips_model", "slip_pips",
               "latency_s", "pips", "dry_run", "risk_pips", "risk_usd", "planned_rr", "R", "mfe_R", "mae_R", "cost_pips", "cost_model_pips"]


FILL_FIELDS_OPUS = FILL_FIELDS + ["tp_dist", "note"]


def event(kind: str, **kw) -> None:
    config.ensure_home()
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "kind": kind, **kw}
    with open(config.EVENTS, "a") as f:
        f.write(json.dumps(rec, default=str) + "\n")


def append_fill(row: dict, path: Path | None = None, fields: list | None = None) -> None:
    config.ensure_home()
    p = path or config.FILLS_CSV
    new = not p.exists()
    with open(p, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields or FILL_FIELDS, extrasaction="ignore")
        if new:
            w.writeheader()
        w.writerow(row)


# Pre-registered review criteria (fixed BEFORE any data, 2026-10-24). Backtest model: ~1.0 pip all-in cost; each extra pip costs ~0.03R
# and the 1-trade/day edge is +0.014R, so the edge is gone at ~1.5 pips all-in.
REVIEW = dict(cost_ok=1.2, cost_fail=1.5, slip_med=0.3, slip_p90=1.0, max_missed=1, min_fills=5)
BREAKEVEN_NOTE = "backtest (1 trade/day): payoff 1.37, breakeven win rate 42.2%, win rate 42.8%, +0.014R/trade; 95% CI includes zero"


def _events(kind: str) -> list[dict]:
    if not config.EVENTS.exists():
        return []
    out = []
    for line in config.EVENTS.read_text().splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("kind") == kind:
            out.append(r)
    return out


def _day_of(e: dict) -> str:
    """UTC day an event belongs to: the signal bar's day when it has one (a pre-start signal is logged later but belongs to its own bar), else the write time."""
    for k in ("bar", "ts"):
        v = str(e.get(k) or "")
        if len(v) >= 10 and v[:4].isdigit():
            return v[:10]
    return ""


def _scored(events: list[dict]) -> list[dict]:
    """Drop dry-run runner events: a virtual runner's late start or missed signal is not evidence about the live demo (events without a mode count)."""
    return [e for e in events if e.get("mode") != "dry"]


def _errata() -> tuple[dict, dict, str]:
    """(excluded_fill_days, availability_miss_days, warning) from errata.json (GATES.md E1). Absent file = no amendments. An unreadable file
    applies NO exclusions (the stricter reading) and says so in the review, so a typo can never quietly hide a miss or a bad fill."""
    if not config.ERRATA.exists():
        return {}, {}, ""
    try:
        d = json.loads(config.ERRATA.read_text())
        return dict(d.get("excluded_fill_days", {})), dict(d.get("availability_miss_days", {})), ""
    except (ValueError, AttributeError, TypeError) as e:
        return {}, {}, f"WARN  errata file unreadable ({e.__class__.__name__}); no exclusions applied, scored as if it were absent"


def _errata_tag() -> str:
    import hashlib
    try:
        return hashlib.sha1(config.ERRATA.read_bytes()).hexdigest()[:8]
    except OSError:
        return "none"


def review(df) -> list[str]:
    """Apply the pre-registered criteria, with the dated errata of GATES.md E1: fills on excluded days are shown but not scored (cost and slippage are
    reported with and without them), and availability misses (errata days, G13 late_start_signal days) use up the missed-signal budget.
    Returns lines; a FAIL means stop, MARGINAL means re-run the backtest with measured costs."""
    import pandas as pd
    R, L = REVIEW, []
    excl, miss_days, warn = _errata()
    if warn:
        L.append(warn)
    if len(df) and "dry_run" in df:                          # virtual (DryBroker) fills are plumbing tests, never broker evidence
        dry = df.dry_run.map(lambda v: str(v).strip().lower() in ("true", "1"))
        if dry.any():
            L.append(f"NOTE  {int(dry.sum())} dry-run fill(s) not scored (virtual fills, no broker cost or slippage)")
        df = df[~dry]
    sp = pd.DataFrame(_events("spread"))
    keep = ~df.day.astype(str).isin(excl) if (excl and len(df) and "day" in df) else pd.Series(True, index=df.index)
    slip_all = df.slip_pips.dropna() if len(df) else pd.Series(dtype=float)
    slip = df.slip_pips[keep].dropna() if len(df) else slip_all
    n_excl = len(slip_all) - len(slip)
    verdicts = []
    if len(sp):
        med = lambda s: max(float(s.median()), 0.0) if len(s) else 0.0
        cost = float(sp.pips.median()) + med(slip)
        v = "PASS" if cost <= R["cost_ok"] else "MARGINAL" if cost <= R["cost_fail"] else "FAIL"
        side = (f"; scored without {n_excl} excluded fill(s), with excluded fills {float(sp.pips.median()) + med(slip_all):.2f} (E1, shown not scored)") if n_excl else ""
        L.append(f"{v}  all-in cost estimate {cost:.2f} pips (median London spread {sp.pips.median():.2f} over {len(sp)} bar samples + median slippage{side}); "
                 f"model 1.00; pass <= {R['cost_ok']}, fail > {R['cost_fail']}")
        verdicts.append(v)
    else:
        L.append("WAIT  no London spread samples yet (run the dry-run first)")
    shown = (f"; with excluded fills median {slip_all.abs().median():.2f} p90 {slip_all.abs().quantile(.9):.2f} (E1, shown not scored)") if n_excl else ""
    if len(slip) >= R["min_fills"]:
        ok = slip.abs().median() <= R["slip_med"] and slip.abs().quantile(.9) <= R["slip_p90"]
        L.append(f"{'PASS' if ok else 'FAIL'}  slippage median {slip.abs().median():.2f} p90 {slip.abs().quantile(.9):.2f} pips (limits {R['slip_med']} / {R['slip_p90']}){shown}")
        verdicts.append("PASS" if ok else "FAIL")
    else:
        L.append(f"WAIT  {len(slip)} fills with slippage so far; need {R['min_fills']}+ to judge fills{shown}")
    days = {str(d): "errata" for d in miss_days}
    late = {_day_of(e) for e in _scored(_events("late_start_signal"))}
    days.update({d: "G13 late start with a signal" for d in late if d})
    runner = [e for e in _scored(_events("missed_signal")) if _day_of(e) not in days]
    missed = len(days) + len(runner)
    detail = f" [runner-logged {len(runner)}; availability days: " + (", ".join(f"{d} ({w})" for d, w in sorted(days.items())) or "none") + "]" if (days or runner) else ""
    L.append(f"{'PASS' if missed <= R['max_missed'] else 'FAIL'}  missed signals {missed} (limit {R['max_missed']}){detail}")
    if excl or miss_days:
        L.append(f"NOTE  errata {_errata_tag()}: fills excluded on {', '.join(sorted(map(str, excl))) or 'no day'}; availability-miss days {', '.join(sorted(map(str, miss_days))) or 'none'}")
    verdicts.append("PASS" if missed <= R["max_missed"] else "FAIL")
    if "FAIL" in verdicts:
        L.append("DECISION: STOP. Do not extend the demo; the broker cost or execution breaks the backtest assumptions.")
    elif "MARGINAL" in verdicts:
        L.append("DECISION: PAUSE. Re-run the backtest with the measured cost before any other change.")
    elif "WAIT" in " ".join(L):
        L.append("DECISION: not enough data yet.")
    else:
        L.append("DECISION: plumbing OK, keep collecting. This says nothing about edge (that needs ~16,700 trades for SE 0.01R).")
    return L


def report(path: Path | None = None, show_pnl: bool = False) -> str:
    """Execution-quality report: realised vs modelled spread, slippage, latency, guardrail skips, pre-registered review. P&L only on request."""
    import pandas as pd
    p = path or config.FILLS_CSV
    L = []
    sp = pd.DataFrame(_events("spread"))
    if len(sp):
        g = sp.groupby("hour").pips
        L.append("London spread by UTC hour (pips): " + "  ".join(f"{int(h)}h med {g.median()[h]:.2f} p90 {g.quantile(.9)[h]:.2f} n={int(g.size()[h])}" for h in g.size().index))
    skips = {k: len(_events(k)) for k in ("skip_spread", "skip_stop_band", "skipped_cap", "missed_signal")}
    L.append("guardrail skips: " + ", ".join(f"{k}={v}" for k, v in skips.items()))
    if not p.exists() or pd.read_csv(p).empty:
        return "\n".join(["no fills yet"] + L + ["REVIEW CRITERIA"] + review(pd.DataFrame(columns=["slip_pips"])))
    df = pd.read_csv(p)
    L.insert(0, f"trades: {len(df)}  (dry-run rows: {int(df.dry_run.astype(bool).sum())})")
    L.append(f"spread at entry (pips): live mean {df.spread_pips_live.mean():.2f}  model mean {df.spread_pips_model.mean():.2f}  "
             f"live - model {(df.spread_pips_live - df.spread_pips_model).mean():+.2f}")
    L.append(f"entry slippage vs backtest assumption (pips, + = worse): mean {df.slip_pips.mean():+.2f}  "
             f"p90 {df.slip_pips.quantile(.9):+.2f}  max {df.slip_pips.max():+.2f}")
    L.append(f"order latency after bar close (s): mean {df.latency_s.mean():.1f}  max {df.latency_s.max():.1f}")
    if "risk_pips" in df:
        L.append(f"1R (3 ATR stop) in pips: median {df.risk_pips.median():.1f} range {df.risk_pips.min():.1f}-{df.risk_pips.max():.1f}; "
                 f"in USD at {df.volume.iloc[0]} lot: median ${df.risk_usd.median():.2f}; planned R:R: {df.planned_rr.iloc[0]}")
    L.append("exit reasons: " + ", ".join(f"{k}={v}" for k, v in df.reason.value_counts().items()))
    if show_pnl:
        L.append(f"P&L (pips, NOT evidence of an edge): total {df.pips.sum():+.1f}  mean/trade {df.pips.mean():+.2f}")
        if "R" in df and df.R.notna().any():
            w, lo = df.R[df.R > 0], df.R[df.R <= 0]
            pay = (w.mean() / -lo.mean()) if len(w) and len(lo) and lo.mean() else float("nan")
            L.append(f"realised R: mean {df.R.mean():+.3f}  win rate {(df.R > 0).mean():.0%}  payoff {pay:.2f}  MFE med {df.mfe_R.median():.2f}R  MAE med {df.mae_R.median():.2f}R  ({BREAKEVEN_NOTE})")
    else:
        L.append("P&L hidden (use --show-pnl); this run is a plumbing test")
    L.append("REVIEW CRITERIA (pre-registered)")
    L += review(df)
    return "\n".join(L)
