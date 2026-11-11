---
name: te-start
description: Start the demo trading executor (dry-run by default, demo-account orders only with explicit opt-in). Use when the user says "start the executor", "run the demo trader", "start demo trading", "begin the London USDJPY demo", or "turn on the trading bot".
---

# Trading executor: start

CLI: `~/trading-researcher/.venv/bin/python "${CLAUDE_PLUGIN_ROOT}/scripts/te.py"`.

## Procedure
1. Run the `te-status` procedure first. Do not continue unless it exits 0.
2. Confirm the strategy is frozen (`status` says so). If not: `... freeze`.
3. Default: start the **dry-run** (virtual orders, real prices): `... run` in the background. Tell the user it will wake at each 5-minute bar and only act during the London window (08:00 to 12:55 London time, weekdays).
4. Only if the user explicitly says to send demo orders: ask once "send real orders to the DEMO account at 0.01 lot?" and, on yes, run `... run --orders`.
5. Tell the user the guardrails in force: 1 trade a day (durable, survives restarts), entry skipped if spread > 1.5 pips or 1R outside 8-40 pips, 0.01 lot, flat at 12:55 London. There is no minimum R:R rule: the strategy has no profit target and every target tested was worse (see GATES.md).
6. Tell the user: this is a plumbing test. Judge fills and spreads with `te-report`, not P&L.

## Wolf shares the PS4's RAM
`wolf-up` stops the MT5 service and `wolf-down` starts it again (50 s). If `te.py status` says the bridge is unreachable, check `wolf-plugin/scripts/status.sh` for a running Wolf before debugging. Never start `te-mt5` while Wolf is up; `wolf-up` also refuses to run while `te.py run` is active.

## Hard rules
- Never pass `--orders` without the user's explicit yes in this conversation.
- The executor refuses live accounts by itself (exit 3). Do not try to bypass it.
- Never loosen the guardrails (trade cap, spread gate, stop band) or add an R:R target or gate without the user's explicit instruction; the council's reasons are in GATES.md.
- One strategy only (London USDJPY, cid 174d3504). Do not add pairs or sessions.
