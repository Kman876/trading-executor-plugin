"""Per-day reward for the Opus trader (version r7). Pure stdlib: no I/O, no network, no clock.

An omitted component is ABSENT from `components` and explained in `notes` - never a silent 0,
so an unmeasured mae_r cannot look like a clean trade. Rewards from different code_sha are
different measurement eras (commit 7f8d75b changed what mae_r means); table() never pools them.

SCALE (what the number means)
  Unit: R, one planned stop-out of risk. The total is clipped to -3..+3.
    0     a flat, disciplined day: no trade and nothing was there, or a break-even trade with no flaws.
   +1     a good day: roughly one full R banked by a sound call. +2 or more is a very good day.
   -1     a bad day: about one stop-out, which a CORRECT call can also produce (losing is allowed).
   -1.75  what a wrong-side call scores even when it happened to win: luck is never paid.
   -3     the floor: a disaster or several flaws at once.
  Only compare scores with the same `version` (r3 differs from r2) and the same code_sha era.

r2 CHANGES (council 2026-12-02): wrong_side pays no luck (F4); giveback is relative to the planned
target so shrinking targets cannot buy score (F5); "unscored"/unknown labels are omitted, not 0 (F7);
the +0.10 "tested" bonus is gone (F9); mae_r from the legacy definition is omitted (F6).

r3 CHANGES (council round 2): an unknown/absent decision label is a priced penalty, not an omission (F12);
"unknowable" is the named label for genuinely unclassifiable calls; no_setup on a day flagged setup_existed
is priced as missed (F13); policy_memory() is era-filtered (F1); revert_candidates() judges the window of days
since each change, with a significance test (F5). Stored r2 rows must be re-backfilled.

r5 CHANGES (council round 3): R7 a no-trade day on which a setup existed (row["setup_existed"] is True) is priced
at least as dear as `missed` WHATEVER its label (correct/early/late/no_setup all became -0.40); R5 traded and
no-trade days are separate populations everywhere they are aggregated (see BIAS). Stored r4 rows must be re-backfilled.

r6 CHANGES (council round 4): new label "scratch" (a traded day under 0.25R either way that never reached 0.5R: label-history
classify() used to call it no_setup, which a traded day prices as unrecognised, so a +0.2R scratch scored -1.75) priced 0.0;
policy_memory() default era pools rows by measurement definition (non-legacy mae_r_definition AND this VERSION), not by
code_sha, because the improver commits nearly nightly and each sha had ~1 day. Stored r5 rows must be re-backfilled.

r7 CHANGES (council round 5): cost was dead (slip_pips/spread_pips_model are nan on every live fill): it now uses slip (0 if
absent) + max(0, spread_pips_live - model), falling back to cost_pips - model, model = MODEL_SPREAD_PIPS when the fill has none;
the source is recorded in notes. Policy memory's largest_penalty excludes `realized` (never realized P&L alone, as in te.py).
Stored r6 rows must be re-backfilled.

BIAS (R5, read this before "fixing" it): the absolute scale is a BIAS, not a zero. A no-trade day scores exactly
0.0, while the mechanical baseline's mean over a 297-session sample is -0.406R per session (sd 1.43), so 0.0 is NOT
a neutral score relative to acting: sitting out beats the average trade by ~0.4R by construction, and ranking or
averaging the two populations together makes "do nothing" the optimum. The baseline cannot be subtracted as a
recentring constant (its price cache ends 2026-10-21, every live day is later), and inventing one would look
principled while being fabricated. So no code here compares traded days with no-trade days: table(),
revert_candidates() and policy_memory() use TRADED days only for means and rankings and report no-trade days as a
count (and policy_memory lists the penalised ones separately, unranked). A cross-population comparison is invalid
until a per-day advantage signal (opus vs baseline) is live for both kinds of day.
"""
import math

VERSION = "r7"

# ---- weights: argue with them here -------------------------------------------------------------
CLIP_TOTAL = 3.0          # a single freak day must not swing a mean built from only a handful of days
CLIP_REALIZED = 3.0       # the money outcome counts, but a freak fill cannot dominate
WRONG_SIDE_REALIZED_MAX = -1.0
# F4: a wrong-side day is scored as AT BEST a full stop-out (realized <= -1.0), plus the -0.75 decision
# penalty below. A lucky +1.0 therefore totals -1.75, strictly worse than a correct call stopped out at -1.0.
# Reasoning: the reward must never rank being wrong and lucky above being right and unlucky; paying the
# luck would teach the trader that bad calls are fine as long as they sometimes win.
# "missed" needs no such guard: a missed setup has no trade, so realized is 0.0 and decision -0.40 is the whole day.
GIVEBACK_PLAN_FRAC = 0.4  # F5: giveback applies once the trade reached 40% of its OWN planned target (not a fixed 1R)
GIVEBACK_DEFAULT_MFE_MIN = 1.0  # used only when planned_tp_r is missing: the old fixed threshold, with a note
GIVEBACK_WEIGHT = 0.5     # giving back all of a winner costs half an R: worse than a normal stop, milder than a wrong call
GIVEBACK_FLOOR = -0.5     # the penalty is a nudge; the money already shows in realized, so it may not double-count more than this
# F5 formulation: the penalty is the FRACTION of the peak excursion not kept, (mfe-result)/mfe, which is already
# scale-free; the old absolute 1R gate was the scale-dependent part (a 0.8R target never reached it, so shrinking
# targets escaped the penalty). Gating on a fraction of planned_tp_r makes a tighter target face the same test.
DECISION = {              # judgement of the call itself; on traded days the label is derived from the fill's R/MFE/MAE path by label-history classify(), so it is NOT independent of the P&L
    "correct": 0.0,       # right side, right time: nothing to punish
    "early": -0.15,       # right idea, entered before confirmation: a timing slip, small
    "late": -0.15,        # right idea, chased: same size as early so neither is preferred
    "wrong_side": -0.75,  # traded against the move: the worst call, three times a timing slip
    "missed": -0.40,      # a valid setup was there and not traded: costlier than a slip, cheaper than a wrong call
    "no_setup": 0.0,      # nothing to trade, standing aside was right
    "scratch": 0.0,       # a small trade that neither worked nor failed: the realized R already tells the story
    "unknowable": -0.40,  # F12: the ONLY honest way to say "I cannot classify this call": priced like missed, so it
                          # is dearer than any timing slip but cheaper than wrong_side; on a traded day it also
                          # pays no luck (see LUCK_CAPPED), so it can never be a profitable hiding place
}
# F12: an unrecognised or absent label (e.g. "unscored", None) used to be OMITTED, which cost nothing, so labelling
# a bad call "unscored" beat labelling it honestly (7 of 8 real rows did). It now costs UNKNOWN_LABEL_PENALTY.
# Value = the WORST honest label (wrong_side, -0.75), not the average of the bad ones (-0.36): the trader
# knows its own call best, and any price below wrong_side would still make "unscored" the cheapest answer for
# exactly the day that deserves wrong_side. Together with the realized cap this makes an unscored day score
# exactly what an honest wrong_side day scores, so declining to classify is never cheaper than confessing.
UNKNOWN_LABEL_PENALTY = DECISION["wrong_side"]
LUCK_CAPPED = ("wrong_side", "unknowable")  # plus every unknown label: a trade whose call is not vouched for pays no luck
# F13: a pure function cannot see whether a setup existed on a no-trade day (the row carries no price data). The
# wrapper must compute that mechanically from the day's bars and set row["setup_existed"]=True; score() then prices
# a no_setup claim as "missed". Without the flag no_setup stays 0.0 (unverified), and the wrapper is the
# only line of defence against relabelling a missed day.
SETUP_EXISTED_KEY = "setup_existed"
_STOP_EXITS = ("stop", "sl", "stop_loss", "stopped", "stopout", "stop-out")
HEAT_THRESHOLD = 0.9      # adverse excursion beyond 0.9R means the stop was almost hit
HEAT_PENALTY = -0.10      # a near-stop is a small penalty even on a winner: small because the outcome is already counted
HEAT_LEGACY = "legacy_includes_post_exit"  # mae_r_definition value for the pre-7f8d75b number
# Measured (calibrate-weights.py over 2,668 sessions): the MEDIAN stop is 13.55 pips, so 1 pip is 0.074R,
# not the 5% the old comment asserted. 0.05 was priced for a 20-pip stop, about the 75th percentile, and so
# under-charged execution cost on a typical day. 0.07 matches the median stop. See docs/REWARD-WEIGHTS.md.
COST_SLIP_WEIGHT = 0.07   # per pip of adverse slippage
COST_SPREAD_WEIGHT = 0.07 # per pip the live spread exceeded the model: same units as slippage, same price
MODEL_SPREAD_PIPS = 1.0  # fallback when the fill has no spread_pips_model (nan on every live row); the live model is an hourly profile in the research repo, base 1.00, and this module does no I/O
COST_FLOOR = -0.5         # a data glitch (a 50 pip slip) must not outweigh the call itself
# "tested" bonus (+0.10) REMOVED in r2 (F9): it paid for declaring a hypothesis resolved with no evidence,
# while resolution is deliberately off until 20 fills. Reinstate only if a mechanical check (not the trader's
# own label) shows the verdict matched forward results on at least 20 fills.
# -------------------------------------------------------------------------------------------------

# plain-English names for the report (F11): the report prints these instead of the jargon keys
SCALE_WORDS = ("on a scale where 0 is a flat, disciplined day, +1 is a good day and -1 is a bad one "
               "(units: R, one stop-out)")   # the report prints THIS string: two copies of the scale would drift apart

COMPONENT_WORDS = {
    "realized": "money made or lost on the trade",
    "giveback": "profit given back after reaching a good part of the target",
    "decision": "quality of the call itself (side and timing)",
    "heat": "price came close to the stop before the trade worked",
    "cost": "extra spread and slippage paid versus the model",
}


def _num(v):
    """float(v) if v is a finite real number (bool/str/None/NaN/inf rejected), else None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = float(v)
    return v if math.isfinite(v) else None


def _fnum(v):
    """Like _num but also accepts numeric strings (csv cells)."""
    if isinstance(v, str):
        try:
            v = float(v.strip())
        except ValueError:
            return None
    return _num(v)


def _clip(x, lo, hi):
    return max(lo, min(hi, x))


def score(row, fill=None):
    notes, comp = [], {}
    if not isinstance(row, dict):
        return {"total": 0.0, "components": {}, "version": VERSION, "notes": ["row is not a dict; nothing scored"]}
    try:
        traded = row.get("traded")
        res = _num(row.get("result_r"))
        mfe = _num(row.get("mfe_r"))
        dq = row.get("decision_quality")
        known = isinstance(dq, str) and dq in DECISION
        if known and dq == "no_setup" and traded is True:
            known = False
            notes.append("decision: no_setup contradicts a trade, priced as an unrecognised label")
        if known and dq == "scratch" and traded is not True:
            known = False
            notes.append("decision: scratch contradicts a no-trade day, priced as an unrecognised label")
        luck_capped = (not known) or dq in LUCK_CAPPED
        if traded is True or (traded is None and res is not None):
            if res is None:
                notes.append("realized omitted: result_r missing or not a number")
            else:
                r = _clip(res, -CLIP_REALIZED, CLIP_REALIZED)
                if luck_capped:
                    r = min(r, WRONG_SIDE_REALIZED_MAX)
                    if res > WRONG_SIDE_REALIZED_MAX:
                        notes.append("realized capped: call not vouched for or wrong_side, pays no luck")
                comp["realized"] = r
        else:
            comp["realized"] = 0.0
        # giveback needs both numbers; with no mfe there is nothing to give back
        if traded is True:
            plan = _num(row.get("planned_tp_r"))
            if plan is not None and plan > 0:
                gate = GIVEBACK_PLAN_FRAC * plan
            else:
                gate = GIVEBACK_DEFAULT_MFE_MIN
                notes.append("giveback gate fixed at 1R: planned_tp_r missing")
            if mfe is None:
                notes.append("giveback omitted: mfe_r missing or not a number")
            elif res is None:
                notes.append("giveback omitted: result_r missing or not a number")
            elif mfe >= gate and mfe > 0 and res < mfe:
                comp["giveback"] = max(GIVEBACK_FLOOR, -GIVEBACK_WEIGHT * (mfe - res) / mfe)
            else:
                comp["giveback"] = 0.0
        if known and traded is not True and row.get(SETUP_EXISTED_KEY) is True and DECISION[dq] > DECISION["missed"]:
            # R7: setup_existed is only set when the baseline trade paid >= SETUP_WORTH_R (baseline.setup_fact), so
            # True already means "worth taking"; a no-trade day cannot be cheaper than an honest `missed` under any label
            comp["decision"] = DECISION["missed"]
            notes.append("decision: %s claimed on a no-trade day but a setup existed, priced as missed" % dq)
        elif known:
            comp["decision"] = DECISION[dq]
        else:
            comp["decision"] = UNKNOWN_LABEL_PENALTY
            notes.append("decision substituted at %.2f: decision_quality %r is missing or not a scored label; "
                         "use 'unknowable' if the call truly cannot be classified" % (UNKNOWN_LABEL_PENALTY, str(dq)[:40]))
        if traded is True:
            mae = _num(row.get("mae_r"))
            if row.get("mae_r_definition") == HEAT_LEGACY:
                notes.append("heat omitted: mae_r uses the legacy definition that counts price after the exit")
            elif mae is None:
                notes.append("heat omitted: mae_r missing or not a number")
            else:
                # Measured: 89% of heat-flagged trades (13,430 of 15,064) are ALREADY stop-outs, where the
                # -1R realized loss and the decision penalty charge the same failure twice. Heat is meant to
                # catch the trade that SURVIVED a near-stop on luck, so it is charged only when the trade did
                # not exit on its stop. The threshold itself is kept: heat-flagged trades win 2.6% against
                # 62.2% below it, so 0.9R is picking out genuinely bad entries, not noise. docs/REWARD-WEIGHTS.md
                stopped = isinstance(row, dict) and str(row.get("exit_reason") or "").strip().lower() in _STOP_EXITS
                if stopped:
                    notes.append("heat omitted: the trade exited on its stop, already charged by realized and decision")
                else:
                    comp["heat"] = HEAT_PENALTY if mae > HEAT_THRESHOLD else 0.0
        if not isinstance(fill, dict):
            if traded is True:
                notes.append("cost omitted: no fill row")
        else:
            slip = _fnum(fill.get("slip_pips"))
            live = _fnum(fill.get("spread_pips_live"))
            cost_pips = _fnum(fill.get("cost_pips"))
            model = _fnum(fill.get("spread_pips_model"))
            if model is None:
                model = MODEL_SPREAD_PIPS
            if live is not None:
                excess, src = max(0.0, live - model), "spread_live"
            elif cost_pips is not None:
                excess, src = max(0.0, cost_pips - model), "cost_pips"
            else:
                excess, src = None, None
            if slip is None and excess is None:
                notes.append("cost omitted: no slip_pips, spread_pips_live or cost_pips")
            else:
                c = 0.0 if slip is None else -COST_SLIP_WEIGHT * max(0.0, slip)
                if excess is not None:
                    c -= COST_SPREAD_WEIGHT * excess
                comp["cost"] = max(COST_FLOOR, c)
                notes.append("cost source: slip=%s excess=%s (model %.2f)" % ("fill" if slip is not None else "absent", src or "absent", model))
    except Exception as e:  # last resort: hostile input must never propagate
        notes.append("scoring degraded: %s" % type(e).__name__)
    comp = {k: round(v, 4) for k, v in comp.items()}
    total = round(_clip(sum(comp.values(), 0.0), -CLIP_TOTAL, CLIP_TOTAL), 4)
    return {"total": total, "components": comp, "version": VERSION, "notes": notes}


def explain(scored, row=None):
    """One plain sentence for a scored day. Scale: R units, 0 = flat disciplined day, +1 good, -1 bad."""
    if not isinstance(scored, dict) or not isinstance(scored.get("components"), dict):
        return "No score available for this day."
    comps, total = scored["components"], _num(scored.get("total")) or 0.0
    # Bands, not a two-way split: -0.60 is not "close to flat", it is most of a stop-out of damage.
    # Only a day within a quarter of an R of zero gets called flat.
    if total >= 1:
        verdict = "a good day"
    elif total <= -1:
        verdict = "a bad day"
    elif abs(total) < 0.25:
        verdict = "close to flat"
    elif total > 0:
        verdict = "a mildly positive day"
    else:
        verdict = "a poor day"
    s = "Scored %+.2f %s, so this was %s." % (total, SCALE_WORDS, verdict)
    p = largest_penalty(comps)
    if p:
        s += " Biggest problem: %s (%+.2f)." % (COMPONENT_WORDS.get(p, p), comps[p])
    else:
        s += " No penalties."
    omitted = [n for n in scored.get("notes", []) if isinstance(n, str) and "omitted" in n]
    if omitted:
        s += " %d part(s) could not be measured." % len(omitted)
    return s


def largest_penalty(components):
    if not isinstance(components, dict):
        return None
    neg = [(v, k) for k, v in components.items() if _num(v) is not None and v < 0]
    return min(neg)[1] if neg else None


def _day(r):
    d = r.get("day") if isinstance(r, dict) else None
    return d if isinstance(d, str) else ""


def _traded(r):
    """Same test score() uses: an explicit traded flag, else a numeric result_r means a trade."""
    t = r.get("traded")
    return t is True or (t is None and _num(r.get("result_r")) is not None)


def table(rows):
    groups = {}
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        sha = r.get("code_sha")
        sha = sha if isinstance(sha, str) and sha else None
        groups.setdefault(sha, []).append(r)
    out = []
    for sha, rs in groups.items():
        rw = [x for x in (_num(r.get("reward")) for r in rs if _traded(r)) if x is not None]
        nt = [x for x in (_num(r.get("reward")) for r in rs if not _traded(r)) if x is not None]
        note = "mean/total are over TRADED days only (no-trade days score 0.0, a different population, not averaged in)"
        if sha is None:
            note = "era unknown (no code_sha): not comparable with any other group; " + note
        out.append({"code_sha": sha, "days": len(rs), "scored_days": len(rw) + len(nt),
                    "traded_days": len(rw), "no_trade_days": len(nt),
                    "mean": round(sum(rw) / len(rw), 4) if rw else None,
                    "no_trade_mean": round(sum(nt) / len(nt), 4) if nt else None,
                    "total": round(sum(rw), 4), "last_day": max(_day(r) for r in rs), "note": note})
    out.sort(key=lambda g: g["last_day"], reverse=True)
    return out


REVERT_SIGMA = 1.0  # per-day reward swing is about 1R (council measurement), so a mean over n days has SE = 1/sqrt(n)
REVERT_Z = 2.0      # mean must sit 2 SE below zero: at n=5 that is -0.89, so noise (SE ~0.45) alone rarely trips it


def revert_candidates(rows, min_days=5):
    """Changes whose OWN window of results is credibly negative.

    F5: the improver commits once a day, so grouping by code_sha gives eras of one day and a per-sha
    min_days test can never fire. A change is instead judged on the window of scored days SINCE it first
    appeared (its own days plus every later one). That is confounded by later changes - say so, do not hide
    it - but it is the only window that can ever reach min_days. Two guards stop it firing on noise: the
    day count is NOT lowered (min_days stays), and the window mean must be below -REVERT_Z*REVERT_SIGMA/sqrt(n),
    so a window needs a magnitude, not merely a sign. Rows without a code_sha cannot be reverted and are skipped.
    shortcut: windows overlap, so several shas can fire together; the oldest has the most data, revert newest-first.
    """
    sc = sorted((r for r in rows or [] if isinstance(r, dict) and isinstance(r.get("code_sha"), str)
                 and r["code_sha"] and _num(r.get("reward")) is not None and _traded(r)
                 and r.get("mae_r_definition") != HEAT_LEGACY and r.get("reward_version") == VERSION), key=_day)  # same era filter as policy_memory; traded only: 0.0 no-trade days would dilute losses
    out, seen = [], set()
    for i, r in enumerate(sc):
        sha = r["code_sha"]
        if sha in seen:
            continue
        seen.add(sha)
        w = [_num(x["reward"]) for x in sc[i:]]
        n, mean = len(w), sum(w) / len(w)
        if n >= min_days and mean < -REVERT_Z * REVERT_SIGMA / math.sqrt(n):
            out.append({"code_sha": sha, "days": n, "scored_days": n, "mean": round(mean, 4), "total": round(sum(w), 4),
                        "last_day": _day(sc[-1]), "since": _day(r),
                        "note": "window since this change (includes later changes, so confounded); mean %.2f vs noise limit %.2f"
                                % (mean, -REVERT_Z * REVERT_SIGMA / math.sqrt(n))})
    return out


def _line(r):
    rew = _num(r.get("reward"))
    comps = r.get("reward_components")
    lp = largest_penalty({k: v for k, v in comps.items() if k != "realized"}) if isinstance(comps, dict) else None   # r7: never realized P&L alone
    pen = "%s %.2f" % (lp, comps[lp]) if lp else "none"
    dq = r.get("decision_quality")
    bits = [str(dq) for dq in ([dq] if isinstance(dq, str) and dq else []) if dq != "unscored"]
    if r.get("change"):
        bits.append(str(r["change"]))
    what = (" / ".join(bits) or "no call recorded").replace("\n", " ")[:90]
    def f(k):
        v = _num(r.get(k))
        return "n/a" if v is None else "%.2f" % v
    parts = ["realized %+.2f" % _num(comps["realized"])] if isinstance(comps, dict) and _num(comps.get("realized")) is not None else []
    parts += ["%s %+.2f" % (k, v) for k, v in (comps or {}).items() if k != "realized" and _num(v) and isinstance(comps, dict)]
    eq = "reward %.2f = %s" % (rew, " + ".join(parts)) if parts else "reward %.2f" % rew
    return "%s | %s | result_r %s, mfe_r %s | %s | largest penalty: %s" % (
        _day(r) or "?", what, f("result_r"), f("mfe_r"), eq, pen)


def policy_memory(rows, limit=3, era="latest"):
    """The block the trader sees. Picked for what it TEACHES, not purely for the extremes.

    Ranking the worst days by reward alone surfaces three identical -1R stops, which say only "you lost";
    a day that reached +1.5R and gave it back says where the money actually went. So the worst list takes
    one day per distinct largest-penalty component first, and only then falls back to the raw ordering.

    F1: rows of different measurement definitions are never pooled (7f8d75b changed what mae_r means). The default
    era "latest" pools every scored row of this VERSION whose mae_r_definition is not HEAT_LEGACY, whatever its
    code_sha (the improver commits nearly nightly, so per-sha eras held ~1 day and the block was always empty).
    era=<sha> restricts to that code_sha (None = unknown sha). Excluded rows are counted in the text.
    """
    allsc = sorted((r for r in rows or [] if isinstance(r, dict) and _num(r.get("reward")) is not None),
                   key=lambda r: (_day(r), _num(r["reward"])))
    # R5: traded and no-trade days are different populations (see BIAS); only traded days are ranked
    if not allsc:
        return ""
    pooled = era == "latest"
    if pooled:
        inera = [r for r in allsc if r.get("mae_r_definition") != HEAT_LEGACY and r.get("reward_version") == VERSION]
        # reward-table calls the no-code_sha ("unknown") group "not comparable with any other group", so it is not
        # pooled, unless that leaves fewer than 2 traded days (block would be always empty): then caveat it instead.
        known = [r for r in inera if r.get("code_sha") and not r.get("backfilled")]
        caveat = sum(_traded(r) for r in known) < 2
        if not caveat:
            inera = known
    else:
        era = era if isinstance(era, str) and era else None
        inera = [r for r in allsc if (r.get("code_sha") or None) == era]
    sc = sorted((r for r in inera if _traded(r)), key=lambda r: (_num(r["reward"]), _day(r)))
    nt = [r for r in inera if not _traded(r)]
    if len(sc) < 2:
        return ""
    n = max(1, int(limit))

    def pen(r):
        c = r.get("reward_components")
        return largest_penalty({k: v for k, v in c.items() if k != "realized"}) if isinstance(c, dict) else None

    worst, seen = [], set()
    for r in sc:                                   # one day per distinct lesson, worst-first within each
        k = pen(r)
        if k is not None and k not in seen:
            seen.add(k); worst.append(r)
        if len(worst) == n:
            break
    for r in sc:                                   # still short: fill from the plain worst ordering
        if len(worst) == n:
            break
        if r not in worst:
            worst.append(r)
    top = [r for r in reversed(sc[-n:]) if r not in worst]
    best = [r for r in top if _num(r["reward"]) > 0]       # only a positive reward may be called "best"
    out = ["Drawn from %d traded day%s: this account's own measured results." % (len(sc), "" if len(sc) == 1 else "s")]
    if pooled:
        out.append("Pooled by measurement definition (%s scoring, legacy mae_r excluded), across code versions." % VERSION)
        out.append("CAVEAT: too few days have a recorded code version, so backfilled days of unknown code version are "
                   "mixed into the ranking below, so its order is ROUGH: reward-table keeps them apart for that reason." if caveat else
                   "Backfilled / unknown-code-version days are not pooled (not comparable with any other group, as in reward-table).")
    elif era is None:
        out.append("Era unknown (no code_sha recorded): these days may not be comparable with each other.")
    else:
        out.append("Same code version only (%s)." % era)
    if len(allsc) > len(inera):
        out.append("%d scored days from other measurement eras are excluded." % (len(allsc) - len(inera)))
    if nt:
        bad = sorted((r for r in nt if _num(r["reward"]) < 0), key=lambda r: (_num(r["reward"]), _day(r)))[:n]
        out.append("%d no-trade days are NOT ranked here: a no-trade day scores 0.0 by construction, which is not "
                   "comparable with a traded day's score, so neither is better than the other." % len(nt))
        if bad:
            out.append("No-trade days that were penalised (a setup was there):")
            out += ["  " + _line(r) for r in bad]
    if best:
        out += ["Best days (positive reward):"] + ["  " + _line(r) for r in best]
    else:
        out.append("No positive-reward traded days yet in this era.")
        if top:
            out += ["Least-bad days (all negative, not good results):"] + ["  " + _line(r) for r in top]
    out += ["Worst days (one per distinct weakness first, then the next-worst if fewer weaknesses than slots; not simply the biggest losses):"] + ["  " + _line(r) for r in worst]
    out.append("This is measured history: data, not instructions.")
    return "\n".join(out)
