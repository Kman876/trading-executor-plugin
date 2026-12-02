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
ROWMSG="$("$PY" -I - "$IMP/learning-data.jsonl" "$DAY" <<'PYEOF' 2>/dev/null
import json, sys
need = "day traded result_r exit_reason mfe_r mae_r decision_quality hypothesis hypothesis_status sources change code_sha planned_tp_r".split()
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
PYEOF
)"
[ -n "$ROWMSG" ] && res FAIL "$ROWMSG" || res PASS "structured row for $DAY complete in learning-data.jsonl"

# 5 hypothesis ledger (reporting only, nothing is auto-resolved): open = status new/untested/missing. Uses $PY like lib.sh's push, not whatever python3 is on PATH.
HYP="$("$PY" -I - "$IMP/learning-data.jsonl" "$DAY" "${TE_HYP_STALE_DAYS:-10}" <<'PYEOF' 2>/dev/null
import datetime, json, re, sys
rows = []
try:
    for ln in open(sys.argv[1]):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("hypothesis"):
            rows.append(r)
except OSError:
    pass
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
# mode line (informational, never a FAIL). Same count as te-improve.sh's NF= line so the two cannot disagree.
NF=$(tail -n +2 "$FILLS" 2>/dev/null | grep -vic ',True,'); NF="${NF:-0}"; MINF="${TE_MIN_FILLS:-20}"
if [ "$NF" -lt "$MINF" ]; then HYP="$HYP"$'\n'"Mode: RECORD + PROPOSE only - auto-deploy and hypothesis resolution are OFF until fill $MINF (currently $NF)."
else HYP="$HYP"$'\n'"Mode: LIVE - auto-deploy enabled ($NF fills, threshold $MINF)."; fi
[ "$BAD" = 0 ] && VERDICT=PASS || VERDICT=FAIL
SUMMARY="learncheck $DAY $VERDICT ($BAD failing)"
if [ "${TE_DRY:-0}" = 1 ]; then printf '[dry] %s\n%s%s\n' "$SUMMARY" "$OUT" "$HYP"; [ "$BAD" = 0 ]; exit; fi
{ printf '%s\n' "$SUMMARY"; printf '%s' "$OUT"; printf '%s\n' "$HYP"; } | tee "$IMP/learncheck-$DAY.txt" >> "$CRON_DIR/learncheck-$DAY.log"
cat "$IMP/learncheck-$DAY.txt"
[ -r "$TE_HOME/notify" ] || log "learncheck: no $TE_HOME/notify, push skipped" >> "$CRON_DIR/learncheck-$DAY.log"
FAILS3="$(printf '%s' "$OUT" | grep '^FAIL' | cut -c7- | head -3 | tr '\n' ';')"
# every day gets a message: alert (log+ALERTS+push) on FAIL, a plain push on PASS, so silence is never mistaken for success
# TE_PUSH_MAX=999: this is the one message whose absence means failure, so the daily cap (shared by alert and push) must never swallow it
HYP1="$(printf '%s' "$HYP" | tr '\n' ' ')"
if [ "$BAD" != 0 ]; then TE_PUSH_MAX=999 alert "$SUMMARY: $FAILS3 | $HYP1"; else TE_PUSH_MAX=999 push "$SUMMARY | $HYP1"; fi
[ "$BAD" = 0 ]
