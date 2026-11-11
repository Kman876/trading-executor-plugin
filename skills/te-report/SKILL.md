---
name: te-report
description: Execution-quality report for the demo trading executor: realised vs modelled spread, entry slippage, latency, exit reasons. Use when the user says "executor report", "how did the demo trader do", "check fills and spreads", "slippage report", or "what went wrong with the demo".
---

# Trading executor: report

CLI: `~/trading-researcher/.venv/bin/python "${CLAUDE_PLUGIN_ROOT}/scripts/te.py"`.

## Procedure
1. Run `... report`. Lead with spread live vs model and the slippage line.
2. If live spread is more than 0.3 pip above model, or mean slippage is above 0.3 pip, say the backtest's cost model is too optimistic and by how much.
3. Only add `--show-pnl` if the user asks, and then say it is not evidence of an edge (t-stat and trade count: about 500 trades are needed to see a 1 bps edge).
4. The report ends with the pre-registered REVIEW CRITERIA (all-in cost, slippage, missed signals) and a DECISION line. Quote it as written; do not soften a FAIL or invent new criteria after seeing data. Also report guardrail skips (skip_spread, skip_stop_band, skipped_cap): the skip rate is itself a cost finding.
5. Review date: 2026-11-07. If fills and spreads cannot be matched to the model by then, recommend stopping.
