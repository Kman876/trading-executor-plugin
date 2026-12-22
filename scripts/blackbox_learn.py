"""Learner input from the black box: blackbox/<date>.jsonl -> labelled rows, after a data-quality filter.
  skipped signals (skip*, missed_signal, would_enter, order_rejected) -> label "skipped" + reason
  exited -> label "trade" with R; entered with no exit -> exit taken from fills-opus.csv (source csv), else "incomplete" (never an outcome)
Filter drops: stop-outs with |pips| < cost_pips (cost noise), duplicate events, incomplete trades. Every drop logged to blackbox/FILTER-<day>.log.
Usage: blackbox_learn.py [day ...]   (default: all days). Read-only except the FILTER log."""
import csv, json, os, sys, collections
from pathlib import Path

HOME = Path(os.environ.get("TE_HOME", Path.home() / ".trading-executor"))
SKIP = ("skip", "missed_signal", "would_enter", "order_rejected")
REASON = ("reason", "why", "error", "spread_pips", "max", "cap")

def csv_exit(day, entry_t, fills=None):
    """Closed trade row from fills-opus.csv matched by day + entry time, or None."""
    p = Path(fills) if fills else HOME / "fills-opus.csv"
    for r in (csv.DictReader(open(p)) if p.exists() else []):
        if r.get("day") == day and r.get("entry_t") == entry_t and r.get("exit_t") and r.get("R") not in (None, "", "nan"):
            return r
    return None

def load_day(day, bbdir=None, fills=None):
    """Return (rows, counts). rows = list of dicts {day, label, kind, ts, reason, ev}; label in skipped|trade|incomplete."""
    bb = Path(bbdir) if bbdir else HOME / "blackbox"
    rows, cnt, log, seen, entered, exited = [], collections.Counter(), [], set(), [], []
    def drop(why, ev): cnt[why] += 1; log.append(f"{day} DROP {why}: {ev.get('kind')} ts={ev.get('ts')} {json.dumps(ev, sort_keys=True)[:160]}")
    p = bb / f"{day}.jsonl"
    for ln in (open(p) if p.exists() else []):
        try: r = json.loads(ln)
        except ValueError: continue
        ev = r.get("ev") if r.get("kind") == "event" else None
        if not isinstance(ev, dict): continue
        key = json.dumps(ev, sort_keys=True)
        if key in seen: drop("duplicate", ev); continue
        seen.add(key)
        k = str(ev.get("kind", ""))
        if k.startswith(SKIP) or k in SKIP:
            rows.append(dict(day=day, label="skipped", kind=k, ts=ev.get("ts"), reason=k + ":" + ",".join(f"{x}={ev[x]}" for x in REASON if x in ev), ev=ev))
        elif k == "entered": entered.append(ev)
        elif k == "exited":
            cost, pips = ev.get("cost_pips"), ev.get("pips")
            if "stop" in str(ev.get("why", "")) and isinstance(cost, (int, float)) and isinstance(pips, (int, float)) and abs(pips) < cost:
                drop("stopout_below_cost", ev); continue
            exited.append(ev)
            rows.append(dict(day=day, label="trade", kind=k, ts=ev.get("ts"), reason=ev.get("why"), R=ev.get("R"), ev=ev))
    # pair by entry order: the first len(exited) entries have an exit; the rest are open/lost (incomplete)
    for ev in entered[len(exited):]:
        c = csv_exit(day, ev.get("entry_t"), fills)
        if c:  # no exited event: take the exit from the fills csv
            x = dict(ts=c["exit_t"], kind="exited", why=c["reason"], exit=float(c["exit"]), R=float(c["R"]), pips=float(c["pips"]), source="csv")
            rows.append(dict(day=day, label="trade", kind="exited", ts=x["ts"], reason=x["why"], R=x["R"], source="csv", ev=x))
            continue
        drop("incomplete_no_exit", ev)
        rows.append(dict(day=day, label="incomplete", kind="entered", ts=ev.get("ts"), reason="no exit", ev=ev))
    if log and p.exists():
        with open(bb / f"FILTER-{day}.log", "w") as f: f.write("\n".join(log) + "\n")
    return rows, cnt

def load_all(days=None, bbdir=None, fills=None):
    bb = Path(bbdir) if bbdir else HOME / "blackbox"
    days = days or sorted(p.stem for p in bb.glob("????-??-??.jsonl"))
    rows, cnt = [], collections.Counter()
    for d in days:
        r, c = load_day(d, bb, fills); rows += r; cnt.update(c)
    return rows, cnt

if __name__ == "__main__":
    rows, cnt = load_all(sys.argv[1:] or None)
    print("labels:", dict(collections.Counter(r["label"] for r in rows)), "dropped:", dict(cnt))
