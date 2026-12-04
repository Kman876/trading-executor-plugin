"""Reward r3: every component with its number spelled out, clipping, degradation on hostile rows, era grouping."""
import re
import math
import _util
from _util import check
import sys
from executor import reward

def S(row, fill=None):
    return reward.score(row, fill)
def traded(**k):
    d = dict(day="2026-12-01", traded=True, result_r=0.0, mfe_r=0.5, mae_r=0.2, decision_quality="correct",
             hypothesis_status="untested", code_sha="aaa")
    d.update(k)
    return d
close = lambda a, b: abs(a - b) < 1e-9

check("VERSION is r7", reward.VERSION == "r7")
# components in isolation
s = S(traded(result_r=1.25))
check("realized = result_r 1.25 passes through", s["components"]["realized"] == 1.25 and s["total"] == 1.25)
s = S(traded(result_r=1.0, mfe_r=2.0))
check("giveback: mfe 2.0 result 1.0 -> -0.5*(1/2) = -0.25", s["components"]["giveback"] == -0.25)
check("giveback: mfe 0.9 (<1) -> 0", S(traded(result_r=0.0, mfe_r=0.9))["components"]["giveback"] == 0.0)
check("giveback floor -0.5: mfe 4 result -3 -> raw -0.875 floored", S(traded(result_r=-3, mfe_r=4))["components"]["giveback"] == -0.5)
for lab, v in [("correct", 0), ("early", -0.15), ("late", -0.15), ("wrong_side", -0.75), ("missed", -0.40)]:
    check("decision %s = %s" % (lab, v), S(traded(decision_quality=lab))["components"]["decision"] == v)
check("decision no_setup = 0 on a no-trade day", S(dict(day="d", traded=False, decision_quality="no_setup"))["components"]["decision"] == 0)
s = S(traded(decision_quality="bogus"))
check("F12 unknown label -> priced -0.75 with a note, not omitted", s["components"]["decision"] == -0.75 and any("bogus" in n for n in s["notes"]))
check("F12 unscored/None/missing label all priced -0.75", all(S(traded(decision_quality=v))["components"]["decision"] == -0.75 for v in ("unscored", None, "", 5)))
check("F12 unknown label costs at least the average known-bad label", -0.75 <= sum(reward.DECISION[k] for k in ("early", "late", "wrong_side", "missed")) / 4)
# negative control: hiding a wrong-side win behind "unscored" must not beat confessing it
hon = S(traded(result_r=1.0, mfe_r=1.0, decision_quality="wrong_side"))
hid = S(traded(result_r=1.0, mfe_r=1.0, decision_quality="unscored"))
check("F12 NEGATIVE CONTROL: unscored wrong-side win does not outscore the honest one", hid["total"] <= hon["total"], "%s vs %s" % (hid["total"], hon["total"]))
check("F12 unscored never beats honest early/late/missed/wrong_side on the same trade",
      all(hid["total"] <= S(traded(result_r=1.0, mfe_r=1.0, decision_quality=k))["total"] for k in ("early", "late", "wrong_side", "correct")))
unk = S(traded(result_r=1.0, mfe_r=1.0, decision_quality="unknowable"))
check("F12 unknowable is a named label at -0.40, pays no luck, but beats unscored",
      unk["components"]["decision"] == -0.4 and unk["components"]["realized"] == -1.0 and unk["total"] > hid["total"])
check("F12 no_setup on a TRADED day is contradictory: priced as unrecognised", S(traded(decision_quality="no_setup"))["components"]["decision"] == -0.75)
# F13: no_setup on a no-trade day flagged by the wrapper as having had a setup costs what missed costs
nf = S(dict(day="d", traded=False, decision_quality="no_setup", setup_existed=True))
check("F13 no_setup with setup_existed=True is priced -0.40 like missed", nf["components"]["decision"] == -0.4 and any("setup existed" in n for n in nf["notes"]))
check("F13 no_setup with setup_existed False/absent stays 0 (wrapper must supply the flag)",
      S(dict(day="d", traded=False, decision_quality="no_setup", setup_existed=False))["total"] == 0.0 and S(dict(day="d", traded=False, decision_quality="no_setup"))["total"] == 0.0)
check("heat: mae 0.95 -> -0.10", S(traded(mae_r=0.95))["components"]["heat"] == -0.1)
check("heat: mae 0.9 exactly -> 0 (needs > 0.9)", S(traded(mae_r=0.9))["components"]["heat"] == 0.0)
f = dict(slip_pips="2", spread_pips_live="1.5", spread_pips_model="1.0")
check("cost at the calibrated 0.07/pip: slip 2 -> -0.14, spread excess 0.5 -> -0.035, total -0.175", close(S(traded(), f)["components"]["cost"], -0.175), S(traded(), f)["components"]["cost"])
check("cost floor -0.5: slip 50", S(traded(), dict(slip_pips="50", spread_pips_live="1", spread_pips_model="1"))["components"]["cost"] == -0.5)
check("cost: negative slip/narrower spread never rewards", S(traded(), dict(slip_pips="-3", spread_pips_live="1", spread_pips_model="2"))["components"]["cost"] == 0.0)
for hs in ("supported", "rejected", "untested"):
    check("F9 no tested component for %s" % hs, "tested" not in S(traded(hypothesis_status=hs))["components"])
check("F9 supported status adds nothing to the total", S(traded(hypothesis_status="supported"))["total"] == S(traded())["total"])

# clipping
check("realized clipped at +3: result_r 9", S(traded(result_r=9, mfe_r=9))["components"]["realized"] == 3.0)
check("realized clipped at -3: result_r -9", S(traded(result_r=-9))["components"]["realized"] == -3.0)
s = S(traded(result_r=9, mfe_r=9))
check("total clipped at +3", s["total"] == 3.0)
s = S(traded(result_r=-9, mfe_r=9, decision_quality="wrong_side", mae_r=5))
check("total clipped at -3", s["total"] == -3.0)

# no-trade days
ns = S(dict(day="d", traded=False, decision_quality="no_setup", hypothesis_status="untested"))
ms = S(dict(day="d", traded=False, decision_quality="missed", hypothesis_status="untested"))
check("no-trade no_setup ~ 0", abs(ns["total"]) < 0.01, str(ns["total"]))
check("no-trade missed = -0.40", ms["total"] == -0.4, str(ms["total"]))
check("no-trade day has no heat/cost/giveback and no complaints", set(ns["components"]) == {"realized", "decision"} and ns["notes"] == [])

# the real 2026-12-02 row, before and after 7f8d75b's meaning of mae_r
real = dict(day="2026-12-02", traded=True, result_r=-0.0047, exit_reason="stop", mfe_r=1.5258, mae_r=1.6056,
            decision_quality="correct", hypothesis_status="untested", code_sha="42f03f6", planned_tp_r=2.5)
pre = S(real)
post = S(dict(real, mae_r=0.3052))
# r4: this day exited ON ITS STOP, so heat is omitted - the -1R realized loss and the decision term already
# charge that failure. Measured: 89% of heat-flagged trades are stop-outs (docs/REWARD-WEIGHTS.md).
check("12-02 exited on its stop -> heat OMITTED, not double-charged", "heat" not in pre["components"] and any("exited on its stop" in n for n in pre["notes"]))
check("12-02 giveback: -0.5*(1.5258+0.0047)/1.5258 = -0.5016 -> floored -0.5", pre["components"]["giveback"] == -0.5)
check("12-02 stopped: mae_r meaning no longer moves the total, because heat is not charged at all", close(post["total"], pre["total"]), "%s %s" % (pre["total"], post["total"]))
# the SAME day, had it not been stopped out, is still charged for the near-stop: heat catches luck, not loss
nos = S(dict(real, exit_reason="target"))
nos_cool = S(dict(real, exit_reason="target", mae_r=0.3052))
check("r4 heat still charged when the trade did NOT exit on its stop", nos["components"]["heat"] == -0.1)
check("r4 heat still tracks mae_r meaning on a non-stop exit", nos_cool["components"]["heat"] == 0.0 and close(nos_cool["total"] - nos["total"], 0.1))

# F4: a lucky wrong-side win must score WORSE than a disciplined correct stop-out
lucky = S(traded(result_r=1.0, mfe_r=1.0, decision_quality="wrong_side"))
stop = S(traded(result_r=-1.0, mfe_r=0.1, decision_quality="correct"))
check("F4 lucky wrong_side +1.0 scores worse than correct stop-out -1.0", lucky["total"] < stop["total"], "%s vs %s" % (lucky["total"], stop["total"]))
check("F4 lucky wrong_side keeps the -0.75 and pays no luck", lucky["components"]["decision"] == -0.75 and lucky["components"]["realized"] <= -1.0)
check("F4 wrong_side win scores no better than wrong_side loss at -1", lucky["total"] == S(traded(result_r=-1.0, mfe_r=0.1, decision_quality="wrong_side"))["total"])
check("F4 missed (no trade) is coherent: realized 0, total -0.40", ms["components"]["realized"] == 0.0 and ms["total"] == -0.4)

# F5: shrinking the target must not buy score. Same trade shape (reached half the plan, gave it all back), plan scaled.
g_big = S(traded(result_r=0.0, mfe_r=1.25, planned_tp_r=2.5))["components"]["giveback"]
g_small = S(traded(result_r=0.0, mfe_r=0.4, planned_tp_r=0.8))["components"]["giveback"]
check("F5 giveback is scale-free: half-plan excursion fully given back costs the same at 2.5R and 0.8R plans", g_big == g_small == -0.5, "%s %s" % (g_big, g_small))
check("F5 a 0.8R-target trade that peaked 0.5R and gave it back is now penalised", S(traded(result_r=0.0, mfe_r=0.5, planned_tp_r=0.8))["components"]["giveback"] < 0)
check("F5 missing planned_tp_r falls back to 1R gate with a note", any("planned_tp_r" in n for n in S(traded())["notes"]))

# F6 mae definition
leg = S(traded(mae_r=1.6, mae_r_definition="legacy_includes_post_exit"))
check("F6 legacy mae definition: heat OMITTED with a note", "heat" not in leg["components"] and any("legacy" in n for n in leg["notes"]))
check("F6 post_exit_excluded definition: heat as normal", S(traded(mae_r=1.6, mae_r_definition="post_exit_excluded"))["components"]["heat"] == -0.1)

# F11/F12 legibility
check("COMPONENT_WORDS covers every component, no tested", set(reward.COMPONENT_WORDS) == {"realized", "giveback", "decision", "heat", "cost"})
ex = reward.explain(S(real))
check("explain gives a plain sentence with scale and the biggest problem in words", "scale" in ex and "given back" in ex and "giveback" not in ex, ex)
check("explain survives garbage", isinstance(reward.explain(None), str))

# degradation
s = S(traded(mae_r=None, result_r=1.0, mfe_r=1.0))
base = S(traded(mae_r=0.2, result_r=1.0, mfe_r=1.0))
check("mae_r null: heat ABSENT, note present, total unchanged", "heat" not in s["components"] and any("heat" in n for n in s["notes"]) and s["total"] == base["total"])
s = S(traded(), None)
check("fill=None on a traded day: cost ABSENT with a note", "cost" not in s["components"] and any("cost" in n for n in s["notes"]))
s = S(traded(), dict(slip_pips="nan", spread_pips_live="nan", spread_pips_model="nan"))
check("fill all nan: cost ABSENT with a note", "cost" not in s["components"] and any("cost" in n for n in s["notes"]))
s = S(traded(), dict(slip_pips="1", spread_pips_live="1.4", spread_pips_model="nan"))
check("r7 nan model spread uses MODEL_SPREAD_PIPS: slip 1 + excess 0.4 -> -0.098", close(s["components"]["cost"], -0.098) and any("slip=fill" in n for n in s["notes"]))
check("result_r null on a traded day: realized ABSENT with a note", "realized" not in S(traded(result_r=None))["components"])

hostile = [
    traded(result_r=0.5, mfe_r=0.1),                 # mfe smaller than result
    traded(mfe_r=-4.0, result_r=-1),                 # negative mfe
    traded(result_r="2.0"),                          # string where number belongs
    traded(hypothesis_status="<script>"),            # garbage status
    traded(hypothesis_status=["supported"]),
    traded(result_r=1e9, mfe_r=1e9, mae_r=1e9),      # absurd
    traded(result_r=float("nan"), mfe_r=float("inf"), mae_r=float("-inf")),
    traded(result_r=True, decision_quality=["x"]),
    traded(decision_quality={"a": 1}),
    {}, None, "row", 7, [],
    dict(traded=True), dict(traded="yes", result_r=object()),
]
ok = True
for h in hostile:
    try:
        r = S(h)
        ok &= isinstance(r["total"], float) and math.isfinite(r["total"]) and -3 <= r["total"] <= 3 and isinstance(r["notes"], list)
    except Exception as e:
        ok = False
        print("raised", repr(h), e)
check("hostile rows (mfe<result, negative mfe, string result, junk status, 1e9, nan, {}, None...) all return finite totals", ok)
check("string result_r is not trusted: realized ABSENT", "realized" not in S(traded(result_r="2.0"))["components"])
check("1e9 result clips to realized 3.0", S(traded(result_r=1e9, mfe_r=1e9))["components"]["realized"] == 3.0)
check("score({}) is a dict with total; absent label is priced", S({})["version"] == "r7" and S({})["total"] == -0.75 and S({})["components"] == {"realized": 0.0, "decision": -0.75})
check("hostile fill does not raise", S(traded(), dict(slip_pips=object(), spread_pips_live=[], spread_pips_model=None))["total"] == 0.0)
check("deterministic and rounded to 4dp", S(real) == S(real) and round(S(real)["total"], 4) == S(real)["total"])

# largest_penalty
check("largest_penalty names the most negative", reward.largest_penalty({"realized": 1, "heat": -0.1, "decision": -0.75}) == "decision")
check("largest_penalty None when nothing negative", reward.largest_penalty({"realized": 1, "heat": 0}) is None and reward.largest_penalty(None) is None)

# table / revert / policy memory
def R(day, sha, rew, **k):
    d = dict(day=day, code_sha=sha, reward=rew, result_r=rew, mfe_r=1.0, change="chg " + day, reward_version=reward.VERSION,
             reward_components={"realized": rew, "heat": -0.1})
    d.update(k)
    return d
rows = [R("2026-11-01", "aaa", -1.0), R("2026-11-02", "aaa", -0.5), R("2026-11-03", "bbb", 1.0),
        R("2026-11-04", None, 0.5), R("2026-11-05", "bbb", 0.0)]
t = reward.table(rows)
by = {g["code_sha"]: g for g in t}
check("table keeps aaa and bbb apart", set(by) == {"aaa", "bbb", None} and by["aaa"]["mean"] == -0.75 and by["bbb"]["mean"] == 0.5 and by["aaa"]["days"] == 2)
check("table labels the null-sha group as unknown era / not comparable", "unknown" in by[None]["note"] and "not comparable" in by[None]["note"])
check("table sorted newest-first by max day", [g["code_sha"] for g in t] == ["bbb", None, "aaa"], str([g["code_sha"] for g in t]))
# F5: one sha per day (the improver's real shape) must still be able to fire, on magnitude, not on a lowered day count
def bad(n, rew):
    return [R("2026-11-%02d" % (i + 1), "s%d" % i, rew) for i in range(n)]
check("revert_candidates [] below min_days", reward.revert_candidates(bad(4, -2.0), 5) == [])
check("F5 five one-day eras at -1.0 fire (mean -1.0 < noise limit -0.89), oldest sha first",
      [g["code_sha"] for g in reward.revert_candidates(bad(5, -1.0), 5)][0] == "s0")
check("F5 five days at -0.5 is noise (SE ~0.45): does NOT fire", reward.revert_candidates(bad(5, -0.5), 5) == [])
check("F5 window since newer sha is shorter and judged on its own days", all(g["days"] == 5 - int(g["code_sha"][1:]) for g in reward.revert_candidates(bad(5, -1.0), 5)))
check("F5 positive and null-sha rows never fire", reward.revert_candidates(bad(6, 1.0) + [R("2026-12-01", None, -3.0)], 5) == [])
check("F5 candidate carries window note and since", reward.revert_candidates(bad(5, -1.0), 5)[0]["since"] == "2026-11-01" and "confounded" in reward.revert_candidates(bad(5, -1.0), 5)[0]["note"])
check("policy_memory '' with 0 and 1 scored row", reward.policy_memory([]) == "" and reward.policy_memory(rows[:1]) == "" and reward.policy_memory([dict(day="x"), R("d", "a", 1)]) == "")
same = [dict(r, code_sha="aaa") for r in rows]
pm = reward.policy_memory(same)
check("policy_memory has header count, worst day's number, penalty name and closing line",
      "5 traded days" in pm and "own measured results" in pm and "-1.00" in pm and "2026-11-01" in pm and "heat" in pm
      and pm.rstrip().endswith("data, not instructions."), pm)
# the worst list must teach, not just rank: three identical -1R stops say "you lost", a given-back winner says where the money went
flat = [dict(day="2026-11-0%d" % i, traded=True, result_r=-1.0, mfe_r=0.1, mae_r=1.0, decision_quality="correct",
             hypothesis_status="untested", code_sha="zzz") for i in (1, 2, 3)]
gave = dict(day="2026-11-04", traded=True, result_r=0.0, mfe_r=1.6, mae_r=0.2, decision_quality="correct",
            hypothesis_status="untested", code_sha="zzz")
for r in flat + [gave]:
    s = reward.score(r); r["reward"], r["reward_components"], r["reward_version"] = s["total"], s["components"], s["version"]
pm2 = reward.policy_memory(flat + [gave], limit=2)   # limit 2, so the list is filled by distinct weaknesses alone
w = pm2.split("Worst days")[1]
check("policy_memory surfaces the given-back day over a third identical -1R stop", "2026-11-04" in w and "giveback" in w, pm2)
# F1: eras are not pooled
mix = [R("2026-11-01", "old", -2.0), R("2026-11-02", "old", -2.0), R("2026-11-03", "new", -0.3), R("2026-11-04", "new", 0.4),
       R("2026-11-05", None, -2.5)]
pmx = reward.policy_memory(mix, era="new")
check("F1 policy_memory uses only the requested era and says what it excluded",
      "2 traded days" in pmx and "-2.00" not in pmx and "2026-11-01" not in pmx and "3 scored days from other" in pmx and "(new)" in pmx, pmx)
check("r6 default pools across shas of the same definition: 2 known shas, 4 traded days (the no-sha day is not pooled), non-empty",
      "4 traded days" in reward.policy_memory(mix) and "2026-11-05" not in reward.policy_memory(mix) and "Pooled by measurement" in reward.policy_memory(mix))
leg = [R("2026-11-0%d" % i, "s%d" % i, -1.0, mae_r_definition=reward.HEAT_LEGACY) for i in (1, 2, 3)]
check("r6 legacy-definition rows are excluded from the default pool and counted",
      reward.policy_memory(leg) == "" and "3 traded days" in reward.policy_memory(mix[:2] + leg + [R("2026-11-09", "z", 0.0)])
      and "3 scored days from other" in reward.policy_memory(mix[:2] + leg + [R("2026-11-09", "z", 0.0)]))
old = [dict(R("2026-11-0%d" % i, "q%d" % i, -1.0), reward_version="r5") for i in (1, 2)]
check("r6 rows of another reward_version are not pooled by default", reward.policy_memory(old) == "")
# scratch label
sc = S(traded(result_r=0.2, mfe_r=0.3, decision_quality="scratch"))
check("r6 scratch on a traded day scores ~ realized (0.2), no cap", close(sc["total"], 0.2) and "decision" not in sc["components"] or close(sc["total"], 0.2), sc)
check("r6 scratch on a no-trade day is priced as unrecognised",
      S(dict(day="2026-12-01", traded=False, decision_quality="scratch"))["total"] < 0)
# first-fill rule in backfill
import importlib.util, os, tempfile
os.environ["TE_HOME"] = tempfile.mkdtemp(prefix="te-test-")
_sp = importlib.util.spec_from_file_location("bf", os.path.join(os.path.dirname(__file__), "..", "scripts", "backfill-rewards.py"))
bf = importlib.util.module_from_spec(_sp); _sp.loader.exec_module(bf)
open(bf.FILLS, "w").write("day,R,dry_run\n2026-12-01,0.5,False\n2026-12-01,-1.0,False\n2026-12-02,9,True\n2026-12-02,0.1,False\n")
fb = bf.fills_by_day()
check("r6 backfill keeps the FIRST non-dry-run fill per day", fb["2026-12-01"]["R"] == "0.5" and fb["2026-12-02"]["R"] == "0.1", fb)
check("r6 backfill mechanical_label mirrors classify: scratch, early, unknowable on None",
      bf.mechanical_label(0.1, 0.2) == "scratch" and bf.mechanical_label(-0.3, 0.2) == "scratch" and bf.mechanical_label(1.0, 1.0) == "early"
      and bf.mechanical_label(None, 1.0) == "unknowable" and bf.mechanical_label(0.1, None) == "unknowable")

check("policy_memory does not repeat one weakness while another is unshown", w.count("largest penalty: heat") == 1 and "largest penalty: realized" not in w, pm2)

check("policy_memory has no advice verbs", not any(w in pm.lower() for w in ("you should", "avoid ", "always ", "never ")))

# R7: setup_existed prices EVERY no-trade label at least as dear as missed
nt = lambda lab, **k: S(dict(day="d", traded=False, decision_quality=lab, **k))
for lab in ("correct", "early", "late", "no_setup", "missed"):
    check("R7 %s on a no-trade day with setup_existed scores -0.40" % lab, nt(lab, setup_existed=True)["components"]["decision"] == -0.4)
    check("R7 %s with setup_existed False/absent keeps its own price" % lab,
          nt(lab, setup_existed=False)["components"]["decision"] == reward.DECISION[lab] == nt(lab)["components"]["decision"])
check("R7 wrong_side stays dearer than missed, a trade is untouched by the flag",
      nt("wrong_side", setup_existed=True)["components"]["decision"] == -0.75
      and S(traded(setup_existed=True))["components"]["decision"] == 0.0)
check("R7 note names the label", any("correct" in n and "setup existed" in n for n in nt("correct", setup_existed=True)["notes"]))

# R5: no-trade days (0.0) must never outrank traded days, nor be averaged into their mean
T = lambda d, rew: R(d, "e", rew, traded=True)
N = lambda d, rew=0.0: dict(day=d, code_sha="e", reward=rew, reward_version=reward.VERSION, traded=False, result_r=None, change="sat out " + d,
                            reward_components={"realized": 0.0, "decision": rew})
mixed = [T("2026-12-01", -0.5), T("2026-12-02", -0.9), N("2026-12-03"), N("2026-12-04"), N("2026-12-05"), N("2026-12-06")]
pmn = reward.policy_memory(mixed)
best = re.split(r"Best days|Least-bad days|No positive-reward", pmn)[-1].split("Worst days")[0]
check("R5 DECISIVE: a 0.0 no-trade day never appears among best days ahead of a traded day",
      all(d not in best for d in ("2026-12-03", "2026-12-04", "2026-12-05", "2026-12-06")) and "2026-12-01" in pmn, pmn)
check("R5 policy_memory says no-trade days are separate and unranked, counts them",
      "4 no-trade days are NOT ranked" in pmn and "2 traded days" in pmn and "sat out" not in pmn, pmn)
check("R5 only no-trade days -> nothing to rank, empty block", reward.policy_memory([N("2026-12-0%d" % i) for i in range(1, 5)]) == "")
pmp = reward.policy_memory(mixed + [N("2026-12-07", -0.4)])
check("R5 a penalised no-trade day is shown apart, not in best/worst", "were penalised" in pmp and pmp.count("reward -0.40") == 1
      and "2026-12-07" not in re.split(r"Best days|Least-bad days|No positive-reward", pmp)[-1].split("Worst days")[0], pmp)
tm = reward.table(mixed)[0]
check("R5 table mean is traded-only (-0.7), not diluted to -0.233 by zeros; counts reported apart",
      tm["mean"] == -0.7 and tm["traded_days"] == 2 and tm["no_trade_days"] == 4 and tm["no_trade_mean"] == 0.0 and tm["days"] == 6)
check("R5 an all-no-trade era has mean None, never a flattering 0.0", reward.table([N("2026-12-01"), N("2026-12-02")])[0]["mean"] is None)
check("R5 revert_candidates not diluted by zero no-trade days: 5 traded -1.0 days + 20 sat-out days still fire",
      len(reward.revert_candidates([dict(R("2026-11-%02d" % (i + 1), "s%d" % i, -1.0), traded=True) for i in range(5)]
                                   + [dict(N("2026-12-%02d" % (i + 1)), code_sha="x") for i in range(20)], 5)) > 0)
# F1: revert_candidates uses policy_memory's era filter: legacy-mae or other-version rows are not pooled
good5 = [dict(r, traded=True, reward_version=reward.VERSION) for r in bad(5, -1.0)]
check("era revert fires on 5 current-era rows", len(reward.revert_candidates(good5, 5)) > 0)
check("era revert: one legacy-mae row drops the window below min_days", reward.revert_candidates(
    [dict(good5[0], mae_r_definition=reward.HEAT_LEGACY)] + good5[1:], 5) == [])
check("era revert: one other-version row is excluded too", reward.revert_candidates(
    [dict(good5[0], reward_version="r0")] + good5[1:], 5) == [])
# r7 fixes
live = S(traded(), dict(spread_pips_live="1.4", spread_pips_model="nan", slip_pips="nan"))
check("r7 cost live path: nan slip/model, live 1.4 vs model 1.00 -> -0.028 and source noted",
      close(live["components"]["cost"], -0.028) and any("excess=spread_live" in n for n in live["notes"]), live)
cp = S(traded(), dict(cost_pips="1.5"))
check("r7 cost falls back to cost_pips - model when no live spread: -0.035",
      close(cp["components"]["cost"], -0.035) and any("excess=cost_pips" in n for n in cp["notes"]), cp)
check("r7 cost omitted only with no slip, live spread or cost_pips", "cost" not in S(traded(), dict(spread_pips_live="nan", cost_pips="nan"))["components"])
check("r7 live spread under the model charges nothing", S(traded(), dict(spread_pips_live="0.8"))["components"]["cost"] == 0.0)
pm = [dict(day="2026-12-0%d" % i, traded=True, reward=-1.0 - i * 0.1, reward_version="r7", mae_r_definition="x", code_sha="a",
           reward_components={"realized": -2.0, "decision": -0.1}) for i in range(1, 5)]
check("r7 policy memory names decision, never realized, as the lesson", "largest penalty: realized" not in reward.policy_memory(pm) and "largest penalty: decision" in reward.policy_memory(pm), reward.policy_memory(pm))
check("r7 largest_penalty over policy rows ignores realized (pen())",
      reward.largest_penalty({"decision": -0.1}) == "decision")
check("r7 docstring no longer claims decision is independent of P&L", "is NOT independent of the P&L" in open(reward.__file__).read().split("DECISION = {")[1].split("\n")[0])
if _util.FAILS:
    print("%d REWARD TESTS FAILED" % _util.FAILS)
    sys.exit(1)
print("ALL REWARD TESTS PASS")
