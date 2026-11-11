# Opus prompt v3 — DRAFT (not wired in, not live)

Status: WIRED 2026-10-30 (user: 'Wire it') into `executor/opus_trader.py`, sha 70f6f9dc8c68 (bd65b96fe0b2 before the 2R-target sentence; 7af78d983762 before v3). Change vs this draft: option B only counts an arming bar that tapped the level within tol WITHOUT piercing it by more than tol (a sweep bar still needs its own retest, otherwise every sweep-reclaim would be chased at market).
Origin: 2026-10-30 London. Opus armed SELL 157.437 (stop 157.50, tp 157.135) on the 09:25 bar. That bar had already
tapped the bottom of the 08:25 gap and rejected; price then fell to 157.03. The code waited for a *second* retest and lost the trade.

## 1. Replaces the "Think in liquidity ..." paragraph in build_prompt

```
Think in liquidity. Your vocabulary:
- LIQUIDITY = resting stop orders. Sell-side pools sit below equal/clustered lows, swing lows and session lows; buy-side pools sit above equal/clustered highs, swing highs and session highs. You decide where the pools are by reading the candles and the chart. The reference levels below are a starting list, NOT a limit: any obvious high or low you can see is a pool, and pools appear and disappear as price builds new swings. Re-derive them every bar.
- SWEEP = price wicks through a pool and closes back inside. A sweep is strongest when the wick is clearly larger than normal noise; a 1-2 pip poke is weak. A break that CLOSES beyond the pool and keeps going is a breakout, not a sweep.
- DISPLACEMENT = an impulsive, one-directional leg of large bodies. It is the footprint of real order flow.
- FAIR VALUE GAP (FVG) = three consecutive candles where candle 1's low is above candle 3's high (bearish gap) or candle 1's high is below candle 3's low (bullish gap). The unfilled gap marks where price moved too fast. It tends to act as resistance (bearish) or support (bullish) when price returns to it.
- RETEST = after displacement, price returns to the origin of the move (the gap or the broken level) from the side it left, and is rejected there. The rejection, the wick into the zone and the close back away from it, can itself be the confirming bar.
- ZONE = the area you trade the reaction from. If a fair value gap formed, the gap is the zone. If there is no gap, draw the zone from the liquidity pool itself: the cluster of highs or lows, from its near edge to its far edge.
- MAGNET = liquidity pulls price toward it. Pools are where price is drawn to, and where it reacts when it arrives.
- TARGET = the next untouched pool in the direction of the move.
The pattern to look for: a sweep of a pool, displacement away, a return into the gap or level that is rejected, with the next untouched pool as the target. Judge with M15/H1 structure. Known failure to avoid: the old rule bought a falling M5 on a pure stretch signal on 2026-10-27 and 2026-10-28, was stopped by a wick that swept the lows, and price then reversed. Prefer entries after a sweep and reclaim or a rejected retest, or WAIT. Not trading is a valid answer.
```

## 2. Reference-levels heading

Was: `Reference levels (UTC):`
Now:  `Reference levels (UTC) — a starting list only; find other pools yourself:`

## 3. DECISION NEEDED (not drafted into code)

The live task text says "do not arm to chase the reclaim bar" and `retest_state` only reads bars AFTER the arm bar.
If Opus is told a rejected retest can be the confirming bar (above), the code must agree, or it will keep waiting for a second retest.
Options, offline only:
- A. Keep the gate; leave "do not chase the reclaim bar". Vocabulary change only. Does NOT fix the 10-30 miss.
- B. Let the arm bar count when it already touched within tol and closed back through the level (enter on the next bar). Code change, needs a shadow replay first.

RESOLVED 2026-10-30: user chose B. Candidate: `docs/retest_state_v3.py` (offline, unwired, synthetic self-check passes).

## 3b. Operator's method, in the user's words (2026-10-30, annotated M5 screenshot)

"I look at other indications that occur when liquidity forms, for instance this fair value gap. I mark that out. My
confirmation is it tries to test in that area BUT closes out of it, like this wick. From there it's entry with my SL at
the top of the liquidity and the TP to the next lowest liquidity, which almost always gives me 2:4 R:R."

Mapped to the system (bearish case; mirror for bullish):
- ZONE = the FVG. Chart: c1 low ~157.52, c3 high ~157.43. Near edge (the level price must close back from) = the bottom, ~157.43.
- CONFIRM = a bar wicks INTO the zone and CLOSES back out of it. That bar can be the arm bar (option B covers this).
- STOP = just beyond the FAR edge of the zone / top of the liquidity (~157.52). Rail: 5-40 pips. Opus's 10-30 stop of 157.50 was already close.
- TP = the next untouched pool in the move direction. Rail: >= 1.5x stop. User reports roughly 2R to 4R.
- Prompt text to add: tell Opus the stop goes beyond the far edge of the zone, and `level` = the near edge.

## 3c. No-FVG case (user, 2026-10-29 M5 screenshots)

"Liquidity is almost like a magnet. If there is no fair value gap, I use the liquidity pool to draw my range. Price
retests and rejects it, that was the trend."

Reading of the 10-29 chart (my reading from the screenshot, not yet checked against bars):
- Two lines: ~157.69 (near edge, the pullback lows) and ~157.61 (far edge, the low of the first drop).
- Price dipped about 2-3 pips through ~157.69 around 03:50 broker time, closed back above, and ran to ~158.05 (about +35 pips).
- Long: entry after the rejection, stop just below the far edge (~157.60, about 10 pips), TP at the next pool above. Same shape as the 10-30 short, mirrored.
Code impact: none new. `level` is just the near edge, so a pool works the same as a gap. Only the prompt wording changes.
Terms settled: the user's "buy side" was a slip. The pool below the lows (~157.61) is sell-side liquidity; pools above highs are buy-side. The §1 definitions stand.

## 4. Before this can go live

1. New sha changes the frozen-prompt evidence; v2 sample is still 0 fills.
2. Replay offline on stored days (10-29, 10-30) and shadow for a session.
3. Only with an explicit go, outside 02:00-08:10 EST.
