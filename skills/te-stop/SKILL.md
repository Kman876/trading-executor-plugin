---
name: te-stop
description: Stop the demo trading executor right now (kill switch: flattens any open position and blocks new entries). Use when the user says "stop the executor", "kill the trading bot", "halt demo trading", "flatten everything", or "resume the executor".
---

# Trading executor: stop / resume

CLI: `~/trading-researcher/.venv/bin/python "${CLAUDE_PLUGIN_ROOT}/scripts/te.py"`.

## Procedure
1. Stop: run `... stop`. This creates the STOP file; the next 5-minute tick closes any open position and halts entries. Say that, and that it can take up to 5 minutes.
2. If the user needs it immediate, also kill the runner process (find it with `pgrep -f "te.py run"`) after confirming.
3. Resume: only when the user asks, run `... resume`, then follow `te-start`.
