import importlib.util, json, os, sys, tempfile, pathlib
d = tempfile.mkdtemp(); os.environ["TE_HOME"] = d
spec = importlib.util.spec_from_file_location("bb", pathlib.Path(__file__).parent.parent / "scripts/blackbox.py")
bb = importlib.util.module_from_spec(spec); spec.loader.exec_module(bb)

def test_flags_and_report():
    box = bb.Box("2099-01-01")
    box.events.off = 0
    (pathlib.Path(d) / "events.jsonl").write_text(
        json.dumps({"ts": "2026-11-03T08:05:03Z", "kind": "step", "status": "x"}) + "\n" +
        json.dumps({"ts": "2026-11-03T08:11:20Z", "kind": "step", "status": "x"}) + "\n" +   # 80 s after its bar
        json.dumps({"ts": "2026-11-03T08:15:03Z", "kind": "error", "error": "RuntimeError('boom')"}) + "\n")
    (pathlib.Path(d) / "opus_decisions.jsonl").write_text(json.dumps({"bar": "2026-11-16 09:00:00", "kind": "entry", "action": "WAIT", "error": "RuntimeError(\"claude exit 1: You've hit your 5-hour limit\")"}) + "\n")
    box.opus.off = 0
    box.tick()
    flags = (pathlib.Path(d) / "blackbox/FLAGS-2099-01-01.txt").read_text()
    assert "opus_error: Opus call failed on bar 2026-11-16 09:00:00" in flags and "5-hour limit" in flags
    assert "slowstep" in flags and "runner_error: RuntimeError('boom')" in flags
    assert box.consec("k", True) is False and box.consec("k", True) is True and box.consec("k", False) is False
    bb.report("2099-01-01")
    rep = (pathlib.Path(d) / "blackbox/REPORT-2099-01-01.md").read_text()
    assert "First thing that went wrong" in rep and "slow step: 80s" in rep

def test_exit_reaches_blackbox():
    box = bb.Box("2099-01-02")
    box.events.off = 0
    (pathlib.Path(d) / "events.jsonl").write_text(json.dumps({"ts": "2099-01-02T11:35:25Z", "kind": "exited", "side": -1, "entry": 161.554, "price": 161.555, "why": "stop", "pips": -0.1, "R": -0.008, "exit_t": "2099-01-02 11:35:25"}) + "\n")
    box.tick()
    rows = [json.loads(l) for l in open(pathlib.Path(d) / "blackbox/2099-01-02.jsonl")]
    assert any(r["kind"] == "event" and r["ev"]["kind"] == "exited" and r["ev"]["why"] == "stop" for r in rows)


def test_skips_and_stop_moves_reach_blackbox():
    box = bb.Box("2099-01-03")
    box.events.off = 0
    (pathlib.Path(d) / "events.jsonl").write_text(
        json.dumps({"ts": "2099-01-03T09:00:01Z", "kind": "skip_spread", "bar": "2099-01-03 09:00", "spread_pips": 3.2, "max": 1.5}) + "\n" +
        json.dumps({"ts": "2099-01-03T09:05:01Z", "kind": "stop_moved", "new_stop": 161.5}) + "\n")
    box.tick()
    rows = [json.loads(l) for l in open(pathlib.Path(d) / "blackbox/2099-01-03.jsonl")]
    kinds = [r["ev"]["kind"] for r in rows if r["kind"] == "event"]
    assert kinds == ["skip_spread", "stop_moved"], kinds
    assert [r for r in rows if r["kind"] == "event"][0]["ev"]["spread_pips"] == 3.2


if __name__ == "__main__":
    test_flags_and_report()
    test_exit_reaches_blackbox()
    test_skips_and_stop_moves_reach_blackbox()
