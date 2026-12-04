"""Baseline for the reward (council F8): what the MECHANICAL z-fade rule would have scored on the same London session, with the same
reward.score, so advantage = reward(Opus) - reward(baseline) separates "no edge was available" from "the trader failed".

Path: executor.shadow.replay (the path tests/test_parity proves equals the engine) via scripts/label-history.py::label_day. No reimplementation.
Baseline trade = the FIRST signal of the session (a 1-trade/day runner), model spread, no slippage, flat at session end.
AS-OF: only bars up to session end (+1 bar) are given to the replay, signals use bars closed at the signal time, and the trade is scored only
once its own life is complete; a session still in progress or not covered by the cache is UNCOMPUTABLE, never zero.
UNIT: 35,360 historical signals are NOT independent (max_trades 2, many candidates per session); the honest n is ~2,659 sessions
(first-signal mean about -0.002R; all-signal mean -0.024R). One session's baseline is a noisy draw, not a verdict: judge a MEAN advantage over many days.
"""
from __future__ import annotations

import contextlib
import importlib.util
from pathlib import Path

import pandas as pd

from executor import config, opus_trader, reward, shadow

_LH = None


def _label_history():
    global _LH
    if _LH is None:
        p = Path(__file__).resolve().parent.parent / "scripts" / "label-history.py"
        spec = importlib.util.spec_from_file_location("label_history", p)
        _LH = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_LH)
    return _LH


@contextlib.contextmanager
def _model_spread(intraday, pair):
    """Same spread rule the 10-year labels used (model by UTC hour), so a live day's baseline is commensurable with the history."""
    prof, old = intraday.spread_profile(pair), shadow.spread_for
    shadow.spread_for = lambda day, intr, p, hour, *a, **k: (float(prof[hour]), "model")
    try:
        yield
    finally:
        shadow.spread_for = old


def _no(day, reason):
    return dict(day=str(day), computable=False, reason=reason, traded=None, setup_existed=None, row=None, score=None, version=reward.VERSION)


# A missed setup must have been worth taking, not merely present. Matches label-history.py's `correct` cut.
SETUP_WORTH_R = 0.25


_BARS = {}


def _cached_bars(intraday, pair):
    # shortcut: keyed by pair for the process lifetime, bars refreshed on disk mid-process are not seen, restart to pick them up
    if pair not in _BARS:
        _BARS[pair] = intraday.prepare(pair)["bars"]
    return _BARS[pair]


def baseline_day(day, bars: pd.DataFrame | None = None, intraday=None, long_only: bool | None = None, planned_tp_r: float | None = None) -> dict:
    """{day, computable, reason, traded, setup_existed, n_signals, row, score, version}. `bars` = bid M5 OHLC (default: the cached Dukascopy series)."""
    day = pd.Timestamp(day).date()
    try:
        lh = _label_history()
        intraday = intraday or config.research_import()
        strat = lh.STRATEGY
        if bars is None:
            bars = _cached_bars(intraday, strat["pair"])
        rs, _, te, _ = intraday.windows(strat["session"], day)
        if bars.empty or bars.index[-1] < te - pd.Timedelta(minutes=5):
            return _no(day, f"bars end {bars.index[-1] if len(bars) else 'never'}, session {day} needs bars to {te - pd.Timedelta(minutes=5)}")
        if not len(bars.loc[rs:te]):
            return _no(day, f"no bars inside the {day} session window")
        with _model_spread(intraday, strat["pair"]):
            rows, pending = lh.label_day(bars, day, intraday)
    except Exception as e:                       # degrade honestly: any failure means unknown, never zero
        return _no(day, f"replay failed: {e!r}")
    if not rows:
        return _no(day, "replay produced no entry-window bars (not enough history?)")
    # Only sides the trader may take (source of truth: opus_trader.LONG_ONLY, line 34); the baseline must be a policy the trader could run.
    long_only = opus_trader.LONG_ONLY if long_only is None else long_only
    allsig = [r for r in rows if r["kind"] == "signal"]
    sig = [r for r in allsig if r["side"] > 0 or not long_only]
    skipped = len(allsig) - len(sig)
    first = sig[0] if sig else None              # first allowed-side signal (rows are chronological); label_day's first_signal flag ignores side
    if first is not None and first.get("result_r") is None:
        return _no(day, "first signal's trade is not complete in the data")
    r = dict(day=str(day), traded=bool(first), result_r=first["result_r"] if first else 0.0, mfe_r=first["mfe_r"] if first else None,
             # the z-fade has no target (tgt=False), so give the baseline the target Opus plans (default CONFIRM_RR) and reward.py applies the SAME giveback gate to both
             planned_tp_r=(planned_tp_r if planned_tp_r and planned_tp_r > 0 else opus_trader.CONFIRM_RR) if first else None,
             mae_r=first["mae_r"] if first else None, decision_quality=first["decision_quality"] if first else "no_setup",
             exit_reason=first["exit_reason"] if first else None, hypothesis_status="untested")
    return dict(day=str(day), computable=True, reason="", traded=bool(first), setup_existed=bool(sig), n_signals=len(sig), n_disallowed_skipped=skipped, row=r,
                score=reward.score(r), version=reward.VERSION)


def _decision_total(sc):
    """Score total without the execution-cost component (cost is slippage/spread, not a decision)."""
    return round(sum(v for k, v in sc["components"].items() if k != "cost"), 4)


def advantage(day, learning_row, fill=None, **kw) -> dict:
    """advantage = DECISION gap: reward(Opus) - reward(baseline), both excluding the 'cost' component and both using Opus's planned_tp_r for the giveback gate.
    advantage_incl_cost = the old all-in difference (Opus pays real cost, baseline pays none). None with the reason when either side is unknown. NEVER 0.0 for an unknown baseline."""
    if isinstance(learning_row, dict):
        kw.setdefault("planned_tp_r", learning_row.get("planned_tp_r"))
    b = baseline_day(day, **kw)
    out = dict(day=str(day), baseline=b, opus=None, advantage=None, advantage_incl_cost=None, version=reward.VERSION)
    if learning_row is None:
        out["reason"] = "no learning-data row for this day"
        return out
    out["opus"] = reward.score(learning_row, fill)
    if not b["computable"]:
        out["reason"] = "baseline uncomputable: " + b["reason"]
        return out
    out["advantage"] = round(_decision_total(out["opus"]) - _decision_total(b["score"]), 4)
    out["advantage_incl_cost"], out["reason"] = round(out["opus"]["total"] - b["score"]["total"], 4), ""
    return out


def setup_fact(day, **kw) -> dict:
    """For the wrapper (F13): {"setup_existed": True|False|None, "baseline_total": float|None, "reason": str}. A FACT, not a judgement.
    True  = the mechanical z-fade rule would have entered that session (signals use bars closed at signal time only; as-of honest).
    False = the data covers the whole session and the rule never signalled.
    None  = unknown (cache does not cover the day, replay failed, session in progress): the key must then be ABSENT from the row, never False.
    Opus declining a True day is not automatically wrong; reward.score prices the claim, advantage() shows what the rule would have made."""
    b = baseline_day(day, **kw)
    if not b["computable"]:
        return dict(setup_existed=None, baseline_total=None, reason=b["reason"])
    # A BARE signal is not evidence of a missed setup. The rule signals on 99.7% of sessions (297-session
    # sample) and its own raw edge is about zero (-0.002R over 2,659 sessions), so flagging every signal
    # would turn nearly every honest no-trade day into `missed` at -0.40 and punish correct restraint.
    # Only a signal that WENT ON TO PAY counts as a setup Opus should have taken. +0.25R is the same
    # threshold label-history.py uses to call a trade `correct`, so the two definitions cannot drift.
    paid = b["row"]["result_r"] if isinstance(b.get("row"), dict) else None
    worth = bool(b["setup_existed"]) and isinstance(paid, (int, float)) and paid >= SETUP_WORTH_R
    return dict(setup_existed=worth, baseline_total=b["score"]["total"], reason="",
                signalled=bool(b["setup_existed"]), baseline_result_r=paid, disallowed_signals_skipped=b["n_disallowed_skipped"])
