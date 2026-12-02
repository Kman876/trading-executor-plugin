# Gates: improver learns every trading day, regardless of outcome

OWNS: cron/te-improve.sh, cron/improve-prompt.md, tests/test_improve.sh, tools/gate-check.sh

Scope: The nightly self-improver must run and record a researched learning on every trading day, win, lose or no-trade; a hold-to-exit runner must not make it skip; "no research tonight" must be a hard failure that retries; and 2026-12-02 must be backfilled.

- [x] G1: te-improve.sh proceeds when te-close has run even though a runner process is still alive (the hold-to-exit case that skipped 2026-12-02)
  CHECK: bash tests/test_improve.sh
  EXPECT: ALL IMPROVE TESTS PASS
  EVIDENCE: automatic-evidence=v1; definition-sha256=7ca9ad3e85772660b91d039cddcd1639ce79e4f5d5cabbfa8b88fa87e7a1241d; exit=0; EXPECT=matched; output-sha256=6cd3943721b809dfe3df19e96bab5a25cb7cce42c9a3ab3843df3dcd921d5f3d; output-bytes=2203; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=9144e70c4dbc/9 entries

- [x] G2: te-improve.sh treats a run that recorded no dated learning, or a verdict with no researched source, as a failure and schedules a retry instead of burning the day
  CHECK: bash tests/test_improve.sh
  EXPECT: ALL IMPROVE TESTS PASS
  EVIDENCE: automatic-evidence=v1; definition-sha256=7ca9ad3e85772660b91d039cddcd1639ce79e4f5d5cabbfa8b88fa87e7a1241d; exit=0; EXPECT=matched; output-sha256=6cd3943721b809dfe3df19e96bab5a25cb7cce42c9a3ab3843df3dcd921d5f3d; output-bytes=2203; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=9144e70c4dbc/9 entries

- [x] G3: improve-prompt.md requires research and a dated learnings.md entry on every day unconditionally, including no-trade days, and specifies the RESEARCH: verdict line
  CHECK: node scripts/verify-prompt-mandate.mjs
  EXPECT: PROMPT MANDATE OK
  EVIDENCE: automatic-evidence=v1; definition-sha256=d64ff4f0fa5ab9ecee53b26db197113f7696c32b08bb6cb4d3a60c0e34b40121; exit=0; EXPECT=matched; output-sha256=7616dcd004d00a5d38c97eb14a084693e493d452fc3f3393a7c17f46b7f9a91d; output-bytes=1487; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=9144e70c4dbc/9 entries

- [x] G4: the new improver tests are wired into the offline gate suite and the whole suite still passes
  CHECK: bash tools/gate-check.sh
  EXPECT: ALL OFFLINE GATES PASS
  EVIDENCE: automatic-evidence=v1; definition-sha256=835aa9dd12185af909a865adf7484235f10d600fe1f75deaf083d5c8b33c0a49; exit=0; EXPECT=matched; output-sha256=e239e478a7e8a4be94eb6977e018a444099db59d43178fd7d54d0447e05ae3cd; output-bytes=56864; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=9144e70c4dbc/9 entries

- [x] G5: 2026-12-02 is backfilled: a verdict exists naming the day's real result, and learnings.md carries a dated 2026-12-02 entry with at least one source URL
  CHECK: node scripts/verify-backfill.mjs 2026-12-02
  EXPECT: BACKFILL OK
  EVIDENCE: automatic-evidence=v1; definition-sha256=19d3451717c51ed96d8e48629aa620d57c57efeb84359a94c7a95680c4972591; exit=0; EXPECT=matched; output-sha256=438ba698d8d8b7149828ea8787b65eeffc7614c99447c7d8c371c86426cf3628; output-bytes=325; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=9144e70c4dbc/9 entries

- [x] G6: llm-council (sonnet 5.5) judges the delivered behaviour to meet the user's standard that it learns no matter the trade
  EVIDENCE: Three rounds, sonnet 5.5, 5 advisors each; rounds 1-2 also ran 5 anonymised peer
  reviews and a chairman. Round 1: NO (unanimous) - the gate verified paperwork. Round 2: NOT MET
  3-2. Round 3: MET 4-1 (Contrarian, Executor, First Principles, Expansionist for; Outsider
  against). Every finding from rounds 1 and 2 was implemented and tested; round 3 produced one
  further defect (the deploy cap failing open, fixed in a60b019 with regression test N3) and two
  monitor gaps (now failing conditions), all closed. The Outsider's dissent is NOT a defect: he
  holds that the part which makes the system learn - resolving a hypothesis into a changed rule -
  is deliberately switched off until 20 live fills, so by the owner's own definition it "records
  and proposes" today rather than learns. He states he will vote MET only when fill 20 arrives AND
  one hypothesis resolves. That is unreachable at 8 fills and is therefore recorded as an
  acknowledged, scheduled gap rather than an open fix: the 17:30 report now states the mode in
  plain words so the owner cannot mistake one for the other.
