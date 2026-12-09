#!/bin/bash
# Independent daily check that the nightly self-improver really produced something usable. Cron 17:30 Mon-Fri. Reads files only; does NOT depend on
# te-improve.sh running (a dead cron, a sleeping laptop or an expired Claude sign-in all look like silence, and silence counts as FAIL).
# Distinguishes "never ran" (no improve/$DAY.log) from "ran but produced nothing usable". Pushes EVERY day, pass or fail, so no message is not success.
# Exit 0 PASS, 1 FAIL. TE_DAY=YYYY-MM-DD checks another day. TE_DRY=1 prints the outcome and sends/writes nothing.
. "$(dirname "$0")/lib.sh"
expired && exit 0
DAY="${TE_DAY:-$TODAY}"; IMP="$TE_HOME/improve"; mkdir -p "$IMP"
V="$IMP/$DAY.verdict"; L="$IMP/$DAY.log"; FILLS="$TE_HOME/fills-opus.csv"
dow="$(date -d "$DAY" +%u)"
# weekend with no session at all: nothing to check, stay quiet
if [ "$dow" -ge 6 ] && [ ! -e "$CRON_DIR/close-$DAY.log" ] && [ ! -e "$L" ]; then log "learncheck $DAY: weekend, no session, nothing to check"; exit 0; fi
exec 9>"$CRON_DIR/learncheck.lock"; flock -n 9 || exit 0

BAD=0; OUT=""
res() { OUT="$OUT$(printf '%s  %s' "$1" "$2")"$'\n'; [ "$1" = PASS ] || BAD=$((BAD+1)); }
field() { sed -n "s/^$1:[[:space:]]*//p" "$V" 2>/dev/null | head -1; }

# 1 did the improver run at all, and did it leave a log
if [ ! -e "$L" ]; then res FAIL "improver NEVER RAN today (no improve/$DAY.log): dead cron, laptop asleep, or Claude sign-in expired"
elif [ ! -s "$L" ]; then res FAIL "improver ran but improve/$DAY.log is empty (0 bytes)"
else res PASS "improver log present"; fi

# 2 verdict
if [ ! -s "$V" ]; then res FAIL "verdict missing: improve/$DAY.verdict"
else
  for k in CHANGE RESULT LESSON; do [ -n "$(field $k)" ] && res PASS "verdict $k present" || res FAIL "verdict $k missing or empty"; done
  R="$(field RESEARCH)"
  urls="$(printf '%s' "$R" | grep -oE 'https?://[^][ )>"'"'"',]+' | grep -viE '^https?://([a-z0-9.-]*\.)?(example\.(com|org|net)|localhost|127\.0\.0\.1)([:/]|$)')"
  if [ -z "$R" ]; then res FAIL "verdict RESEARCH line missing"
  elif printf '%s' "$R" | grep -qiE '^(none|n/?a|nothing)\b'; then res FAIL "verdict RESEARCH is none/n-a, no research done"
  elif [ -z "$urls" ]; then res FAIL "verdict RESEARCH has no real http(s) URL (placeholders rejected)"
  else res PASS "verdict RESEARCH cites a URL"; fi
fi

# 3 learnings entry for the day
grep -q "$DAY" "$IMP/learnings.md" 2>/dev/null && res PASS "learnings.md has an entry for $DAY" || res FAIL "learnings.md has no entry mentioning $DAY"

# 4 RESULT agrees with the fills file (only meaningful when a verdict exists)
if [ -s "$V" ]; then
  fill=0; grep -q "^$DAY," "$FILLS" 2>/dev/null && fill=1
  claims=1; field RESULT | grep -qiE '^(none|no trade|no fill|no position|flat)\b' && claims=0
  if [ "$claims" = "$fill" ]; then res PASS "RESULT agrees with fills-opus.csv (trade=$fill)"
  else res FAIL "RESULT says trade=$claims but fills-opus.csv says trade=$fill"; fi
fi

# 5a the structured row for the day must exist and be complete. Independent of te-improve.sh: a dead cron or aborted run leaves no row.
ROWMSG="$("$PY" -I - "$IMP/learning-data.jsonl" "$DAY" "$PLUG" "$FILLS" <<'PYEOF' 2>/dev/null
import csv, json, sys
need = "day traded result_r exit_reason mfe_r mae_r decision_quality hypothesis hypothesis_status sources change code_sha planned_tp_r reward reward_components reward_version".split()
day = sys.argv[2]; row = None; bad = False
try:
    for ln in open(sys.argv[1]):
        try:
            r = json.loads(ln)
        except ValueError:
            bad = bad or day in ln
            continue
        if isinstance(r, dict) and r.get("day") == day:
            row = r
except OSError:
    pass
if row is None:
    print("row for %s is not valid JSON in learning-data.jsonl" % day if bad else "no structured row for %s in learning-data.jsonl" % day)
elif [k for k in need if k not in row]:
    print("row for %s is missing keys: %s" % (day, ", ".join(k for k in need if k not in row)))
else:
    # recompute like the wrapper does (same fill lookup); -I drops PYTHONPATH so the repo goes on sys.path by hand. No reward.py = cannot judge, not a FAIL.
    sys.path.insert(0, sys.argv[3])
    try:
        from executor import reward
    except Exception:
        reward = None
    if reward:
        fill = None
        try:
            fill = next((f for f in csv.DictReader(open(sys.argv[4])) if f.get("day") == day), None)
        except (OSError, csv.Error):
            pass
        try:
            want = reward.score(row, fill)["total"]
            if not isinstance(row["reward"], (int, float)) or abs(float(row["reward"]) - want) > 0.001:
                print("row for %s states reward %s but recomputation gives %.3f" % (day, row["reward"], want))
        except Exception as e:
            print("reward recomputation for %s crashed: %s" % (day, e))
PYEOF
)"
[ -n "$ROWMSG" ] && res FAIL "$ROWMSG" || res PASS "structured row for $DAY complete in learning-data.jsonl"

# 5 hypothesis ledger (reporting only, nothing is auto-resolved): open = status new/untested/missing. Uses $PY like lib.sh's push, not whatever python3 is on PATH.
HYP="$("$PY" -I - "$IMP/learning-data.jsonl" "$DAY" "${TE_HYP_STALE_DAYS:-10}" <<'PYEOF' 2>/dev/null
import datetime, json, re, sys
byday = {}
try:
    for ln in open(sys.argv[1]):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("day"):
            byday[r["day"]] = r
except OSError:
    pass
rows = [r for r in byday.values() if r.get("hypothesis")]
if not rows:
    sys.exit(0)
st = lambda r: str(r.get("hypothesis_status") or "untested").lower()
opn = sorted((r for r in rows if st(r) in ("new", "untested")), key=lambda r: str(r.get("day")))
sup = sum(st(r) == "supported" for r in rows); rej = sum(st(r) == "rejected" for r in rows)
print("Hypotheses: %d open/untested, %d supported, %d rejected so far." % (len(opn), sup, rej))
if opn:
    h = str(opn[0]["hypothesis"]); m = re.search(r"\b(over|within)\b(.*)$", h)
    print("Oldest open: %s, horizon: %s" % (opn[0].get("day", "?"), m.group(2).strip() if m else "none stated"))
    try:
        a = datetime.date.fromisoformat(str(opn[0].get("day"))); b = datetime.date.fromisoformat(sys.argv[2]); lim = int(sys.argv[3])
        age = sum((a + datetime.timedelta(i)).weekday() < 5 for i in range(1, (b - a).days + 1))  # Mon-Fri only, holidays ignored
        if age > lim:
            print("STALE:open hypothesis from %s is %d trading days old (limit %d), stated horizon: %s" % (a, age, lim, m.group(2).strip() if m else "none stated"))
    except ValueError:
        pass
PYEOF
)"
STALE="$(printf '%s\n' "$HYP" | sed -n 's/^STALE://p')"; HYP="$(printf '%s\n' "$HYP" | grep -v '^STALE:')"
[ -z "$STALE" ] || res FAIL "$STALE"
[ -n "$HYP" ] || HYP="Hypotheses: none recorded (no learning-data.jsonl rows)."
# reward report (informational, never a FAIL; revert candidates are reported, never acted on). SCORED:n feeds the Mode line, VERDICT: is the plain-English first line.
# Days are deduped (last row for a day wins) and eras (code_sha) are never pooled: the headline mean covers today's era only, the table gives every era.
# Vs-baseline comes from `te.py advantage` itself (reason and cache date included), so it reports a number the day the price cache is refreshed. Failure to answer is stated, never silent.
ADV="$(timeout 90 "$PY" "$TE_PY" advantage --day "$DAY" --json 2>/dev/null | tail -1)"
# The Dukascopy cache lands a day late (the feed 404s the current day), so `advantage --day $DAY` is uncomputable
# BY CONSTRUCTION on the day it is asked. Asking only for today printed "NOT computable" on every single report
# while 9 already-answered days sat in the cache. The table gives the latest computable day and the running mean,
# which is the anchor that actually tells the reader whether the trader beats the mechanical rule. cron/te-bars.sh
# keeps the cache fed; without it the table is stale too, and the line below says so rather than going silent.
ADVT="$(timeout "${TE_ADVT_SECS:-600}" "$PY" "$TE_PY" advantage-table --json 2>/dev/null | tail -1)"
RAN=0; [ -s "$L" ] && RAN=1
RWD="$("$PY" -I - "$IMP/learning-data.jsonl" "$DAY" "$PLUG" "$ADV" "$FILLS" "$RAN" "$([ "$DAY" = "$TODAY" ] && echo today || echo "that day")" "$ADVT" <<'PYEOF' 2>/dev/null
import json, sys
byday = {}
try:
    for ln in open(sys.argv[1]):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("day"):
            byday[r["day"]] = r
except OSError:
    pass
istr = lambda r: r.get("traded") is True  # same notion as reward._traded for the day counts shown here
ok = lambda r: isinstance(r.get("reward"), (int, float)) and not isinstance(r.get("reward"), bool)
rows = sorted((r for r in byday.values() if ok(r)), key=lambda r: str(r.get("day")))
print("SCORED:%d" % len(rows))
sys.path.insert(0, sys.argv[3])
try:
    from executor import reward
except Exception:
    print("Reward: executor/reward.py unavailable, no reward report.")
    sys.exit(0)
FALLBACK = dict(realized="the trade lost money", giveback="profit given back after reaching 1R in profit", decision="the call itself was poor", heat="price went almost to the stop", cost="slippage and spread cost")
words = dict(FALLBACK, **(getattr(reward, "COMPONENT_WORDS", None) or {}))
SCALE = getattr(reward, "SCALE_WORDS", "on a scale where 0 is a flat, disciplined day, +1 is a good day and -1 is a bad one (units: R, one stop-out)")  # reward.py owns the wording; the literal is only a fallback for an older copy
SHORT = {"scratch": "a small trade that neither worked nor failed", "no_setup": "nothing to trade, standing aside was right", "missed": "a valid setup was there and the day did not trade it"}
JUDGED = "(That call label is the trader's own opinion, not a measurement.)"  # decision_quality is self-reported, the reader must know
def tag(dq, res):  # one plain sentence: a disciplined loss and a bad call must never read alike
    if dq == "correct":
        return "Disciplined loss: the call was judged right, the market went against it." if res < -0.005 else "The call was judged right."
    if dq == "wrong_side":
        return "Bad call: judged to have traded against the move%s." % (" (and got lucky, the money hides it)" if res > 0.005 else "")
    if dq in ("early", "late"):
        return "Right idea, poor timing: judged to have entered too %s." % dq
    return "The call itself was not judged (no usable label)."
def base_line(raw, tbl=""):  # R1: always say whether the comparison exists, and why not
    """Anchor THIS day if the cache reaches it; otherwise anchor on the latest day it does reach plus the running mean.

    The old version reported only `advantage --day $DAY`. Dukascopy publishes a day late, so that call can never
    succeed on the day the report runs, and every report said "NOT computable" while the same comparison had
    already been computed for every earlier day. Saying "unanchored" when an anchor exists is not caution, it is
    a wrong answer: it tells the reader a single bad day cannot be judged when in fact it can.
    """
    out = []
    try:
        a = json.loads(raw)
    except Exception:
        a = {}
    today_adv = a.get("advantage")
    if today_adv is not None:
        out.append("Vs mechanical baseline (same session, same scorer): %+.2f. Positive means the trader beat the simple rule, negative means the rule beat it." % today_adv)
    try:
        t = json.loads(tbl)
    except Exception:
        t = None
    if not isinstance(t, dict) or not t.get("n"):
        if today_adv is None:
            why = str(a.get("reason") or "no reason given").replace("baseline uncomputable: ", "")
            out.append("Vs mechanical baseline: NOT computable for this day (%s) and no earlier day could be compared either, so the score is unanchored. Check cron/te-bars.sh ran: the price cache feeds this comparison." % why)
        return " ".join(out)
    if today_adv is None:
        why = str(a.get("reason") or "no reason given").replace("baseline uncomputable: ", "")
        lat = t.get("latest") or {}
        out.append("Vs mechanical baseline: this day is not comparable yet (%s) - the price feed publishes a day late, so today's comparison lands tomorrow, this is expected and NOT a failure." % why)
        if lat.get("day"):
            out.append("Most recent day that IS comparable, %s: %+.2f (trader %+.2f vs rule %+.2f)." % (lat["day"], lat["advantage"], lat["opus"], lat["baseline"]))
    n, mean, se = t["n"], t.get("mean"), t.get("se")
    # A mean without its noise band invites reading -0.12 as "losing". State both, and say which it is.
    if se:
        verdict = ("the trader is BEHIND the simple rule" if mean < -2 * se else
                   "the trader is AHEAD of the simple rule" if mean > 2 * se else
                   "too close to call: the gap is smaller than the noise, so neither is shown to be better")
        out.append("Running mean advantage over %d comparable day(s): %+.2f (noise band +/-%.2f) - %s." % (n, mean, 2 * se, verdict))
    else:
        out.append("Running mean advantage over %d comparable day(s): %+.2f (only one day, so this is a single draw, not a measurement)." % (n, mean))
    if t.get("uncomputable"):
        out.append("%d day(s) could not be compared at all." % t["uncomputable"])
    return " ".join(out)
def money_line(fills, dayk):  # R3: demo money, never realised profit
    import csv
    try:
        fl = [f for f in csv.DictReader(open(fills)) if str(f.get("dry_run")).strip() != "True"]
    except (OSError, csv.Error):
        return "Money view: unavailable (no fills-opus.csv)."
    def usd(f):
        try:
            v = float(f["R"]) * float(f["risk_usd"])
            return v if v == v else None
        except (KeyError, TypeError, ValueError):
            return None
    vals = [(f.get("day"), usd(f)) for f in fl]; vals = [(d, v) for d, v in vals if v is not None]
    if not vals:
        return "Money view: no live fills with a usable R and risk_usd yet."
    tot = sum(v for _, v in vals); td = [v for d, v in vals if d == dayk]
    today = "this day: %s" % ("no trade, $0.00" if not td else "%s$%.2f" % ("+" if sum(td) >= 0 else "-", abs(sum(td))))
    return ("Money view (DEMO account, not real money): %s; all %d live fills so far: %s$%.2f. That is what these same decisions would have made or lost at the demo's risk per trade, not realised profit." % (today, len(vals), "+" if tot >= 0 else "-", abs(tot)))
print("BASE:" + base_line(sys.argv[4], sys.argv[8] if len(sys.argv) > 8 else ""))
print("MONEY:" + money_line(sys.argv[5], sys.argv[2]))
try:
    day = sys.argv[2]
    t = byday.get(day)
    if not t or not ok(t):
        if sys.argv[6] == "1":
            print("VERDICT: No score for %s: the improver ran but produced nothing scorable (its row is missing or has no valid reward), so the day cannot be judged." % day)
        else:
            print("VERDICT: No score for %s: the improver has not run yet %s (no log), so there is nothing to score. This is not a broken scorer; if it is past 09:30 the improver itself did not run." % (day, sys.argv[7]))
    else:
        num = lambda v: v if isinstance(v, (int, float)) and not isinstance(v, bool) else None
        res, mfe = num(t.get("result_r")), num(t.get("mfe_r"))
        dq = t.get("decision_quality"); traded = t.get("traded") is True and res is not None
        if traded:
            how = "closed flat (0.00R)" if abs(res) < 0.005 else ("closed at %+.2fR" % res)
            peak = " after peaking at %.2fR" % mfe if mfe is not None and mfe > res + 0.005 else ""
            first = "Traded, %s%s. %s %s" % (how, peak, tag(dq, res), JUDGED)
        else:
            d = SHORT.get(dq)
            first = "No trade today%s.%s" % (" (%s)" % d if d else "", " " + JUDGED if d else "")
        c = t.get("reward_components") or {}
        p = reward.largest_penalty(c) if isinstance(c, dict) else None
        sha = t.get("code_sha") or None
        era = [r for r in rows if (r.get("code_sha") or None) == sha and str(r.get("day")) <= day][-7:]
        etr = [r for r in era if istr(r)]; nt = len(era) - len(etr)  # no-trade days score 0.0 by construction: never averaged in with traded days
        if len(era) == 1:
            avg = "First scored day on this code version, no average yet."
        elif len(etr) < 2:
            avg = "Only %d traded day%s on this code version so far (plus %d no-trade day%s), so no average yet." % (len(etr), "" if len(etr) == 1 else "s", nt, "" if nt == 1 else "s")
        else:
            n = len(etr)
            avg = "Last %d traded days on this code version averaged %+.2f (%d no-trade day%s not averaged in)." % (n, sum(r["reward"] for r in etr) / n, nt, "" if nt == 1 else "s")
            if n < 20:  # one day of +-1 moves a mean of n days by 1/n: say that, not a standard error
                avg += " Only %d traded days: one day moves this by about %.2f, so a rough hint, not a trend." % (n, 1.0 / n)
        if p == "realized" and dq == "correct":
            prob = "none with the call, the market went against a sound trade"
        elif dq == "wrong_side" and traded:  # the stop-out is the symptom, the side was the error
            prob = words["decision"] + ", it traded against the move"
        else:
            prob = words.get(p, p) if p else "none, no penalty"
        print("VERDICT: %s Score %+.2f %s. %s Main problem: %s." % (first, t["reward"], SCALE, avg, prob))
    tb = reward.table(rows)
    if tb:
        def cell(x):
            name = x["code_sha"] or "no version recorded (those days ran before the code recorded which version produced them, so they cannot be compared with the current one)"
            tr, nt = x.get("traded_days", 0), x.get("no_trade_days", 0)
            ntx = "%d no-trade day%s%s" % (nt, "" if nt == 1 else "s", ", mean %+.2f (not averaged in)" % x["no_trade_mean"] if nt and x.get("no_trade_mean") is not None else "")
            if x["mean"] is None:
                return "%s no traded day yet; %s" % (name, ntx)
            return "%s mean %+.2f over %d traded day%s; %s%s" % (name, x["mean"], tr, "" if tr == 1 else "s", ntx, " (only %d traded day%s: not a measurement)" % (tr, "" if tr == 1 else "s") if tr < 20 else "")
        print("Average score per code version (different versions are never mixed; 0 = clean day; an average over fewer than 20 traded days is a rough hint, not a measurement): " + "; ".join(cell(x) for x in tb))
    for x in reward.revert_candidates(rows):
        print("REVERT CANDIDATE: %s mean %+.2f over %d traded days since it first appeared (later changes are included, so this is a hint, not proof) - git revert %s" % (x["code_sha"], x["mean"], x["days"], x["code_sha"]))
    import inspect
    try:
        need = inspect.signature(reward.revert_candidates).parameters["min_days"].default
    except Exception:
        need = 5
    first = next((i for i, r in enumerate(rows) if r.get("code_sha")), None)
    best = 0 if first is None else sum(istr(r) for r in rows[first:])  # traded days only, like revert_candidates  # revert_candidates judges the window since a change first appeared
    if best < need:  # silence would read as "all clear": say the check cannot fire yet
        print("Revert safety net: NOT operating yet. A bad code change is only flagged once a change has %d traded days since it appeared (the longest has %d), so no warning today does not mean all clear." % (need, best))
except Exception as e:
    print("Reward report failed: %s" % e)
PYEOF
)"
SCORED="$(printf '%s\n' "$RWD" | sed -n 's/^SCORED://p')"; VLINE="$(printf '%s\n' "$RWD" | sed -n 's/^VERDICT: //p')"
BASEL="$(printf '%s\n' "$RWD" | sed -n 's/^BASE://p')"; MONEYL="$(printf '%s\n' "$RWD" | sed -n 's/^MONEY://p')"
RWD="$(printf '%s\n' "$RWD" | grep -v '^SCORED:\|^VERDICT: \|^BASE:\|^MONEY:')"
[ -z "$BASEL" ] || RWD="$BASEL"$'\n'"$RWD"; [ -z "$MONEYL" ] || RWD="$MONEYL"$'\n'"$RWD"
[ -z "$RWD" ] || HYP="$HYP"$'\n'"$RWD"
# mode line (informational, never a FAIL). Same count as te-improve.sh's NF= line so the two cannot disagree.
NF=$(tail -n +2 "$FILLS" 2>/dev/null | grep -vic ',True,'); NF="${NF:-0}"; MINF="${TE_MIN_FILLS:-1}"
if [ "$NF" -lt "$MINF" ]; then HYP="$HYP"$'\n'"Mode: RECORD + PROPOSE only - auto-deploy and hypothesis resolution are OFF until fill $MINF (currently $NF; ${SCORED:-0} scored days). It records and suggests only; nothing changes by itself."
else HYP="$HYP"$'\n'"Mode: LIVE - auto-deploy enabled ($NF fills, threshold $MINF; ${SCORED:-0} scored days). It may apply its own fixes."; fi
# policy memory state: the trader (opus_trader.py) reads improve/policy-memory.txt and ignores it when missing, empty or older than TE_POLICY_MAX_AGE_H (72): report that same test
PM="$IMP/policy-memory.txt"; PMAGE="${TE_POLICY_MAX_AGE_H:-72}"
if [ -s "$PM" ] && [ -z "$(find "$PM" -mmin +$((PMAGE*60)) 2>/dev/null)" ]; then HYP="$HYP"$'\n'"Policy memory: ON - tonight's 02:00 trader IS being shown its past scored days."
else HYP="$HYP"$'\n'"Policy memory: OFF - the trader is NOT being shown past scored days (file missing, empty or older than ${PMAGE}h)."; fi
# te-improve.sh's own statement of intent (ACTIVE/WITHHELD). It never deletes an old .txt, so a WITHHELD state with a still-fresh file means the trader IS fed a prior the wrapper meant to withhold: say so
PMS="$(head -1 "$IMP/policy-memory.state" 2>/dev/null)"
if [ -n "$PMS" ]; then HYP="$HYP"$'\n'"Policy memory improver state: $PMS"
  case "$PMS" in WITHHELD*) printf '%s\n' "$HYP" | grep -q '^Policy memory: ON' && HYP="$HYP"$'\n'"Policy memory: ON - WARNING: improver says WITHHELD but a leftover policy-memory.txt is still fresh, so the trader IS seeing a prior it should not.";; esac; fi
# R14: say plainly whether the reward reaches the trader or the code (policy memory below MINF fills is withheld, code deploy gated at MINF)
PMON=0; printf '%s\n' "$HYP" | grep -q '^Policy memory: ON' && PMON=1
if [ "$NF" -lt "$MINF" ] && [ "$PMON" = 0 ]; then LOOP="Feedback loop: NOT closed yet. At $NF of $MINF live fills the score is only recorded: the trader is not shown it and no code change deploys by itself, so nothing the score says reaches the trader or the code today."
elif [ "$NF" -lt "$MINF" ]; then LOOP="Feedback loop: only half closed. The trader is shown its past scores, but code changes do not deploy by themselves until fill $MINF (now $NF)."
elif [ "$PMON" = 1 ]; then LOOP="Feedback loop: closed. The trader is shown its past scores and the improver may deploy its own fixes ($NF live fills)."
else LOOP="Feedback loop: half closed. The improver may deploy fixes ($NF live fills) but the trader is NOT shown past scores (policy memory OFF)."; fi
HYP="$HYP"$'\n'"$LOOP"
[ "$BAD" = 0 ] && VERDICT=PASS || VERDICT=FAIL
SUMMARY="learncheck $DAY $VERDICT ($BAD failing)"
if [ "${TE_DRY:-0}" = 1 ]; then printf '[dry] %s\n' "${VLINE:-$SUMMARY}"; [ -z "$VLINE" ] || printf '%s\n' "$SUMMARY"; printf '%s%s\n' "$OUT" "$HYP"; [ "$BAD" = 0 ]; exit; fi
{ [ -z "$VLINE" ] || printf '%s\n' "$VLINE"; printf '%s\n' "$SUMMARY"; printf '%s' "$OUT"; printf '%s\n' "$HYP"; } | tee "$IMP/learncheck-$DAY.txt" >> "$CRON_DIR/learncheck-$DAY.log"
cat "$IMP/learncheck-$DAY.txt"
[ -r "$TE_HOME/notify" ] || log "learncheck: no $TE_HOME/notify, push skipped" >> "$CRON_DIR/learncheck-$DAY.log"
FAILS3="$(printf '%s' "$OUT" | grep '^FAIL' | cut -c7- | head -3 | tr '\n' ';')"
# every day gets a message: alert (log+ALERTS+push) on FAIL, a plain push on PASS, so silence is never mistaken for success
# TE_PUSH_MAX=999: this is the one message whose absence means failure, so the daily cap (shared by alert and push) must never swallow it
FLAGS=""; printf '%s' "$HYP" | grep -q '^Revert safety net: NOT operating' && FLAGS="Revert safety net OFF (too few days). "
FLAGS="${FLAGS}$(printf '%s\n' "$HYP" | sed -n 's/^\(Policy memory: O[NF]*\).*/\1./p' | head -1)"
HYP1="$(printf '%s\n' "$HYP" | grep -v '^Revert safety net\|^Policy memory\|^Vs mechanical\|^Feedback loop\|^Money view' | tr '\n' ' ')"
# order: verdict, baseline status, pass/fail + failures, safety flags, loop status, money, the rest (push() cuts at TE_PUSH_CHARS and marks the cut)
BL="${BASEL:+$BASEL | }"; TAIL="$LOOP | ${MONEYL:+$MONEYL | }$HYP1"
if [ "$BAD" != 0 ]; then TE_PUSH_MAX=999 alert "${VLINE:+$VLINE | }$BL$SUMMARY: $FAILS3 | $FLAGS | $TAIL"; else TE_PUSH_MAX=999 push "${VLINE:+$VLINE | }$BL$SUMMARY | $FLAGS | $TAIL"; fi
[ "$BAD" = 0 ]
