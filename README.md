# trading-executor (demo-only)

Runs ONE frozen strategy, **London USDJPY zfade (cid 174d3504)**, on an MT5 **demo** account. It is a plumbing test: the
2026-10-24 council found no champion beats the luck floor, so the goal is to compare realised fills and spreads with the
backtest's cost model, not to prove an edge. Asia is dropped. Review date: **2026-11-07**.

## Safety
- Refuses any account that is not `trade_mode == DEMO` **and** on a server listed in `allowed_servers` (exit 3).
- Default is dry-run: real prices, virtual orders. Demo-account orders need `run --orders`.
- 0.01 lot, 1 position, kill switch file, flat at the bar opening 12:55 London (the backtest's time-exit bar). Stops are
  server-side; a position that comes back without one is closed and the run stops.
- Guardrails (`executor/risk.py`, applied on top of the frozen strategy, they can only make it trade less):
  **1 trade per day** (durable ledger `~/.trading-executor/day_ledger.json`, counted before the order is sent, so a restart cannot add a
  second), skip entry if spread > 1.5 pips, skip if 1R is outside 8-40 pips, daily loss backstop 60 pips. Skips are logged.
- **No minimum-R:R rule, on purpose.** The strategy has no profit target and every target tested was worse than none. R (=3 ATR stop),
  realised R, payoff and MFE/MAE are logged per trade. Full reasoning and the review criteria: `GATES.md`.
- Bridge listens on the PS4's localhost only; reach it through `scripts/tunnel.sh` (SSH tunnel).
- Credentials live in `~/.trading-executor-login` (mode 0600, never printed). The password does cross the SSH tunnel to the PS4 bridge at login, and the MT5 terminal there keeps it in its own saved-accounts store (demo account only).

## Login file (`~/.trading-executor-login`, chmod 600)
```
server: <exact MT5 server name, e.g. BrokerName-Demo>
login: <account number>
password: <demo password>
allowed_servers: <same server name, comma-separated list>
symbol: <broker symbol for USDJPY, e.g. USDJPY or USDJPY.m>
server_utc_offset_hours: <optional, e.g. 2 or 3; checked against the detected value>
bridge_host: 127.0.0.1      # optional
bridge_port: 18812          # optional
```

## Setup
1. PS4 stack (Wine, Xvfb, Windows Python, MetaTrader5, mt5linux, systemd unit): `bash scripts/setup-ps4.sh`
   (with `MT5_INSTALLER=/path/to/broker-mt5setup.exe` to also install the terminal; `DRY_RUN=1` to preview).
2. Laptop client: `uv pip install --python ~/trading-researcher/.venv/bin/python "rpyc<6" && uv pip install --python ~/trading-researcher/.venv/bin/python --no-deps "mt5linux==0.1.9"` (mt5linux pins old deps that will not build, hence --no-deps).
3. Start the PS4 service: `ssh ps4 systemctl --user start te-mt5`, then `bash scripts/tunnel.sh &`.
4. `te.py freeze` then `te.py status` (G7), `te.py run` (G8 dry-run), later `te.py run --orders`.

`te.py` = `~/trading-researcher/.venv/bin/python scripts/te.py` (numpy/pandas live in that venv).
Subcommands: `freeze status run [--orders] stop resume report [--show-pnl] replay`. Exit codes: 0 ok, 1 fail, 2 bridge unreachable, 3 refused.

## Network config

Copy `config.example.env` to `~/.trading-executor/config.env` and fill in your own addresses.

## Wolf and MT5 take turns
The PS4 has 3.9 GB RAM. The wolf plugin's `wolf-up` stops `te-mt5` first, `wolf-down` brings it back. The bridge is unreachable while Wolf is up. The unit stops in about 3 s (`ExecStop=wineserver -k`).

## Gates
`bash tools/gate-check.sh` runs G1-G6 offline (see `GATES.md`). The key one is G1/G2: the bar-by-bar engine must reproduce
`intraday.run` trades exactly (synthetic data, and the last 60 real Dukascopy London days).

## Install as a Claude Code plugin
```
claude plugin marketplace add ~/trading-executor-plugin
claude plugin install trading-executor@trading-executor
```
Skills: `te-status`, `te-start`, `te-stop`, `te-report`.

## Cron schedule (Opus 5.5 supervised, optional)
`bash cron/install_cron.sh [--until YYYY-MM-DD] [--review YYYY-MM-DD]` / `--remove`. Entries are tagged `# te-cron`; local time is EST (London window 03:00-07:55 while London is on GMT).
- 02:00 `te-session.sh` (07:00 UTC, an hour before the London open; moved from 02:50 on 2026-10-27): if Wolf is up, `wolf-down`; tunnel; **`te.py status` must exit 0 and verify a demo account**; Opus 5.5 is the **session operator**: it checks, repairs (`mt5-restart.sh`) and starts the runner through `cron/start-runner.sh`, then gives GO/NO-GO; if it fails to answer, the shell starts the runner itself after the same guards.
- every 15 min 02:15-07:45 `te-watchdog.sh`: if the runner died, the Opus operator diagnoses and restarts it (max 2 repairs a day, guarded); alerts either way.
- Alerts also push a WhatsApp message to your own chat when `~/.trading-executor/notify` exists (`cron/lib.sh push()`; not for the first retry attempt, max 5/day).
- `te-heartbeat.sh` (Sun-Thu 22:00-23:55 and Mon-Fri 00:00-07:55, every 5 min): read-only PS4 reachability probe (tailscale ping, tcp 22, full ssh) into `cron/heartbeat.log`; one alert after 3 failures in a row naming the layer, one when it recovers.
- Review scoring (GATES.md E1): `te.py report` reads `~/.trading-executor/errata.json` (excluded fill days, availability-miss days) and scores the pre-registered criteria without the excluded fills, showing both numbers; G13 late-start days with a signal count as availability misses. `te-review.sh` stops only on `DECISION: STOP`.
- `te-quotes.sh` (every 15 min Mon-Fri 02:10-07:45, idempotent): starts `te.py quotes`, a read-only logger of bid/ask/spread once a minute to `quotes-DATE.csv` until 13:00 UTC, independent of the runner and the trade ledger; `te.py report` summarises it by hour.
- `te-monitor.sh` (every 10 min Mon-Fri 02:00-16:50): watches the OTHER cron jobs. Local files only (no ssh, no MT5): crontab still has 11 te-cron lines, cron service active, `notify` mode 0600, free disk, heartbeat.log and the quote log still being written, close/digest/report/shadow outputs present once their slot has passed, a new Traceback in cron.log or today's job logs, a failed WhatsApp push in push.log. Each problem alerts once. It fixes exactly two things, both by running the existing read-only idempotent starters: `te-quotes.sh` when the quote log is stale, `te-shadow.sh` when the day's shadow file is missing. It never starts the runner, resumes, stops, edits the crontab or calls Opus. One line per run in `cron/monitor.log` (GATES.md E13).
- `te-shadow.sh` (08:25 and retries 12:05/16:05, weekdays): `te.py shadow --days 2` writes `shadow-DATE.csv`, a read-only hindsight replay of every signal in the entry window (what a signal would have done, what the runner did with it). Not fills, not review evidence.
- G13 late-start guard (engine): a runner whose first step of the day is after window open + 5 min + 45 s never enters that day; it logs `late_start` / `late_start_signal`, the watchdog alerts once. The day's first start is kept in `day_start.json`, so a restart does not change the verdict. Human-only override: `te.py run --orders --allow-late-start`.
- 08:10 `te-close.sh`: position still open -> kill switch + alert; stops the runner.
- 08:20 `te-digest.sh`: Opus 5.5 digest in `~/.trading-executor/digests/DATE.txt`.
- review day `te-review.sh`: runs the pre-registered review; `DECISION: STOP` raises the kill switch; removes the te-cron entries.
Alerts: `~/.trading-executor/cron/ALERTS.txt`. Logs: `~/.trading-executor/cron/`. A STOP file blocks every session until you run `te.py resume`. `start-runner.sh` is the only way a runner starts and holds the guards (STOP file, `status` exit 0 + demo-verified, weekday 02:00-07:50 window, max 3 starts/day), so Opus's judgement drives the session but cannot bypass them. Opus's tool allowlist (`OPS_ALLOWED` in `cron/lib.sh`) has no `te.py run`, `te.py resume`, editor or wolf-up; verified live that those are denied. Gate: G10.

### Unattended recovery (nobody supervises)
- **Retries:** a recoverable failure (PS4/tunnel/bridge down, Opus NO-GO) sets state `retry`; `te-watchdog.sh` re-runs `te-session.sh` at least 25 min apart, up to 5 attempts, none after 04:45. A session missed entirely (machine was off at 02:00) is picked up the same way.
- **Opus NO-GO is advisory from attempt 3:** the shell starts the runner anyway, but only if `te.py status` exits 0 with a verified demo account and `start-runner.sh` passes its guards. The override is alerted.
- **STOP:** one raised by `te-close.sh` (position open after the flat bar) writes `~/.trading-executor/cron/auto-stop`; the next session auto-resumes it only once `te.py status` shows `position: none`, and alerts. A STOP you raise (`te.py stop`), or the review's STOP, has no marker and is never cleared by cron.
- **Final failures (no retry):** account REFUSED (exit 3), no demo-verified line, manual STOP, expiry. **Nothing can fix:** the PS4 being unreachable (cause not established, see GATES.md E7; the 2026-10-27 outage was not an SSD drop); it retries, then gives up with an alert.
- Alerts are in `~/.trading-executor/cron/ALERTS.txt` and echoed into the daily digest.
