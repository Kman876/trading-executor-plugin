"""Paths, login file, frozen strategy. No secrets are ever printed."""
from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

TE_HOME = Path(os.environ.get("TE_HOME", Path.home() / ".trading-executor"))
RESEARCH = Path(os.environ.get("TE_RESEARCH", Path.home() / "trading-researcher"))
LOGIN = Path(os.environ.get("TE_LOGIN", Path.home() / ".trading-executor-login"))
STOP_FILE = TE_HOME / "STOP"
STRATEGY_FILE = TE_HOME / "strategy.json"
STATE_FILE = TE_HOME / "state.json"
FILLS_CSV = TE_HOME / "fills.csv"
EVENTS = TE_HOME / "events.jsonl"
LEDGER = TE_HOME / "day_ledger.json"      # trades attempted per day and mode; survives restarts
ERRATA = TE_HOME / "errata.json"          # dated scoring amendments for the pre-registered review (GATES.md E1); absent = none
FILLS_OPUS = TE_HOME / "fills-opus.csv"           # Opus-decided trades live apart from the z-fade fills so the pre-registered z-fade review stays clean
DECISIONS = TE_HOME / "opus_decisions.jsonl"      # every Opus call: bar, action, levels, reason, latency, errors
DECIDER_FILE = TE_HOME / "decider"                # absent or "zfade" = frozen z-fade; "opus" = Opus decides entries and exits
ARMED = TE_HOME / "opus_armed.json"              # a setup Opus armed and the code is waiting to confirm on a retest; survives restarts
MODE_OWNER = TE_HOME / "mode_owner.json"         # which entry mode (M1 z-fade / M2 momentum) owns today; claimed once, so the two can never both act
TWO_MODES = TE_HOME / "two_modes"                 # file present = te.py run uses executor/modes.py ModeDecider; delete it to go back to the plain Opus decider
CHARTS_DIR = TE_HOME / "charts"
PROMPTS_DIR = TE_HOME / "opus_prompts"            # the exact prompt of every Opus call, so any decision can be re-asked
DAY_START = TE_HOME / "day_start.json"    # first runner step per day and mode; survives restarts (G13 late-start guard)

EXIT_OK, EXIT_FAIL, EXIT_UNREACHABLE, EXIT_REFUSED = 0, 1, 2, 3


def reinit():
    """Re-read TE_HOME from env and update all derived paths. For tests that set a fresh TE_HOME."""
    global TE_HOME, RESEARCH, LOGIN, STOP_FILE, STRATEGY_FILE, STATE_FILE, FILLS_CSV, EVENTS, LEDGER, ERRATA
    global FILLS_OPUS, DECISIONS, DECIDER_FILE, ARMED, MODE_OWNER, TWO_MODES, CHARTS_DIR, PROMPTS_DIR, DAY_START
    TE_HOME = Path(os.environ.get("TE_HOME", Path.home() / ".trading-executor"))
    RESEARCH = Path(os.environ.get("TE_RESEARCH", Path.home() / "trading-researcher"))
    LOGIN = Path(os.environ.get("TE_LOGIN", Path.home() / ".trading-executor-login"))
    STOP_FILE = TE_HOME / "STOP"; STRATEGY_FILE = TE_HOME / "strategy.json"; STATE_FILE = TE_HOME / "state.json"
    FILLS_CSV = TE_HOME / "fills.csv"; EVENTS = TE_HOME / "events.jsonl"; LEDGER = TE_HOME / "day_ledger.json"
    ERRATA = TE_HOME / "errata.json"; FILLS_OPUS = TE_HOME / "fills-opus.csv"
    DECISIONS = TE_HOME / "opus_decisions.jsonl"; DECIDER_FILE = TE_HOME / "decider"
    ARMED = TE_HOME / "opus_armed.json"; MODE_OWNER = TE_HOME / "mode_owner.json"; TWO_MODES = TE_HOME / "two_modes"
    CHARTS_DIR = TE_HOME / "charts"; PROMPTS_DIR = TE_HOME / "opus_prompts"; DAY_START = TE_HOME / "day_start.json"


def ensure_home() -> None:
    TE_HOME.mkdir(parents=True, exist_ok=True)


def research_import():
    """Import the researcher's intraday module (session windows) without copying its logic."""
    if str(RESEARCH) not in sys.path:
        sys.path.insert(0, str(RESEARCH))
    import intraday
    return intraday


def read_login(path: Path | None = None) -> dict:
    """Parse ~/.trading-executor-login (key: value lines). Refuses a file readable by group/others."""
    p = path or LOGIN
    if not p.exists():
        raise FileNotFoundError(f"{p} missing (create it, chmod 600)")
    if p.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise PermissionError(f"{p} must be mode 0600")
    out: dict = {}
    for line in p.read_text().splitlines():
        if ":" in line and not line.lstrip().startswith("#"):
            k, v = line.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def freeze_strategy(session: str = "london", pair: str = "USDJPY", cid: str = "174d3504") -> dict:
    """Copy the champion out of the researcher's journal so later nightly runs cannot swap it."""
    ensure_home()
    champs = json.loads((RESEARCH / "journal" / "champions.json").read_text())
    c = champs[f"{session}|{pair}"]
    if c["cid"] != cid:
        raise ValueError(f"champion for {session}|{pair} is {c['cid']}, expected {cid}")
    keep = {k: c[k] for k in ("cid", "session", "pair", "family", "params")}
    keep["frozen_on"] = os.environ.get("TE_TODAY", __import__("datetime").date.today().isoformat())
    STRATEGY_FILE.write_text(json.dumps(keep, indent=1))
    return keep


def load_strategy() -> dict:
    return json.loads(STRATEGY_FILE.read_text())


def decider_name() -> str:
    """Who decides entries: TE_DECIDER env, else the decider file, else the frozen z-fade. Anything but zfade/opus is refused."""
    name = (os.environ.get("TE_DECIDER") or (DECIDER_FILE.read_text().strip() if DECIDER_FILE.exists() else "") or "zfade").lower()
    if name not in ("zfade", "opus"):
        raise ValueError(f"unknown decider {name!r} (use zfade or opus)")
    return name
