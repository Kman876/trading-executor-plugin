# Gates: Opus as the trader (decision-maker) for the demo executor

OWNS: executor/opus_trader.py, executor/engine.py, executor/broker.py, executor/risk.py, executor/config.py, executor/journal.py, scripts/te.py, tests/test_opus_*.py, tools/mutate_opus.sh, README.md

Scope: Opus 5.5 reads M5/M15/H1 charts plus session levels every closed M5 bar in the London entry window and itself decides BUY / SELL / WAIT with a stop and a take-profit, then HOLD / CLOSE while in a position. The Engine keeps every hard rail (demo lock, 0.01 lot, 1 trade/day ledger, kill switch, force-flat, broker-side stop, spread and stop-band gates). Default stays the frozen z-fade until `~/.trading-executor/decider` says `opus`. User asked for this on 2026-10-25 ("Opus should be pioneering") and again 2026-10-28; the earlier operator-only design was the assistant's narrowing, not the user's decision.

- [x] G1: Opus's reply is parsed strictly. Valid BUY/SELL/WAIT/HOLD/CLOSE lines pass; garbage, missing stop or tp, stop on the wrong side of price, tp on the wrong side, prose without JSON, two conflicting JSON lines, and an action not allowed in the current state (BUY while in a position, CLOSE while flat) all become WAIT/HOLD and log an error, never an order
  CHECK: $HOME/trading-researcher/.venv/bin/python tests/test_opus_parse.py
  EXPECT: PASS ALL
  EVIDENCE: automatic-evidence=v1; definition-sha256=d3078688288a7f7ef6350d920dc7ca5fcbd4dc5bb7a7650444b97dd942a2ea67; exit=0; EXPECT=matched; output-sha256=ab849db333de91735b2c89f3728b53af3b16c09e3b084883b632534bf918746e; output-bytes=2828; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=2fbc3a0f62f5/8 entries

- [x] G2: Engine with a fake broker and a fake Opus: enters only inside the entry window, only when flat, at most once a day (durable ledger, restart-proof), uses the fresh quote and Opus's absolute stop/tp levels, refuses when the stop band, R:R floor, spread gate or price-drift guard fails, flattens on CLOSE, obeys the kill switch and the force-flat bar, and an Opus crash or timeout means no trade and no engine crash
  CHECK: $HOME/trading-researcher/.venv/bin/python tests/test_opus_engine.py
  EXPECT: PASS ALL
  EVIDENCE: automatic-evidence=v1; definition-sha256=fdddef6e18aaada771704392dca5bf65331055d371dbb7a99a21caf7b914f9e7; exit=0; EXPECT=matched; output-sha256=d46618a5b72f950dcbb89bb82e74ed96d7850b4fcc952141ef78b2caec680f83; output-bytes=3481; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=2fbc3a0f62f5/8 entries

- [x] G3: Broker sends the take-profit with the order and keeps the broker-side stop mandatory; DryBroker honours stop and tp from bars; a TP exit is reported as reason target
  CHECK: $HOME/trading-researcher/.venv/bin/python tests/test_opus_broker.py
  EXPECT: PASS ALL
  EVIDENCE: automatic-evidence=v1; definition-sha256=d49920f2520db592a3a403726e947efbc3d9c8bec4bb3385484e0d672e5c970a; exit=0; EXPECT=matched; output-sha256=4cfa17eee427ca9f88d01659fd9477fcdd60caeb10159fb7de2c000efbdb690b; output-bytes=2331; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=2fbc3a0f62f5/8 entries

- [x] G4: The frozen z-fade path is unchanged: every existing offline gate (parity vs backtest, engine, broker, journal, runner, cron, shadow) still passes
  CHECK: bash tools/gate-check.sh
  EXPECT: ALL OFFLINE GATES PASS
  EVIDENCE: automatic-evidence=v1; definition-sha256=835aa9dd12185af909a865adf7484235f10d600fe1f75deaf083d5c8b33c0a49; exit=0; EXPECT=matched; output-sha256=f8140fbe8b725cfceb1293ef18e1b33c73cbf9e69fc488efa51f19c3cb3041e2; output-bytes=45057; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=2fbc3a0f62f5/8 entries

- [x] G5: Real Opus 5.5, blind as-of replay on real MT5 bars cut at 10-28 08:25 UTC, returns a valid decision from the real headless call, a chart PNG was built and handed to it, and the call finished inside the time limit
  CHECK: $HOME/trading-researcher/.venv/bin/python scripts/te.py opus-replay --asof "2026-10-28 08:25"
  EXPECT: OPUS-REPLAY OK
  EVIDENCE: automatic-evidence=v1; definition-sha256=fab09e148eb77276c099dcfe8526fbbd33880ae33ba849a5d2a122f954c95056; exit=0; EXPECT=matched; output-sha256=5aaf0c66dd5b5a1a7659c89d5f886debde6b9398f46ebbfbbc9d002a9f14cb6b; output-bytes=329; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=2fbc3a0f62f5/8 entries

- [x] G6: The switch works end to end: no decider file means z-fade, a file saying opus means the Opus engine with its own limits and its own ledger/fills files, anything else is refused
  CHECK: $HOME/trading-researcher/.venv/bin/python tests/test_opus_switch.py
  EXPECT: PASS ALL
  EVIDENCE: automatic-evidence=v1; definition-sha256=ba0138c60a01fafa5da67302f2bf9ed64af32f4f0d58dc47b9d2c1cd6c3757b6; exit=0; EXPECT=matched; output-sha256=96766551e7551950370cdb8974e61123c299500070527dbaeca7bc2ca1460d66; output-bytes=667; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=2fbc3a0f62f5/8 entries

- [x] G7: Mutation checks: removing each of five rails (stop-side check, tp-side check, one-per-day cap, flat-only entry, error-means-WAIT) makes the Opus tests go red
  CHECK: bash tools/mutate_opus.sh
  EXPECT: ALL MUTATIONS CAUGHT
  EVIDENCE: automatic-evidence=v1; definition-sha256=324481447c058514273a520f293839c2b2eaf584ef24d8dd8bddd2d46e4abe3e; exit=0; EXPECT=matched; output-sha256=5b13b7a8b550c236f3d08465d807b570dd6e063cdec465257c8027c7a455d0b8; output-bytes=369; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=2fbc3a0f62f5/8 entries

- [x] G8: Opus decisions and trades are logged where the user can audit them (opus_decisions.jsonl: bar, action, levels, reason, latency; fills-opus.csv), and `te.py opus-report` runs on empty and on populated logs without touching the z-fade fills.csv
  CHECK: $HOME/trading-researcher/.venv/bin/python tests/test_opus_report.py
  EXPECT: PASS ALL
  EVIDENCE: automatic-evidence=v1; definition-sha256=2bade350343a70f48f269370df49022e3bedb548cf5bbfd25b2d666522cbafd7; exit=0; EXPECT=matched; output-sha256=c586f58a6fc359b2c72a56523e5465b0f2651abcf2c3ad9b1958c85ff9d1da28; output-bytes=927; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=2fbc3a0f62f5/8 entries

- [x] G9: The live switch is on and nothing else moved: the real decider file says opus, and the cron's runner starter is byte-identical to the pre-change backup (so the file is the only switch)
  CHECK: diff cron/start-runner.sh ../trading-executor-plugin.pre-opus/cron/start-runner.sh && $HOME/trading-researcher/.venv/bin/python -c "from executor import config; print('DECIDER', config.decider_name())"
  EXPECT: DECIDER opus
  EVIDENCE: automatic-evidence=v1; definition-sha256=929d1fb54058933de4de0ad33d23d72503307e2364e0562b13cec98fe8b8f423; exit=0; EXPECT=matched; output-sha256=2c8ed897744618142c88ae5e52eba22328ea907a5ff865ecd44ed5af54863e75; output-bytes=13; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=2fbc3a0f62f5/8 entries

- [x] G10: Every Opus call is reproducible and attributable: the log row carries prompt_sha, model, the rails in force, the quote and the whole raw reply, the exact prompt is saved per call, and `opus-report` prints REVIEW FLAGS (prompt versions, consecutive stop-outs with the ABORT flag at 2, no-trade days)
  CHECK: $HOME/trading-researcher/.venv/bin/python tests/test_opus_report.py
  EXPECT: PASS ALL
  EVIDENCE: automatic-evidence=v1; definition-sha256=2bade350343a70f48f269370df49022e3bedb548cf5bbfd25b2d666522cbafd7; exit=0; EXPECT=matched; output-sha256=b8f59ab1d10abd683d819fdc9749678c27dd827c5bfc61012d51154ab79c859b; output-bytes=3708; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=2fbc3a0f62f5/8 entries

- [x] G11: The real 2026-10-28 08:40 replay BUY (bid 157.757 / ask 157.771, stop 157.648, tp 157.990) passes every rail with a 12.3-pip stop and R:R 1.78, and the same BUY with the ask slipped to 157.786 is refused as skip_rr
  CHECK: $HOME/trading-researcher/.venv/bin/python tests/test_opus_engine.py | grep -E "PASS  10-28 replay BUY passes the rails|PASS  same BUY but the ask slipped"
  EXPECT: PASS  same BUY but the ask slipped
  EVIDENCE: automatic-evidence=v1; definition-sha256=4cca2f1d3c2bf464fa7da5a5675d159d640e772eee310119291697d626845764; exit=0; EXPECT=matched; output-sha256=be1b2048f66aa5e1abbcf6254331db15409894d5baccadd768776e869a92ebe3; output-bytes=313; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=2fbc3a0f62f5/8 entries

- [x] G12: The review criteria are written down before any live Opus result: the frozen prompt fingerprint, the fail pattern, the abort rule, the decision rule and the honest limits
  CHECK: $HOME/trading-researcher/.venv/bin/python -c "t=open('CRITERIA-OPUS.md').read(); need=['FROZEN PROMPT:','FAIL PATTERN','## ABORT','## DECISION RULE','## Honest limits']; miss=[n for n in need if n not in t]; print('CRITERIA OK' if not miss else 'MISSING '+str(miss))"
  EXPECT: CRITERIA OK
  EVIDENCE: automatic-evidence=v1; definition-sha256=0b4d758667f39f663fe1812be82038d735a89b100db82e63f1208d83f5af527c; exit=0; EXPECT=matched; output-sha256=35a9cb1f76e28fca7832519f456164ffa74ed2c6312f5c5116d62f4002177fe8; output-bytes=12; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=2fbc3a0f62f5/8 entries

- [x] G13: The prompt is frozen: the live prompt fingerprint equals the one written in CRITERIA-OPUS.md, and `te.py opus-report` runs against the real logs
  CHECK: $HOME/trading-researcher/.venv/bin/python -c "import re; from executor import opus_trader as o; w=re.search(r'FROZEN PROMPT: (\w+)', open('CRITERIA-OPUS.md').read()).group(1); print('PROMPT FROZEN' if o.prompt_sha()==w else 'PROMPT CHANGED '+o.prompt_sha()+' vs '+w)" && $HOME/trading-researcher/.venv/bin/python scripts/te.py opus-report | grep -c "REVIEW FLAGS"
  EXPECT: PROMPT FROZEN
  EVIDENCE: automatic-evidence=v1; definition-sha256=feefb9115b9f0ef7339079aec451b35ffb484bb65ac5c7a96dd3d3d30e173079; exit=0; EXPECT=matched; output-sha256=af7bafdd95dd230915d2f8f4904a168f0496c99563c83c107ed0aaf4a7a0ff50; output-bytes=16; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=2fbc3a0f62f5/8 entries

- [x] G14: With the decider on opus, the status gate shows the rails Opus really runs under (net R:R floor, spread gate 2.0, stop band 5-40) and the monitor no longer chains mon-off-mon-off-... offset files
  CHECK: $HOME/trading-researcher/.venv/bin/python scripts/te.py status | grep -q "guardrails (Opus decides).*spread > 2.0 pips.*5-40 pips.*net R:R floor 1.5" && test "$(ls $HOME/.trading-executor/cron | grep -c '^mon-off-mon-off')" = 0 && echo STATUS-AND-MONITOR-OK
  EXPECT: STATUS-AND-MONITOR-OK
  EVIDENCE: automatic-evidence=v1; definition-sha256=27b61f5d99d2aca2cff5eb870287726f46ca3396c2f2a80ba1fa80d98008ff8c; exit=0; EXPECT=matched; output-sha256=d4ca87c98c7681c002e138c1f9dd8ef96356a363c9a9b6ed4626a928d72f7b5c; output-bytes=22; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=2fbc3a0f62f5/8 entries

- [ ] G8: Retest-confirm entry (v2): an Opus BUY/SELL only ARMS a setup; the decider enters at market only after a retest bar that closes back through the level as a rejection candle, cancels on a new extreme / failed retest / stale confirmation / 12-bar expiry, pushes tp to 1.6R if the fill needs it, never asks Opus while armed, and manage() never closes
  CHECK: $HOME/trading-researcher/.venv/bin/python tests/test_opus_retest.py
  EXPECT: PASS ALL

- [ ] G9: Mutations of the v2 rules (new-extreme cancel, failed-retest cancel, stale guard, expiry, arming skipped, free-form CLOSE restored, level-side parse check) all make the Opus tests red
  CHECK: bash tools/mutate_opus.sh
  EXPECT: ALL MUTATIONS CAUGHT

- [ ] G10b: Real Opus 5.5 through the v2 prompt on real MT5 bars arms a valid setup (level, stop, tp), chart handed over, inside the time limit, and a replay never writes the live opus_armed.json
  CHECK: $HOME/trading-researcher/.venv/bin/python scripts/te.py opus-replay --asof "2026-10-29 08:15"
  EXPECT: OPUS-REPLAY OK


- [x] G15: Exit management (2026-11-17, user order "Need a safe SL and a profitable TP" + "it should hold until either TP, or SL has been hit"): an OPEN position is never flattened by the clock, the broker-side stop ratchets to entry at +1.0R and then trails 3 ATR behind the best price after +2.0R, the net R:R floor is 2.0 with Opus aiming at 2.5R, the ENTRY cutoff (12:00 UTC) is untouched, a refused modify never kills a holding runner, and TE_RR=legacy restores every pre-2026-11-17 behaviour including te-close's kill switch
  CHECK: $HOME/trading-researcher/.venv/bin/python tests/test_exit_mgmt.py && bash tests/test_cron.sh | tail -1
  EXPECT: PASS ALL
  BASIS: 2,633-trade / 38-variant exit sweep over 2016-08..2026-10 (scratchpad rr/{rrtest,sweep,hold,tail}.py): chosen config expR +0.0121 / maxDD -96.3R vs -0.0280 / -144.6R for the old rails; holding WITHOUT the breakeven and trail is the worst variant tested (-0.0121 / -154.8R), so the four changes ship together.
  HONEST LIMIT: entries in that sweep are the frozen z-fade, not Opus; expR is statistically indistinguishable from zero; 5 of 11 years are negative. It ranks exit schemes, it does not demonstrate an edge.
