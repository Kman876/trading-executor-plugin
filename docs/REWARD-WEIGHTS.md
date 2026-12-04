# Reward constants: what the data says (council F9)

Evidence script: `scripts/calibrate-weights.py` (read-only, re-runnable). Dataset: `scripts/label-history.py` over the cached Dukascopy USDJPY M5 history:
35,360 signals + 9 no-signal sessions over 2,668 London sessions (2,659 with a signal), 10.2 years. The raw calibration output (`calib-out.txt`) and the labelled dataset (`label-history-calib.jsonl`) are not kept in the repo; regenerate with `scripts/label-history.py`, then
`../trading-researcher/.venv/bin/python scripts/calibrate-weights.py <jsonl>`.

## What is live now (reward version r7, `executor/reward.py` and `executor/baseline.py`)

- Reward = realized R (clipped to +-3.0, `CLIP_REALIZED`) plus process penalties (decision, heat, giveback, cost); the day total is clipped to +-3.0 (`CLIP_TOTAL`). "Largest penalty" in the report and policy memory is picked from the penalty components only and EXCLUDES `realized`, so a bad day is never summarised as "realized P&L" alone.
- Cost: slip + max(0, spread_pips_live - 1.0 model), weights 0.07 each, floor -0.5 (details below).
- Advantage (`baseline.advantage()`): `advantage` = Opus total minus mechanical-baseline total, both EXCLUDING the cost component. `advantage_incl_cost` is a separate field = Opus total (real cost) minus baseline total (baseline pays no cost). Either is None, with a `reason`, if the baseline or the Opus row is unknown; never 0.0.
- Baseline trade: first signal of the session, model spread, no slippage, flat at session end. Its planned TP (for the giveback gate) is the Opus row's `planned_tp_r` when positive, else `CONFIRM_RR = 2.5` (`executor/opus_trader.py`). `SETUP_WORTH_R = 0.25` is the baseline result at or above which a setup counts as worth taking (`missed`).
- Other live constants: DECISION below, HEAT_THRESHOLD 0.9 / HEAT_PENALTY -0.10 (heat is skipped when the trade exited on its stop), GIVEBACK_PLAN_FRAC 0.4 / GIVEBACK_WEIGHT 0.5 / GIVEBACK_FLOOR -0.5, WRONG_SIDE_REALIZED_MAX -1.0, UNKNOWN_LABEL_PENALTY -0.75.

## Read these three limits before any number below

1. **n is about 2,668 sessions, not 35,360.** Signals are not independent (max_trades 2, many candidates per session). Every CI in the script resamples sessions.
2. **These labels describe the deterministic z-fade, not Opus.** Opus cannot be replayed historically (CRITERIA-OPUS.md). Applying any of these weights to grading Opus is an
   ASSUMPTION: that Opus's entries have a similar MAE/MFE shape to the z-fade's. Nothing here tests it.
3. **The rule has no edge on this cache**: mean -0.024R over all signals, -0.0025R on first-signal-per-day (n=2,659). The sample is a break-even coin-ish process, so its
   MAE/MFE shapes describe how a 3-ATR-stop fade behaves, not how a good trade behaves. Thresholds calibrated here are "what is ordinary for this stop width", which is a
   legitimate anchor for noise, but it cannot say what a skilled entry looks like. Also: the labels are mechanical (price-only) and `wrong_side` is partly defined by
   the same MAE/MFE the other constants use, so the checks below are not independent of one another. Slippage is not modelled in the data; spread is the flat model spread.

The brief asked "what fraction of random entries": the data is z-fade signal entries, not random entries. A random-entry baseline was NOT run.

## Headline measurements

- Base rates (all signals / first-signal-per-day): correct 26.4% / 23.2%, early 10.4% / 13.3%, late 22.4% / 25.3%, **wrong_side 32.6% / 35.1%** (session-bootstrap CI 31.5-33.8%), no_setup 8.2% / 3.1%.
- MAE R quantiles: p25 0.36, p50 0.76, p75 1.07, p90 1.24, p99 1.81. MFE R: p25 0.26, p50 0.64, p75 1.17, p90 1.83, p99 3.72. Stop exits: 38.0%.
- MAE >= 0.9R: **42.6%** of signals (CI 41.5-43.8%). **89% of those (13,430 of 15,064) are stop-outs** (MAE >= 1R and exit=stop).
- Win rate (result >= +0.25R) by MAE band: <0.5R 76.1%; 0.5-0.9R 40.9%; 0.9-1.0R 24.2%; >=1.0R 0.0%.

## Constant by constant

### DECISION: correct 0, early -0.15, late -0.15, wrong_side -0.75, missed -0.40, no_setup 0, scratch 0 (r6: a traded day under +0.25R that never reached 0.5R; before r6 it was labelled no_setup and priced as unrecognised, so a +0.2R scratch scored -1.75)
Data: the mechanical `wrong_side` label is 32.6% of signals (35.1% first-signal-per-day). Applied to this history the DECISION term averages **-0.293 per signal**
(wrong_side alone contributes about -0.245). So on a break-even rule, a third of entries carry the -0.75 and the term is a steady drag, not a rare event. Early/late are
10.4%/22.4%. `missed` cannot be derived from prices (never emitted), so -0.40 has no data at all.
Verdict: **the data does not settle the ratios** (3:1 wrong:timing, missed in between). Frequencies say nothing about how bad each call is. Keep the hand-chosen values because the
only relation they must satisfy is the ordering (wrong_side worst, missed between), which holds. What the data adds: expect roughly -0.29 average decision drag on a
no-edge rule, so a flat-to-negative mean reward is the baseline, not a failure signal. (Assumption: Opus's label mix resembles the z-fade's.)

### HEAT_THRESHOLD = 0.9 (HEAT_PENALTY -0.10)
Question asked: is 0.9 picking out doomed trades or ordinary noise? Measured:
- It is not noise: trades with MAE >= 0.9R win 2.6% of the time, versus 62.2% below 0.9R. 73% of them carry the `wrong_side` label, 22% `late`, 0% `correct`.
- It is not "punishing survival" either, in the sense the brief feared. The survivors (MAE >= 0.9R but not stopped, n=1,634, 4.6% of signals) win only **24.2%** (CI 21.5-27.0%) with mean -0.086R.
  They do not recover "as often as not". (But 24% is not zero: nearly one in four survivors does turn into a winner.)
- The real finding is **redundancy**: 89% of the trades this fires on are already stop-outs, already scored -1R realized and -0.75 wrong_side. The heat penalty is a third charge for the
  same failure. The only trades where it adds information are the 1,634 survivors, and among the winners it hits (about 2.6% of heat trades, roughly 1% of signals) it is rare.
- There is no natural breakpoint at 0.9: win rate falls smoothly 76% / 41% / 24% / 0% across 0.5 / 0.9 / 1.0 bands. 0.9 is a defensible "within 10% of the stop", not a measured knee.
Verdict: **keep 0.9 and -0.10; documented as arbitrary-but-harmless.** The gate is live in `reward.py`: the heat penalty applies only when the trade did NOT exit on its stop, because on stopped trades it double-counts. If a value must move, 0.9 -> 1.0 would be equivalent to "stopped only" and is NOT recommended; the data prefers the
non-stopped gate. Expected effect of the gate on the mean: removes -0.10 from about 38% of signals. For Opus the assumption is that its stops are also ~1R-wide and mostly hit.

### Giveback gate = 40% of planned_tp_r, GIVEBACK_WEIGHT 0.5, GIVEBACK_FLOOR -0.5
Data limit: the z-fade has no target (tgt=false), so planned_tp_r does not exist. I tested proxy targets T (reached MFE >= T, then finished at or below MFE - 0.4T):
T=0.5R reached by 58.4%, gave back 40%+ in 82.4%; T=1R 31.6% / 60.2%; T=1.5R 15.7% / 44.2%; T=2R 8.0% / 37.4%; T=3R 2.3% / 38.6%.
So once a trade reaches a 1R target it surrenders 40%+ of it about 60% of the time; the share flattens near 37-39% for T >= 2R. No knee, and the answer depends entirely on the
unknown real planned_tp_r and on the exit rule (the data exits at stop or session end, with no trailing or take-profit, so giveback here is inflated compared with a bot that takes profit).
Verdict: **the data does not settle the 0.4 gate or the 0.5 weight; keep both.** The gate is a fraction of the trade's own target (scale-free, F5), which is the right form regardless
of the number. The 0.5 weight and -0.5 floor are the same kind of choice as the DECISION values: ordering constraints (milder than wrong_side, no double-count beyond the floor).
Revisit once there are live fills with a real planned_tp_r (the live Opus path); that is the only data that can calibrate it.

### COST_SLIP_WEIGHT = 0.07 and COST_SPREAD_WEIGHT = 0.07 (R per pip), COST_FLOOR -0.5 (LIVE, reward version r7)
Live now (`executor/reward.py`): cost = -0.07 * max(0, slip_pips) - 0.07 * max(0, spread_pips_live - model), floored at -0.5. A missing `slip_pips` counts as 0. `model` is the fill's
`spread_pips_model` if present, else `MODEL_SPREAD_PIPS = 1.0` (nan on every live row, so 1.0 is what applies). If `spread_pips_live` is absent it falls back to `cost_pips - model`;
if slip, live spread and cost_pips are all absent, cost is omitted and a note says so. The source is recorded in the score notes.
Why 0.07: the data cannot calibrate these (slippage is not in the dataset; the historic spread is the flat 0.5 pip in every row, so "spread over model" is 0 by construction), but the
unit check shows the old 0.05 was wrong. The stop is 13.55 pips at the median (p25 9.5, p75 20.1, p95 34.1; mean 16.2), so 1 pip = **0.074R at the median** (0.105R at p25, 0.050R at p75).
0.05 was the 20-pip-stop (p75) figure and under-charged a typical trade by about a third; 0.07 is the median conversion. This holds only if the live stop width matches the historic one
(3 ATR of the signal bar). Not done: per-trade conversion pips / stop_pips, which would need no constant.

## Summary table

| Constant | Current | Data says | Action |
|---|---|---|---|
| DECISION wrong_side / early / late | -0.75 / -0.15 / -0.15 | wrong_side 32.6% of signals, avg drag -0.29/signal; severity not measurable | keep, ordering rationale |
| DECISION missed | -0.40 | not derivable from prices | keep, no data |
| HEAT_THRESHOLD | 0.9 | separates doomed (2.6% win) from rest (62%); 89% already stopped; survivors win 24% | keep; gated to non-stopped exits (live) |
| HEAT_PENALTY | -0.10 | double-counts stopped trades | keep value; gate applied (live) |
| giveback gate 0.4 / weight 0.5 / floor -0.5 | as is | 37-82% of reachers give back 40%+ depending on unknown T, no knee | keep; recalibrate on live planned_tp_r |
| COST_SLIP_WEIGHT / COST_SPREAD_WEIGHT | 0.07 / 0.07 (live, r7) | 1 pip = 0.074R median stop; slippage absent | applied; cost = slip + max(0, spread_live - 1.0 model) |

## Round 5 dispositions (intentional, not bugs)

- LUCK_CAPPED: realized = min(r, -1.0) for wrong_side/unknowable creates a step at -0.5R versus scratch. Intended: a wrong-side trade escaping small is luck, not skill.
- late (-0.15) plus giveback on the same breakeven exit is not double counting: late prices entry timing, giveback prices exit management.
- Setup detection (as-of replay, no_setup label) is long-only: only directions the trader is allowed to take count as a setup.
- Advantage signal: `te.py advantage-table` = Opus reward minus the mechanical-baseline reward per day (see "What is live now"). It grades WAIT days comparatively and is the basis for any counterfactual claim (quote the baseline number). The improver targets the largest non-realized penalty or most negative advantage, not realized R alone on <20 fills.

## Round 6 dispositions

- Traded-day decision labels are derived from the fill's path (R, MFE, MAE) via `scripts/label-history.py` classify(). They grade the outcome shape, not the call in isolation. The outcome-neutral measure of the call is ADVANTAGE versus the mechanical baseline (decision-only, cost excluded; live in `executor/baseline.py`), and the improver is told to use advantage as the primary target.
- The `missed` penalty on no-trade days uses the baseline's first-signal result (>= 0.25R). It is therefore a hindsight REGRET signal, deliberately asymmetric (skipping a losing setup scores 0). Advantage is the as-of-neutral comparison; the label must not be described as an as-of judgement.
- Cost scores from live spread (`spread_pips_live` minus the model spread, floor 0), because `slip_pips` and `spread_pips_model` were never populated (live since r7).
- Component totals are now split traded / no-trade.
