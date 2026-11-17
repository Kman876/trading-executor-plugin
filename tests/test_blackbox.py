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


if __name__ == "__main__":
    test_flags_and_report()
