# Gates: improver learns every trading day, regardless of outcome

OWNS: cron/te-improve.sh, cron/improve-prompt.md, tests/test_improve.sh, tools/gate-check.sh

Scope: The nightly self-improver must run and record a researched learning on every trading day, win, lose or no-trade; a hold-to-exit runner must not make it skip; "no research tonight" must be a hard failure that retries; and 2026-12-02 must be backfilled.

- [ ] G1: te-improve.sh proceeds when te-close has run even though a runner process is still alive (the hold-to-exit case that skipped 2026-12-02)
  CHECK: bash tests/test_improve.sh
  EXPECT: ALL IMPROVE TESTS PASS
  EVIDENCE: pending

- [ ] G2: te-improve.sh treats a run that recorded no dated learning, or a verdict with no researched source, as a failure and schedules a retry instead of burning the day
  CHECK: bash tests/test_improve.sh
  EXPECT: ALL IMPROVE TESTS PASS
  EVIDENCE: pending

- [ ] G3: improve-prompt.md requires research and a dated learnings.md entry on every day unconditionally, including no-trade days, and specifies the RESEARCH: verdict line
  CHECK: node scripts/verify-prompt-mandate.mjs
  EXPECT: PROMPT MANDATE OK
  EVIDENCE: pending

- [ ] G4: the new improver tests are wired into the offline gate suite and the whole suite still passes
  CHECK: bash tools/gate-check.sh
  EXPECT: ALL OFFLINE GATES PASS
  EVIDENCE: pending

- [ ] G5: 2026-12-02 is backfilled: a verdict exists naming the day's real result, and learnings.md carries a dated 2026-12-02 entry with at least one source URL
  CHECK: node scripts/verify-backfill.mjs 2026-12-02
  EXPECT: BACKFILL OK
  EVIDENCE: pending

- [ ] G6: llm-council (sonnet 5.5) judges the delivered behaviour to meet the user's standard that it learns no matter the trade
  EVIDENCE: pending
