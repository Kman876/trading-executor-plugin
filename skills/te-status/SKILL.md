---
name: te-status
description: Check the demo trading executor: MT5 bridge on the PS4, demo-account lock, live quote, kill switch, frozen strategy. Use when the user says "executor status", "is the demo trader running", "is MT5 up", "check the trading bot", or "trading executor health".
---

# Trading executor: status

CLI: `~/trading-researcher/.venv/bin/python "${CLAUDE_PLUGIN_ROOT}/scripts/te.py"` (run with the researcher venv python). Exit codes: 0 ok, 1 failed check, 2 bridge unreachable, 3 refused (not an allowed demo account).

## Procedure
1. Run `bash "${CLAUDE_PLUGIN_ROOT}/scripts/tunnel.sh" --check`. If it says "tunnel down", start it in the background first (`bash .../tunnel.sh` with run_in_background) and re-check.
2. Run `... status`. Report each PASS/FAIL/WARN line in one short list.
3. Exit 2: the PS4 bridge is down. Check the service: `ssh ... systemctl --user status te-mt5`; tell the user, do not restart anything without asking.
4. Exit 3: say plainly that the account was refused and why. Never suggest editing the allowlist to get around it.

## Hard rules
- This plugin is demo-only. Never run orders against an account that `status` did not verify as demo.
- Never print the password from `~/.trading-executor-login`.
