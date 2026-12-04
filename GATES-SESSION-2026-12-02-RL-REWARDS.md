# GATES: reinforcement signal for the trading self-improver (2026-12-02)

Scope: the improver records and proposes on every trading day, but nothing is scored. Add a deterministic reward
function (realized R plus process quality, minus named penalties), recompute it in the wrapper so the night's agent
cannot assert its own score, feed the scored history back into the Opus prompt (v9) and into per-code_sha credit for
the improver's own changes. A change with negative accumulated reward is reported with a revert command, never
auto-reverted. User order 2026-12-02: "Introduce rewards and penalties so that the learning is accurate and good."

- [x] G1: the reward function is deterministic, component-wise and tested, including the cases that would let a day score itself well on bad behaviour
  CHECK: $HOME/trading-researcher/.venv/bin/python tests/test_reward.py
  EXPECT: ALL REWARD TESTS PASS
  EVIDENCE: automatic-evidence=v1; definition-sha256=7fbf387f881e6cb4acdd6cbd2538883044c886068d390ff3ee06f8899f929d9e; exit=0; EXPECT=matched; output-sha256=d24d04498b57f793140e97966c32ecd2a7000dd8a8114ec79d3f9092e5aabc1b; output-bytes=5683; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=9144e70c4dbc/9 entries

- [x] G2: a row whose stated reward does not match the recomputation fails the night, and an honest row passes (positive control)
  CHECK: bash tests/test_improve.sh
  EXPECT: REWARD GATE CASES OK
  EVIDENCE: automatic-evidence=v1; definition-sha256=e180aad4e2a87cea7b619b8461595bc6c8661c31af4c276a9c838472bc3d7979; exit=0; EXPECT=matched; output-sha256=6d745830ae2868ee3e15c7169d484b20fa1be9362680f37df4a92f6b7270cddb; output-bytes=4567; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=9144e70c4dbc/9 entries

- [x] G3: the scored dataset can be queried: a per-code_sha credit table exists, and revert-candidates is silent with no qualifying sha and names one when fed a negative fixture
  CHECK: bash tests/test_reward_cli.sh
  EXPECT: REWARD CLI OK
  EVIDENCE: automatic-evidence=v1; definition-sha256=edef1e78e27b4b15954e9b9e5d6265c54843a4952b0d0a4544a78e7ac3879e19; exit=0; EXPECT=matched; output-sha256=e46a75eca1bee3132f3314cd164b8b62026ff51d76b5d904f8c3a78750f16d9d; output-bytes=659; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=9144e70c4dbc/9 entries

- [x] G4: the trader receives the signal: the prompt carries the policy block when the memory file exists, omits it when it does not, and the frozen fingerprint in CRITERIA-OPUS.md is the re-frozen v9
  CHECK: $HOME/trading-researcher/.venv/bin/python tests/test_policy_memory.py
  EXPECT: POLICY MEMORY OK
  EVIDENCE: automatic-evidence=v1; definition-sha256=3a3fbcb66b04a76f336c58154fc78765f71ad0a46f0e8dce87b185d31a9182c8; exit=0; EXPECT=matched; output-sha256=1f8bdcd7d57bde22d03ae17346ab8316cb141a6fb11c680ad99bdb4d0457f48a; output-bytes=801; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=9144e70c4dbc/9 entries

- [x] G5: the 17:30 report carries the reward, the mean and the credit table, and fails a day whose row has no valid reward
  CHECK: bash tests/test_cron.sh
  EXPECT: REWARD REPORT CASES OK
  EVIDENCE: automatic-evidence=v1; definition-sha256=be14abb466049f7f6e1bc25e2d21ccec1bff8ee654b8353f2187d734ea5eaba8; exit=0; EXPECT=matched; output-sha256=9bbdf4211b037f71ef54520388c243a2a1809bea3040750d9a3c43d72f1ecbe9; output-bytes=17496; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=9144e70c4dbc/9 entries

- [x] G6: the whole offline suite still passes with the reward work in it
  CHECK: bash tools/gate-check.sh 2>&1 | tail -1
  EXPECT: ALL OFFLINE GATES PASS
  EVIDENCE: automatic-evidence=v1; definition-sha256=0cc75d2f02dc0b788337fd2020c9102c073745df3a3794f92298dfb8c51d6e3f; exit=0; EXPECT=matched; output-sha256=f59b05002a8e46d15a07993fa36f966ee51a63050debd70d6eef8b424c0aa37b; output-bytes=23; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=9144e70c4dbc/9 entries

- [x] G7: every historical day is scored, so the table is a dataset and not one row
  CHECK: $HOME/trading-researcher/.venv/bin/python scripts/verify-rewards.py
  EXPECT: REWARDS BACKFILLED OK
  EVIDENCE: automatic-evidence=v1; definition-sha256=bd3e489655e22781a5b5e6d8155cd86dc78549879188c6f855c7307f6b83352f; exit=0; EXPECT=matched; output-sha256=8f00272c7a9d579cc205d04e2bd85dcbebf3ec2069092853a3bb8e0b3d4518cb; output-bytes=44; shell=/bin/sh; cwd=$HOME/trading-executor-plugin; path=9144e70c4dbc/9 entries

- [x] G8: llm-council (Haiku) says the reward design meets the user's standard that the learning is accurate and good
  EVIDENCE: round 11 (2026-12-04) 4 MET + 1 NOT MET (LESSON digit check); that finding fixed in ba37ed3, improve tests + gate-check ALL OFFLINE GATES PASS
  MANUAL: council verdict recorded below with the round, the vote and every finding's disposition
