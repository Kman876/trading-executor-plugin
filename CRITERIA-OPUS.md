# Opus trader: review criteria (written 2026-10-28, before any live Opus result)

Source: council verdict 2026-10-28 (5 advisors, peer review, chairman). The prompt and engine are FROZEN for the first live run.

FROZEN PROMPT: b3b7119a2ef8 (v7 = top-down prompt: H1 BIAS first, M15 structure, M5 setup A retest+rejection or B displacement, invalidation, bullish only, user order 2026-11-03 ~05:50 EST; v6 was d3de246ea81a: v6 = v5 plus the displacement-breakout alternative entry (mode "breakout", no retest, user order 2026-11-03 ~05:20 EST); v5 was 7659d73a8f37: v5 = direction-first BIAS step, no z-fade lock, user order 2026-11-03 04:40 EST after the lock missed the BUY; v4 was 7acf80590f86: v4 = v3 plus the direction lock, wired 2026-11-02, see "Direction lock" below; v3 was 70f6f9dc8c68, 2026-10-30, plus "aim for a target at least 2R away when the next pool allows it"; bd65b96fe0b2 was the same without that sentence: liquidity vocabulary, zone = FVG or liquidity pool (level = near edge, stop beyond far edge), reference levels are a starting list, and a rejection arming bar can be the retest, entry on the next bar; retest_state option B, tests in test_opus_retest.py; user 'Wire it' 2026-10-30; n=1 replay of 10-30: +1.6R at the code's TP, one hand-picked day, NOT evidence; v3 sample starts at zero, v2 had 0 fills). Previous: 7af78d983762 (v2, 2026-10-29: retest-confirm entry + no free-form CLOSE). v1 was 4069e11a8a04: one live trade (2026-10-29, USDJPY long, -0.06R) bought the reclaim bar at market and closed itself on a failed poke it had not named as an exit. The user decided v2 after that trade (entry must be confirmed by a retest; the stop/tp manage the trade). Backtest basis: ~/.claude scratchpad retest_confirm_bt.py, 1,355 London USDJPY days 2021-2026, confirmed-retest entry +0.05R to +0.12R per trade vs about -0.05R at market, t 0.5-1.3, n 161-284: directionally better, NOT statistically proven; the earlier +0.18R limit-at-level and +0.28R sweep-entry results were lookahead and are void. v2 sample starts at zero.
(`te.py opus-report` prints every prompt version seen; more than one means the prompt changed mid-test and the run is no longer clean.)

## What counts as a failure (judge by process, not one trade's P&L)
- FAIL PATTERN: an entry within 2 pips of the swept level that is stopped before +1R.
- Also a failure: an entry that did not follow the trigger Opus itself named in its earlier WAIT, a stop not beyond the sweep wick, or any rail breach.
- Entry quality is read from mfe_R / mae_R after entry. Exit reason is read separately (an exit at force-flat is not an entry result).

## ABORT
- 2 consecutive stop-outs, or any rail breach: `te.py stop` (kill switch) and operator review before the next session.
- `te.py opus-report` prints `ABORT RULE TRIPPED` when the stop-out count reaches 2.

## DECISION RULE
- No prompt change until at least 20 live or replayed sweep trades AND a failure pattern repeats. One day is one draw.
- A WAIT-all-day session is a valid outcome and produces no trade. It is listed under "days without a trade" with Opus's last reason.

## Honest limits
- One trade a day gives about 8 trades by the 2026-11-07 review. That cannot separate skill from noise; it can only catch gross failure and show process.
- Three identical replays are one sample. The blind replays on 10-28 were run after the chart was seen, and Opus may remember real price history.
- Not done tonight, by council advice (overfitting risk, untested code): a reclaim-margin rule, a code gate, a trigger watcher. Later: blind replay of about 20 past sweep days with a random-entry baseline, on post-cutoff dates where possible.

## Direction lock (wired 2026-11-02 08:2x EST, first live session 2026-11-03)
- The backtested z-fade decides the SIDE (its first signal at or after the 03:00 EST window open, locked for the day); Opus only finds the entry, stop and target on that side. No z-fade signal yet = Opus is not asked. An Opus BUY/SELL against the locked side is logged as `direction_veto` and never armed.
- Prompt sha was 70f6f9dc8c68 (v3) through 2026-11-02; from 2026-11-03 it is 7acf80590f86. Treat 2026-11-03 onward as a NEW sample for the 2026-11-07 review: 10-29 to 11-02 are not pooled with it.
- Trigger: 11-02 SELL (no z-fade short until 09:20 UTC; the z-fade was long from 08:05 UTC) stopped out -1.00R. Evidence is one day, in hindsight. z-fade longs lost -1R live on 10-27 and 10-28.
- Rollback: backups of the pre-lock files are in the 2026-11-02 session scratchpad (live-backup-0220/); or build OpusDecider without params= in scripts/te.py (None = v3 behaviour).
- Code: executor/opus_trader.py (zfade_direction, build_prompt direction=, OpusDecider params=), scripts/te.py (params=strat["params"]), tests/test_opus_direction.py.

## 2026-11-03: direction lock removed, direction read first (v5, sha 7659d73a8f37)
The z-fade lock forced SELL-only on 2026-11-03 while price swept the Asia low and ran up ~33 pips; unlocked blind replays at 08:10 and 08:20 UTC both called BUY. By the user's order the file `~/.trading-executor/no_direction_lock` turns the lock off (te.py run + opus-replay) and the prompt now opens with STEP 1 BIAS (BUY/SELL/NONE) then STEP 2 entry on that side. Treat 2026-11-03 04:40 EST onward as a NEW sample for the 2026-11-07 review. Not backtested; one day of evidence.

## 2026-11-03 ~05:30 EST: displacement-breakout entry (v6, sha d3de246ea81a)
User's rule: price breaks a key level with strong consecutive bullish candles and closes above it without immediate rejection = a valid LONG with no retest, prioritised in the London window. Implemented as a reply field `"mode":"breakout"` (default retest): the decider returns the signal at once (no arm, no retest), tp pushed to >=1.6R like the retest path, all Engine rails unchanged (stop band 5-40, spread, price drift, net R:R 1.5, 1 trade/day). LONG only in the prompt. Blind replay at 10:05 UTC: Opus considered it and answered "Breakout mode: no, single bar after a red one", i.e. it applies the 'consecutive' wording literally. NOT backtested. Earlier retest_bt (10-29, sweep entries) found market entry about breakeven vs +0.18R t=2.2 for a limit at the level: expect fewer, noisier entries. New sample for the 11-07 review.

## 2026-11-03 ~05:50 EST: top-down H1-first prompt (v7, sha b3b7119a2ef8)
User's spec: step by step, Opus enters H1 for the bias, then M15 structure, then the M5 trigger; two BULLISH setups only (A retest + rejection, preferred; B displacement / break of structure, no retest); state the bias first, the setup type and the invalidation; "No valid setup" = WAIT; be strict. `LONG_ONLY=True`: with no z-fade lock a SELL answer is logged as `long_only_veto` and ignored. The bias is not re-decided every bar: only an H1 close through the invalidating level flips it (instruction + the day's earlier calls in the prompt, not code). Reply mode `displacement` = `breakout`. Blind replays: 08:10 UTC -> H1 NEUTRAL, WAIT (so this prompt would NOT have bought the early 157.85 gap retest); 10:05 UTC -> H1 BULLISH (closes above Asia high and PDH), BUY retest of 158.154, stop 158.095, tp 158.29. NOT backtested; stricter H1 gating means later and fewer entries. New sample for the 11-07 review.
