import importlib.util, json, pathlib, sys, tempfile
spec = importlib.util.spec_from_file_location("bl", pathlib.Path(__file__).parent.parent / "scripts/blackbox_learn.py")
bl = importlib.util.module_from_spec(spec); spec.loader.exec_module(bl)
d = pathlib.Path(tempfile.mkdtemp())
def ev(**k): return json.dumps({"kind": "event", "ev": k}) + "\n"
(d / "2099-01-01.jsonl").write_text(
    ev(ts="a", kind="entered", side=1, entry=1.0) + ev(ts="a", kind="entered", side=1, entry=1.0) +   # exact duplicate
    ev(ts="b", kind="entered", side=-1, entry=2.0) +                                                   # never exits
    ev(ts="c", kind="exited", why="stop", pips=-0.1, cost_pips=0.5, R=-0.01) +                        # below cost: noise
    ev(ts="d", kind="exited", why="stop", pips=-5, cost_pips=0.5, R=-1) +                             # real loss
    ev(ts="e", kind="skip_spread", spread_pips=3.2, max=1.5) + ev(ts="f", kind="order_rejected", error="x") +
    ev(ts="g", kind="step"))
rows, cnt = bl.load_day("2099-01-01", d)
lab = [r["label"] for r in rows]
assert lab.count("trade") == 1 and lab.count("skipped") == 2 and lab.count("incomplete") == 1, lab
assert dict(cnt) == {"duplicate": 1, "stopout_below_cost": 1, "incomplete_no_exit": 1}, cnt
assert all(r["reason"] for r in rows if r["label"] == "skipped")
assert len((d / "FILTER-2099-01-01.log").read_text().splitlines()) == 3
# csv fallback: entered with no exited event takes exit from fills csv; no csv row -> incomplete
d2 = pathlib.Path(tempfile.mkdtemp()); f = d2 / "fills.csv"
f.write_text("day,entry_t,exit_t,exit,reason,pips,R\n2026-12-09,2026-12-09 10:25:03,2026-12-09 13:01:57,161.153,stop,-12.9,-1.015748031496137\n2026-12-14,2026-12-14 11:00:03,2026-12-14 12:22:40,161.875,stop,-9.7,-1.0\n")
for day, et, R in (("2026-12-09", "2026-12-09 10:25:03", -1.0157), ("2026-12-14", "2026-12-14 11:00:03", -1.0)):
    (d2 / f"{day}.jsonl").write_text(ev(ts=et, kind="entered", side=1, entry=1.0, entry_t=et))
    rows, _ = bl.load_day(day, d2, f)
    assert [r["label"] for r in rows] == ["trade"] and rows[0]["source"] == "csv" and abs(rows[0]["R"] - R) < 1e-3 and rows[0]["R"] < 0, rows
(d2 / "2026-12-15.jsonl").write_text(ev(ts="x", kind="entered", side=1, entry=1.0, entry_t="2026-12-15 09:00:00"))
assert [r["label"] for r in bl.load_day("2026-12-15", d2, f)[0]] == ["incomplete"]
rows, cnt = bl.load_all(bbdir=bl.HOME / "blackbox")   # real files, read-only (writes only FILTER-*.log)
print("real:", len(rows), dict(cnt)); print("OK")
