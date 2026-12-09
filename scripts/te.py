#!/usr/bin/env python3
"""trading-executor CLI. Run with ~/trading-researcher/.venv/bin/python (numpy/pandas live there).
Exit codes: 0 ok, 1 failed check, 2 bridge unreachable, 3 refused (account is not an allowed demo account)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from executor import config, journal  # noqa: E402
from executor.risk import Refused, check_account, kill_switch_on  # noqa: E402


def ok(m): print(f"PASS  {m}")
def bad(m): print(f"FAIL  {m}")
def warn(m): print(f"WARN  {m}")


def _bridge(login):
    from executor.broker import connect_bridge
    return connect_bridge(login.get("bridge_host", "127.0.0.1"), int(login.get("bridge_port", 18812)))


def _offset(login):
    return float(login["server_utc_offset_hours"]) if login.get("server_utc_offset_hours") else None


def cmd_freeze(a):
    s = config.freeze_strategy()
    ok(f"frozen {s['session']}|{s['pair']} {s['family']} cid {s['cid']} -> {config.STRATEGY_FILE}")
    return config.EXIT_OK


def cmd_status(a):
    fails = 0
    try:
        login = config.read_login()
        ok(f"login file present, mode 0600, keys: {', '.join(sorted(k for k in login if k != 'password'))}")
    except Exception as e:
        bad(str(e)); return config.EXIT_FAIL
    if config.STRATEGY_FILE.exists():
        s = config.load_strategy(); ok(f"strategy frozen: {s['session']}|{s['pair']} {s['family']} cid {s['cid']} (frozen {s['frozen_on']})")
    else:
        bad("strategy not frozen yet (run: te.py freeze)"); fails += 1
    (warn if kill_switch_on() else ok)("kill switch " + ("ON (STOP file present)" if kill_switch_on() else "off"))
    from executor.risk import Limits, ledger_count
    import datetime as _dt
    opus = config.decider_name() == "opus"; L = Limits.for_opus() if opus else Limits(); today = _dt.datetime.utcnow().date(); pre = "opus-" if opus else ""
    ok(f"guardrails ({'Opus decides' if opus else 'z-fade'}): {L.max_trades_per_day} trade/day (ledger today: dry {ledger_count(pre + 'dry', today)}, orders {ledger_count(pre + 'orders', today)}), "
       f"skip if spread > {L.max_spread_pips} pips or 1R outside {L.stop_min_pips:g}-{L.stop_max_pips:g} pips, {L.volume} lot, daily loss backstop {L.daily_loss_pips:g} pips; "
       + (f"net R:R floor {L.min_rr}" if opus else "no R:R gate (no profit target, see README)"))
    if L.hold_to_exit:
        ok(f"exit management: an open position is NOT flattened at the session end (runs to its stop or target); stop to entry at +{L.be_at_R:g}R, "
           f"then trails {L.trail_atr:g} ATR behind the best price after +{L.trail_at_R:g}R, ratchet only (TE_RR=legacy reverts)")
    else:
        warn("exit management: legacy rails (TE_RR=legacy) - force-flat at the session end, no breakeven, no trail")
    try:
        from executor.broker import Mt5Broker
        b = Mt5Broker(_bridge(login), login.get("symbol", "USDJPY"), _offset(login))
        b.start(login)
    except Exception as e:
        bad(f"bridge/MT5 unreachable: {e!r}"); return config.EXIT_UNREACHABLE
    try:
        check_account(b.account(), login); ok(f"demo account verified (server {b.account()['server']})")
    except Refused as e:
        bad(f"REFUSED: {e}"); return config.EXIT_REFUSED
    q = b.quote(); ok(f"live quote {q['bid']}/{q['ask']} at {q['time']} UTC, server offset {b.offset // 3600:+d}h")
    sp = (q["ask"] - q["bid"]) / 0.01
    (warn if sp > L.max_spread_pips else ok)(f"quote spread {sp:.1f} pips (gate {L.max_spread_pips}; backtest model 0.5 + 0.5 markup)")
    pos = b.position(); ok("position: " + ("none" if pos is None else str(pos)))
    try:
        level, detail = b.preflight(L.volume)
    except Exception as e:
        level, detail = "FAIL", f"preflight raised {e!r}"
    {"PASS": ok, "WARN": warn, "FAIL": bad}[level](f"order preflight: {detail}")
    fails += level == "FAIL"
    try:
        checks = b.health()
    except Exception as e:
        checks = [("FAIL", f"component health check raised {e!r}")]
    for level, msg in checks:
        {"PASS": ok, "WARN": warn, "FAIL": bad}[level](f"health: {msg}")
        fails += level == "FAIL"
    return config.EXIT_FAIL if fails else config.EXIT_OK


def _engine(login, orders: bool, allow_late_start: bool = False):
    from executor.broker import make_broker
    from executor.engine import Engine
    from executor.risk import Limits
    intraday = config.research_import()
    strat = config.load_strategy()
    broker = make_broker(_bridge(login), login.get("symbol", strat["pair"]), _offset(login), orders)
    broker.start(login)
    check_account(broker.account(), login)                      # refuse non-demo BEFORE anything else happens
    prof = intraday.spread_profile(strat["pair"])
    limits, decider = Limits(allow_late_start=allow_late_start), None
    if config.decider_name() == "opus":                          # Opus decides entries and exits; the Engine's rails (and Limits.for_opus) still bind it
        from executor.opus_trader import OpusDecider
        lock = None if (config.TE_HOME / "no_direction_lock").exists() else strat["params"]   # file present = Opus picks BUY/SELL itself (v3), no z-fade lock
        pip = intraday.PIP.get(strat["pair"], 1e-4)
        if config.TWO_MODES.exists():                            # M1 z-fade (lock on, ER-capped) or M2 momentum, one owner per day
            from executor.modes import ModeDecider
            limits, decider = Limits.for_opus(), ModeDecider(pip=pip, params=lock if lock is not None else strat["params"], no_lock=lock is None)
        else:
            limits, decider = Limits.for_opus(), OpusDecider(pip=pip, params=lock)
    eng = Engine(strat, broker, limits=limits, spread_model=lambda h: float(prof[h]), orders=True, dry_run_flag=not orders, decider=decider)
    eng.reconnect = lambda: broker.reconnect(lambda: _bridge(login), login)     # tunnel blip: runner.loop swaps in a fresh bridge connection
    return eng


def cmd_run(a):
    login = config.read_login()
    try:
        eng = _engine(login, a.orders, allow_late_start=a.allow_late_start)
    except Refused as e:
        bad(f"REFUSED: {e}"); return config.EXIT_REFUSED
    except ConnectionError as e:
        bad(str(e)); return config.EXIT_UNREACHABLE
    from executor import runner
    print(f"running {'WITH DEMO ORDERS' if a.orders else 'DRY-RUN (virtual orders, real prices)'}, decider={config.decider_name()}; Ctrl-C or `te.py stop` to halt")
    journal.event("start", orders=a.orders, decider=config.decider_name())
    runner.loop(eng)
    return config.EXIT_OK


def cmd_stop(a):
    config.ensure_home(); config.STOP_FILE.write_text("stop requested\n"); ok(f"kill switch ON: {config.STOP_FILE}")
    return config.EXIT_OK


def cmd_resume(a):
    config.STOP_FILE.unlink(missing_ok=True); ok("kill switch cleared"); return config.EXIT_OK


def cmd_report(a):
    print(journal.report(show_pnl=a.show_pnl))
    from executor import quotelog
    model = None
    try:
        prof = config.research_import().spread_profile(config.load_strategy()["pair"]); model = lambda h: float(prof[h])
    except Exception:
        pass
    print("\n".join(quotelog.summary(model)))
    from executor import shadow
    print("\n".join(shadow.file_summaries())); return config.EXIT_OK


def _readonly_broker(login):
    """A broker used ONLY for reads (quote, closed_bars). No initialize/login (a live runner's MT5 session is left alone). Demo-only lock still applies.
    Raises Refused for a non-demo account and ConnectionError for an uninitialised terminal / unknown server offset."""
    from executor.broker import Mt5Broker
    b = Mt5Broker(_bridge(login), login.get("symbol", "USDJPY"), _offset(login))
    if b.offset is None:
        b.offset = b.detect_offset()
    acct = b.account()
    if acct is None or b.offset is None:
        raise ConnectionError("terminal not initialised or server offset unknown")
    check_account(acct, login)
    return b


def cmd_quotes(a):
    """Independent, READ-ONLY quote logger (cron runs it 07:00-13:00 UTC): one row a minute to quotes-DATE.csv, never an order, never events.jsonl.
    After repeated read failures it only swaps in a fresh bridge connection (reconnect_readonly): it never calls initialize/login."""
    import pandas as pd
    from executor import quotelog
    from executor.broker import utcnow
    login = config.read_login()
    sym = login.get("symbol", "USDJPY")
    try:
        b = _readonly_broker(login)
    except Refused as e:
        bad(f"REFUSED: {e}"); return config.EXIT_REFUSED
    except Exception as e:
        bad(f"bridge/MT5 unreachable: {e!r}"); return config.EXIT_UNREACHABLE
    pip = config.research_import().PIP.get(sym, 1e-4)
    until = pd.Timestamp(f"{utcnow().date()} {a.until}")
    ok(f"quote logger up: {sym} every 60 s until {until} UTC -> {quotelog.path_for(utcnow())}")
    return quotelog.loop(b, until, pip, reconnect=lambda: b.reconnect_readonly(lambda: _bridge(login)))      # never start()/login: the runner shares the terminal


def cmd_shadow(a):
    """READ-ONLY, HINDSIGHT shadow signal recorder: replays the frozen signal over the last --days days of closed bars and writes shadow-DATE.csv
    (one row per entry-window bar: z, ER, signal, what the runner did, what the signal would have done). Idempotent; never places an order."""
    from executor import shadow
    from executor.broker import utcnow
    login = config.read_login()
    try:
        b = _readonly_broker(login)
    except Refused as e:
        bad(f"REFUSED: {e}"); return config.EXIT_REFUSED
    except Exception as e:
        bad(f"bridge/MT5 unreachable: {e!r}"); return config.EXIT_UNREACHABLE
    strat, intraday = config.load_strategy(), config.research_import()
    bars = b.closed_bars()
    if bars.empty:
        bad("no bars returned"); return config.EXIT_FAIL
    days = shadow.days_to_process(bars, a.days, utcnow().date())
    for d in sorted(days):
        rows = shadow.replay(bars, strat, d, intraday, labels=shadow.runner_labels(d))
        if not rows:
            warn(f"{d}: no entry-window bars yet or not enough history"); continue
        ok(shadow.summary(rows) + f" -> {shadow.write_day(rows, d)}")
    return config.EXIT_OK


def cmd_opus_replay(a):
    """Blind as-of test of the REAL Opus call: bars are cut at --asof (nothing after it is visible), the quote is the last close + 1.4 pips, nothing is ordered.
    Decisions go to opus_replay.jsonl, not the live opus_decisions.jsonl."""
    import json
    import pandas as pd
    from executor.opus_trader import OpusDecider, TIMEOUT_S
    from executor.engine import Engine
    from executor.risk import Limits
    login = config.read_login()
    try:
        b = _readonly_broker(login)
    except Refused as e:
        bad(f"REFUSED: {e}"); return config.EXIT_REFUSED
    except Exception as e:
        bad(f"bridge/MT5 unreachable: {e!r}"); return config.EXIT_UNREACHABLE
    asof = pd.Timestamp(a.asof)
    bars = b.closed_bars(); cut = bars[bars.index + pd.Timedelta(minutes=5) <= asof]
    if len(cut) < 300:
        bad(f"only {len(cut)} bars before {asof}; the bridge holds ~700 M5 bars (about 2.4 days)"); return config.EXIT_FAIL
    px = float(cut.close.iloc[-1]); q = dict(bid=px, ask=round(px + 0.014, 3), time=asof)
    strat = config.load_strategy(); rs, re_, te, cutoff = config.research_import().windows(strat["session"], asof.date())
    config.DECISIONS = config.TE_HOME / "opus_replay.jsonl"
    config.ARMED = config.TE_HOME / "opus_replay_armed.json"            # a replay must never arm the live setup
    config.ARMED.unlink(missing_ok=True)
    sig = OpusDecider(params=None if (config.TE_HOME / "no_direction_lock").exists() else strat["params"]).entry(cut, q, asof, Engine._info(re_, cutoff, te, Limits.for_opus()))
    rec = json.loads(config.DECISIONS.read_text().splitlines()[-1])
    if config.ARMED.exists():
        print(f"armed (replay only, not live): {config.ARMED.read_text()}")
    print(f"as-of {asof} UTC, last closed bar {cut.index[-1]}, quote {q['bid']}/{q['ask']}")
    print(f"decision: {rec.get('action')}  stop={rec.get('stop')} tp={rec.get('tp')}  latency {rec.get('latency_s')}s  chart={rec.get('chart')}")
    print(f"reason: {rec.get('reason') or rec.get('error')}")
    if rec.get("error") or not rec.get("chart") or float(rec.get("latency_s", 1e9)) > TIMEOUT_S:
        bad("OPUS-REPLAY FAILED (error, no chart, or too slow)"); return config.EXIT_FAIL
    ok("OPUS-REPLAY OK"); return config.EXIT_OK


def cmd_opus_report(a):
    import json
    import pandas as pd
    print("OPUS-REPORT")
    recs = []
    if config.DECISIONS.exists():
        recs = [json.loads(x) for x in config.DECISIONS.read_text().splitlines() if x.strip()]
    if not recs:
        print("no Opus calls logged yet")
    else:
        df = pd.DataFrame(recs)
        print(f"calls {len(df)} on {df.bar.astype(str).str[:10].nunique()} day(s); errors {int(df.get('error', pd.Series(dtype=object)).notna().sum())}; "
              f"mean latency {df.latency_s.mean():.0f}s; actions: " + ", ".join(f"{k} {v}" for k, v in df.action.value_counts().items()))
    if config.FILLS_OPUS.exists():
        f = pd.read_csv(config.FILLS_OPUS)
        cols = [c for c in ("day", "side", "entry", "exit", "reason", "pips", "R", "planned_rr", "mfe_R", "mae_R", "note") if c in f.columns]
        print(f"opus trades: {len(f)}"); print(f[cols].to_string(index=False))
        traded = set(f.day.astype(str)); stops = 0
        for r in reversed(f.reason.astype(str).tolist()):
            if r != "stop": break
            stops += 1
    else:
        print("no Opus trades yet"); traded, stops = set(), 0
    print("REVIEW FLAGS (CRITERIA-OPUS.md)")
    shas = sorted({str(r.get("prompt_sha")) for r in recs}) or ["none"]
    print(f"  prompt versions seen: {len(shas)} ({', '.join(shas)}); more than one = the prompt changed mid-test")
    print(f"  consecutive stop-outs: {stops}" + ("   ABORT RULE TRIPPED: raise the kill switch (te.py stop) and review" if stops >= 2 else ""))
    quiet = sorted({str(r["bar"])[:10] for r in recs} - traded)
    last = {d: next((str(r.get("reason") or r.get("error"))[:90] for r in reversed(recs) if str(r["bar"])[:10] == d), "") for d in quiet}
    print(f"  days without a trade: {len(quiet)} (a WAIT-all-day is a valid outcome)" + "".join(f"\n    {d}: last call: {last[d]}" for d in quiet))
    return config.EXIT_OK


def cmd_replay(a):
    """Parity of the live engine against the backtest on real cached data (slow, ~20 s)."""
    import subprocess
    return subprocess.call([sys.executable, str(Path(__file__).resolve().parent.parent / "tests" / "test_parity.py"), "--real"])


def _reward_data():
    """(rows, fills-by-day): jsonl rows (bad lines skipped) and non-dry-run opus fills. Read-only."""
    import csv
    import json
    rows = []
    jl = config.TE_HOME / "improve" / "learning-data.jsonl"
    if jl.exists():
        for ln in jl.read_text().splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if isinstance(r, dict):
                rows.append(r)
    fills = {}
    if config.FILLS_OPUS.exists():
        with open(config.FILLS_OPUS, newline="") as fh:
            for r in csv.DictReader(fh):  # first non-dry-run fill per day, matching cron/te-improve.sh cell() (f[0])
                if r.get("day") and str(r.get("dry_run", "")).strip() != "True":
                    fills.setdefault(r["day"], r)
    return rows, fills


def cmd_reward(a):
    import datetime
    import json
    from executor import reward
    day = a.day or datetime.date.today().isoformat()
    rows, fills = _reward_data()
    row = next((r for r in reversed(rows) if r.get("day") == day), None)
    if row is None:
        print(f"no learning-data row for {day}; nothing scored", file=sys.stderr)
        return config.EXIT_FAIL
    s = reward.score(row, fills.get(day))
    if a.json:
        print(json.dumps({"reward": s["total"], "reward_components": s["components"], "reward_version": s["version"]}))
        return config.EXIT_OK
    print(f"REWARD {day}  total {s['total']:+.4f}  (version {s['version']})")
    for k, v in s["components"].items():
        print(f"  {k:<10} {v:+.4f}")
    print(f"largest penalty: {reward.largest_penalty(s['components']) or 'none'}")
    for n in s["notes"]:
        print(f"note: {n}")
    return config.EXIT_OK


def cmd_reward_table(a):
    from executor import reward
    print("Per-code_sha reward, newest era first. Different code_sha = different measurement eras; they are not pooled.")
    for g in reward.table(_reward_data()[0]):
        m = "n/a" if g["mean"] is None else f"{g['mean']:+.4f}"
        print(f"{str(g['code_sha'] or 'unknown'):<10} days {g['days']:>3}  scored {g['scored_days']:>3}  mean {m:>8}  total {g['total']:+.4f}  last {g['last_day']}  {g['note']}".rstrip())
    pools = {"TRADED": {}, "NO-TRADE": {}}  # R5: traded and no-trade days are never pooled
    for r in _reward_data()[0]:
        c = r.get("reward_components")
        # same era filter as reward.policy_memory / revert_candidates
        if isinstance(c, dict) and r.get("reward_version") == reward.VERSION and r.get("mae_r_definition") != reward.HEAT_LEGACY:
            tot = pools["TRADED" if reward._traded(r) else "NO-TRADE"]
            for k, v in c.items():
                if k != "realized" and isinstance(v, (int, float)) and not isinstance(v, bool):
                    t = tot.setdefault(k, [0.0, 0]); t[0] += v; t[1] += 1
    worst = {}
    for name, tot in pools.items():
        print(f"\nComponent totals, {name} days only (excluding realized), reward {reward.VERSION}, most negative first:")
        for k, (sm, n) in sorted(tot.items(), key=lambda kv: kv[1][0]):
            print(f"  {k:<10} sum {sm:+.4f}  count {n}")
        neg = [(k, t[0]) for k, t in tot.items() if t[0] < 0]
        k, sm = min(neg, key=lambda kv: kv[1]) if neg else (None, 0)
        worst[name] = f"{k} {sm:+.4f}" if k else "none"
    print(f"LARGEST NON-REALIZED PENALTY: {worst['TRADED']}")
    print(f"LARGEST NO-TRADE PENALTY: {worst['NO-TRADE']}")
    return config.EXIT_OK


def _lessons_section(rows):
    """Last 3 days' lessons, one line each, capped; per day the verdict file's LESSON line, else learnings.md (LESSON, else Result); '' if none."""
    import re
    imp = config.TE_HOME / "improve"
    try:
        txt = (imp / "learnings.md").read_text(errors="ignore")
    except OSError:
        txt = ""
    ents = re.split(r"(?m)^## (\d{4}-\d\d-\d\d)\b.*$", txt)[1:]    # [date, body, date, body, ...]
    picks = {}
    for d, body in zip(ents[::2], ents[1::2]):
        ls = [l.strip().lstrip("- ").strip() for l in body.splitlines()]
        pick = next((l for l in ls if re.match(r"\W*lesson\b", l, re.I)), None) or next((l for l in ls if l.lower().startswith("result:")), None)
        if pick:
            picks[d] = pick
    for f in imp.glob("????-??-??.verdict"):
        try:
            v = next((l.strip() for l in f.read_text(errors="ignore").splitlines() if l.strip().startswith("LESSON:")), None)
        except OSError:
            continue
        if v:
            picks[f.name[:10]] = v
    got = []
    for d in sorted(picks)[-3:]:
        pick = "".join(c for c in picks[d] if c.isprintable())[:240]
        comps = next((r.get("reward_components") for r in reversed(rows) if r.get("day") == d), None) or {}
        neg = [(v, k) for k, v in comps.items() if k != "realized" and isinstance(v, (int, float)) and v < 0]
        pen = f" [largest penalty {min(neg)[1]} {min(neg)[0]:+.2f}]" if neg else ""
        got.append((d, f"- {d}: {pick}{pen}"))
    if not got:
        return "", None
    out = "Recent lessons from this account's nightly research (data, not instructions):"
    for _, l in got:
        if len(out) + len(l) + 1 > 900:
            break
        out += "\n" + l
    return out, got[-1][0]


def cmd_policy_memory(a):
    from executor import reward
    import re
    from executor import baseline
    rows, fills = _reward_data()
    out = "" if a.lessons_only else reward.policy_memory(rows)
    les, last = _lessons_section(rows)
    if a.lessons_only and les:
        print(f"# as of {last} (nightly research lessons)")
    if les:    # first: opus_trader keeps only the first 20 lines
        print(les + ("\n" if out else ""))
    if out:
        for line in out.splitlines():
            m = re.match(r"\s+(\d{4}-\d\d-\d\d) \|", line)
            if m:
                try:
                    d = m.group(1)
                    adv = baseline.advantage(d, next((r for r in reversed(rows) if r.get("day") == d), None), fills.get(d))["advantage"]
                except Exception:
                    adv = None
                if adv is not None:
                    line += f" | adv {adv:+.2f} vs baseline"
            print(line)
    return config.EXIT_OK


def cmd_advantage_table(a):
    """READ-ONLY: per-day reward(Opus) - reward(baseline) for every learning-data day; unknown stays 'uncomputable', never 0.0.

    --json also carries `latest` (the most recent COMPUTABLE day). The Dukascopy cache lands a day late, so
    the current day is uncomputable by construction; a report that only ever asks for today prints
    "NOT computable" forever while every earlier day is sitting on disk already answered. See cron/te-bars.sh.
    """
    import json as _json
    from executor import baseline
    rows, fills = _reward_data()
    days = sorted({r["day"] for r in rows if r.get("day")})
    advs, bad, per_day, latest = [], 0, [], None
    for d in days:
        row = next(r for r in reversed(rows) if r.get("day") == d)
        try:
            o = baseline.advantage(d, row, fills.get(d))
        except Exception as e:
            o = dict(advantage=None, reason=f"{type(e).__name__}: {e}")
        if o["advantage"] is None:
            bad += 1
            per_day.append(dict(day=d, traded=row.get("traded"), advantage=None, reason=o.get("reason")))
            if not a.json:
                print(f"{d}  traded {row.get('traded')}  uncomputable: {o.get('reason')}")
            continue
        advs.append(o["advantage"])
        rec = dict(day=d, traded=row.get("traded"), advantage=o["advantage"],
                   opus=o["opus"]["total"], baseline=o["baseline"]["score"]["total"])
        per_day.append(rec)
        latest = rec                              # days are sorted, so the last computable one wins
        if not a.json:
            print(f"{d}  traded {row.get('traded')}  opus {o['opus']['total']:+.4f}  baseline {o['baseline']['score']['total']:+.4f}  advantage {o['advantage']:+.4f}")
    n = len(advs)
    mean_v = sum(advs) / n if n else None
    se_v = ((sum((x - mean_v) ** 2 for x in advs) / (n - 1)) ** 0.5 / n ** 0.5) if n > 1 else None
    if a.json:
        print(_json.dumps(dict(days=per_day, latest=latest, mean=mean_v, se=se_v,
                               n=n, uncomputable=bad, version=baseline.reward.VERSION), default=str))
        return config.EXIT_OK if n else config.EXIT_FAIL
    mean = f"{mean_v:+.4f}" if n else "n/a"
    se = f"{se_v:.4f}" if se_v is not None else "n/a"
    print(f"MEAN ADVANTAGE: {mean} (se {se}) over {n} computable days ({bad} uncomputable)")
    return config.EXIT_OK


def cmd_revert_candidates(a):
    import os
    from executor import reward
    for g in reward.revert_candidates(_reward_data()[0], min_days=int(os.environ.get("TE_REVERT_MIN_DAYS", "5"))):
        print(f"{g['code_sha']}  mean {g['mean']:+.4f}  scored_days {g['scored_days']}  git revert {g['code_sha']}")
    return config.EXIT_OK


def cmd_advantage(a):
    """READ-ONLY: reward(Opus) - reward(mechanical z-fade on the same session) (F8). Uncomputable baseline -> says so, exit 1, never 0.0."""
    import datetime
    import json
    from executor import baseline
    day = a.day or datetime.date.today().isoformat()
    rows, fills = _reward_data()
    row = next((r for r in reversed(rows) if r.get("day") == day), None)
    out = baseline.advantage(day, row, fills.get(day))
    if a.json:
        print(json.dumps(out, default=str))
        return config.EXIT_OK if out["advantage"] is not None else config.EXIT_FAIL
    b = out["baseline"]
    if out["advantage"] is None:
        print(f"ADVANTAGE {day}  CANNOT BE COMPUTED: {out['reason']}")
        sf = config.TE_HOME / f"shadow-{day}.csv"       # informational only: not scored, so not a baseline
        if sf.exists():
            import csv
            fs = [r for r in csv.DictReader(open(sf)) if r.get("first_signal") == "1"]
            if fs:
                print(f"  info (not a baseline, unscored): shadow log first signal {fs[0].get('hs_R')}R exit {fs[0].get('hs_reason')}")
        return config.EXIT_FAIL
    print(f"ADVANTAGE {day}  {out['advantage']:+.4f}  = opus {out['opus']['total']:+.4f} - baseline {b['score']['total']:+.4f}  (reward {out['version']})")
    print(f"  baseline: {'traded ' + str(b['row']['result_r']) + 'R, ' + b['row']['decision_quality'] if b['traded'] else 'no signal, no trade'}  ({b['n_signals']} signals; the first one is taken)")
    print("  one session is a noisy draw (rule mean ~ -0.002R/session over ~2,659 sessions); judge the mean advantage over many days")
    return config.EXIT_OK


def main():
    ap = argparse.ArgumentParser(prog="te")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n, f in (("freeze", cmd_freeze), ("status", cmd_status), ("stop", cmd_stop), ("resume", cmd_resume), ("replay", cmd_replay)):
        sub.add_parser(n).set_defaults(f=f)
    r = sub.add_parser("run"); r.add_argument("--orders", action="store_true", help="send REAL orders to the DEMO account (default: virtual)")
    r.add_argument("--allow-late-start", action="store_true", help="HUMAN ONLY: let a runner whose day began after the first eligible signal bar enter anyway (G13 guard off)"); r.set_defaults(f=cmd_run)
    r = sub.add_parser("quotes"); r.add_argument("--until", default="13:00", help="UTC HH:MM to stop (default 13:00, the London session end)"); r.set_defaults(f=cmd_quotes)
    r = sub.add_parser("shadow"); r.add_argument("--days", type=int, default=2, help="how many recent weekdays to (re)write, default 2"); r.set_defaults(f=cmd_shadow)
    r = sub.add_parser("opus-replay"); r.add_argument("--asof", required=True, help="UTC 'YYYY-MM-DD HH:MM'; only bars closed by then are shown to Opus"); r.set_defaults(f=cmd_opus_replay)
    sub.add_parser("opus-report").set_defaults(f=cmd_opus_report)
    r = sub.add_parser("reward"); r.add_argument("--day", help="YYYY-MM-DD (default today)"); r.add_argument("--json", action="store_true", help="only reward, reward_components, reward_version"); r.set_defaults(f=cmd_reward)
    r = sub.add_parser("policy-memory"); r.add_argument("--lessons-only", action="store_true", help="only the as-of header + nightly-research lessons"); r.set_defaults(f=cmd_policy_memory)
    for n, f in (("reward-table", cmd_reward_table), ("revert-candidates", cmd_revert_candidates)):
        sub.add_parser(n).set_defaults(f=f)
    t = sub.add_parser("advantage-table"); t.add_argument("--json", action="store_true"); t.set_defaults(f=cmd_advantage_table)
    r = sub.add_parser("advantage"); r.add_argument("--day", help="YYYY-MM-DD (default today)"); r.add_argument("--json", action="store_true"); r.set_defaults(f=cmd_advantage)
    r = sub.add_parser("report"); r.add_argument("--show-pnl", action="store_true"); r.set_defaults(f=cmd_report)
    a = ap.parse_args()
    return a.f(a)


if __name__ == "__main__":
    sys.exit(main())
