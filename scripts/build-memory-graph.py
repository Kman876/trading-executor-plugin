#!/usr/bin/env python
"""Build the executor's memory graph from learning-data.jsonl and fills-opus.csv.

The graph groups sessions by failure mode, tracks which corrections worked and which
didn't, and produces a compact JSON file the trader reads before each session.

Usage: python -I scripts/build-memory-graph.py [--out PATH]
Default output: ~/.trading-executor/improve/memory-graph.json
"""
from __future__ import annotations
import csv, json, os, sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from executor import config, reward

OUT = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else config.TE_HOME / "improve" / "memory-graph.json"


def load_rows():
    """All learning-data rows, deduped by day (last row wins)."""
    jl = config.TE_HOME / "improve" / "learning-data.jsonl"
    byday = {}
    if jl.exists():
        for ln in jl.read_text().splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("day"):
                byday[r["day"]] = r
    return sorted(byday.values(), key=lambda r: r.get("day", ""))


def load_fills():
    fills = {}
    if config.FILLS_OPUS.exists():
        with open(config.FILLS_OPUS, newline="") as fh:
            for f in csv.DictReader(fh):
                if f.get("day") and str(f.get("dry_run", "")).strip() != "True":
                    fills.setdefault(f["day"], f)
    return fills


def load_hindsight():
    """Load Opus hindsight replay records, keyed by day."""
    hs = {}
    jl = config.TE_HOME / "improve" / "opus-hindsight.jsonl"
    if jl.exists():
        for ln in jl.read_text().splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("day"):
                hs[r["day"]] = r
    # also check individual day files
    imp = config.TE_HOME / "improve"
    for f in sorted(imp.glob("opus-hindsight-*.json")):
        try:
            r = json.loads(f.read_text())
            if isinstance(r, dict) and r.get("day"):
                hs[r["day"]] = r
        except (ValueError, OSError):
            pass
    return hs


def largest_penalty(c):
    if not isinstance(c, dict):
        return None
    neg = {k: v for k, v in c.items() if isinstance(v, (int, float)) and v < -0.001 and k != "realized"}
    return min(neg, key=neg.get) if neg else None


def build_graph(rows, fills, hindsight=None):
    """Build a memory graph with nodes (sessions) and edges (shared patterns)."""
    hindsight = hindsight or {}
    nodes = []
    by_penalty = defaultdict(list)
    by_label = defaultdict(list)
    by_hypothesis = defaultdict(list)

    for r in rows:
        day = r.get("day", "?")
        traded = r.get("traded", False)
        fill = fills.get(day, {})

        node = {
            "day": day,
            "traded": traded,
            "result_r": r.get("result_r"),
            "mfe_r": r.get("mfe_r"),
            "mae_r": r.get("mae_r"),
            "exit_reason": r.get("exit_reason"),
            "decision_quality": r.get("decision_quality"),
            "reward": r.get("reward"),
            "planned_tp_r": r.get("planned_tp_r"),
            "change": r.get("change"),
            "hypothesis": r.get("hypothesis"),
            "hypothesis_status": r.get("hypothesis_status"),
        }

        # shadow data
        for k in ("shadow_signals", "shadow_first_signal", "shadow_best_R", "shadow_worst_R", "shadow_setup_existed"):
            if k in r:
                node[k] = r[k]

        # fill details
        if fill:
            node["entry_time"] = fill.get("entry_t")
            node["exit_time"] = fill.get("exit_t")
            node["spread_live"] = _float(fill.get("spread_pips_live"))
            node["slip_pips"] = _float(fill.get("slip_pips"))
            if fill.get("note"):
                node["opus_note"] = fill["note"][:200]

        # opus hindsight replay
        hs = hindsight.get(day)
        if hs:
            node["opus_hindsight"] = {
                "action": hs.get("action"),
                "reason": (hs.get("reason") or "")[:200],
                "armed": hs.get("armed"),
                "had_signal": hs.get("had_signal"),
                "latency_s": hs.get("latency_s"),
                "error": hs.get("error"),
            }

        # reward breakdown
        rc = r.get("reward_components", {})
        pen = largest_penalty(rc)
        if pen:
            node["largest_penalty"] = pen
            by_penalty[pen].append(day)

        label = r.get("decision_quality")
        if label:
            by_label[label].append(day)

        hyp = r.get("hypothesis")
        if hyp:
            by_hypothesis[hyp].append(day)

        nodes.append(node)

    # edges: days that share a failure mode
    edges = []
    for penalty, days in by_penalty.items():
        if len(days) > 1:
            edges.append({"type": "shared_penalty", "penalty": penalty, "days": days})

    # correction tracking: did a change made after day X improve scores?
    corrections = []
    for i, r in enumerate(rows):
        if r.get("change") and i + 1 < len(rows):
            before = [n for n in rows[:i + 1] if n.get("traded") and n.get("reward") is not None]
            after = [n for n in rows[i + 1:] if n.get("traded") and n.get("reward") is not None]
            if before and after:
                corrections.append({
                    "day": r["day"],
                    "change": r["change"],
                    "reward_before": round(sum(b["reward"] for b in before[-3:]) / min(3, len(before)), 3),
                    "reward_after": round(sum(a["reward"] for a in after[:3]) / min(3, len(after)), 3),
                    "sample_after": len(after),
                })

    # summary stats
    traded_rows = [n for n in nodes if n["traded"] and n.get("reward") is not None]
    summary = {
        "total_days": len(nodes),
        "traded_days": len(traded_rows),
        "wins": sum(1 for n in traded_rows if (n.get("result_r") or 0) >= 0.25),
        "losses": sum(1 for n in traded_rows if (n.get("result_r") or 0) <= -0.5),
        "scratches": sum(1 for n in traded_rows if -0.5 < (n.get("result_r") or 0) < 0.25),
        "mean_reward": round(sum(n["reward"] for n in traded_rows) / max(1, len(traded_rows)), 3) if traded_rows else None,
        "penalty_counts": {k: len(v) for k, v in sorted(by_penalty.items(), key=lambda x: -len(x[1]))},
        "label_counts": {k: len(v) for k, v in sorted(by_label.items(), key=lambda x: -len(x[1]))},
    }

    return {
        "version": 1,
        "generated": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "summary": summary,
        "sessions": nodes,
        "shared_patterns": edges,
        "corrections": corrections,
    }


def _float(v):
    if v is None:
        return None
    try:
        f = float(v)
        return round(f, 3) if f == f else None
    except (ValueError, TypeError):
        return None


def render_for_trader(graph):
    """Produce a compact text block the trader reads before each session.

    Structured for an ADHD reader: patterns first, then the last 5 sessions,
    then corrections that worked or failed.
    """
    s = graph["summary"]
    lines = [
        f"# Memory graph ({s['total_days']} days, {s['traded_days']} traded, generated {graph['generated'][:10]})",
        "",
    ]

    # top failure modes
    if s["penalty_counts"]:
        lines.append("## Recurring penalties")
        for pen, count in list(s["penalty_counts"].items())[:5]:
            lines.append(f"  {pen}: {count} day(s)")
        lines.append("")

    # last 5 sessions with key data
    lines.append("## Recent sessions")
    for n in graph["sessions"][-5:]:
        tag = "TRADED" if n["traded"] else "WAIT"
        r = f"R={n['result_r']:+.2f}" if n.get("result_r") is not None else ""
        pen = f" [penalty: {n['largest_penalty']}]" if n.get("largest_penalty") else ""
        shadow = f" (shadow: {n.get('shadow_signals', 0)} signals, best {n.get('shadow_best_R', '?')}R)" if n.get("shadow_signals") else ""
        note = f" Opus: {n.get('opus_note', '')[:100]}" if n.get("opus_note") else ""
        hs = n.get("opus_hindsight", {})
        hs_tag = f" [hindsight: {hs.get('action', '?')}]" if hs else ""
        lines.append(f"  {n['day']}: {tag} {r} {n.get('decision_quality', '?')}{pen}{shadow}{hs_tag}{note}")
    lines.append("")

    # corrections
    if graph["corrections"]:
        lines.append("## Corrections made")
        for c in graph["corrections"][-3:]:
            delta = c["reward_after"] - c["reward_before"]
            verdict = "improved" if delta > 0.1 else "worsened" if delta < -0.1 else "no clear effect"
            lines.append(f"  {c['day']}: {c['change']} -> {verdict} ({c['reward_before']:+.2f} -> {c['reward_after']:+.2f}, {c['sample_after']} days after)")
        lines.append("")

    # open hypotheses
    open_hyp = [n for n in graph["sessions"] if n.get("hypothesis") and n.get("hypothesis_status") in ("new", "untested")]
    if open_hyp:
        lines.append("## Open hypotheses")
        for h in open_hyp[-3:]:
            lines.append(f"  {h['day']}: {h['hypothesis']}")
        lines.append("")

    return "\n".join(lines)


if __name__ == "__main__":
    rows = load_rows()
    fills = load_fills()
    hs = load_hindsight()
    graph = build_graph(rows, fills, hs)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(graph, indent=1, default=str))

    # also write the trader-readable version
    text_path = OUT.with_suffix(".txt")
    text_path.write_text(render_for_trader(graph))

    print(f"graph: {len(graph['sessions'])} sessions, {len(graph['shared_patterns'])} patterns, {len(graph['corrections'])} corrections -> {OUT}")
    print(f"trader view: {text_path}")
