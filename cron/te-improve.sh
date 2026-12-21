#!/bin/bash
# 08:40 EST Mon-Fri, after te-close/te-shadow: headless Claude analyzes the day's blackbox, researches, makes <=1 change on auto/<day>.
# This wrapper merges + pushes it only if gate-check passes, the replay verdict is not "worse" and no protected file changed.
# The runner runs from this repo, so merging to main IS the deploy for the next 02:00 session. Friday (or TE_DEPLOY=0) = analyze only.
# TE_DRY=1: run Claude but never merge/push. TE_DAY=YYYY-MM-DD analyzes another day.
. "$(dirname "$0")/lib.sh"
exec 9>"$CRON_DIR/improve.lock"; flock -n 9 || exit 0
IMP="$TE_HOME/improve"; mkdir -p "$IMP"; DAY="${TE_DAY:-$TODAY}"
exec >>"$IMP/$DAY.log" 2>&1
expired && { log "expired"; exit 0; }
# A closed trade is the real start signal: executor/engine.py record_exit writes this file the moment the fill row lands,
# win or lose, and spawns this script. Reinforcement must follow the trade it is about, so a trigger newer than the day's
# .done re-opens the day: a trade that closes AFTER an earlier analysis (hold-to-exit, or a second entry) gets its own run
# instead of being folded into tomorrow. Without a trigger nothing changes - the hourly slots behave exactly as before.
TRIG="$CRON_DIR/exit-$DAY.trigger"
if [ -f "$TRIG" ] && [ "$TRIG" -nt "$IMP/$DAY.done" ]; then
  rm -f "$IMP/$DAY.done" "$IMP/$DAY.attempts" "$IMP/$DAY.lastfail"
  log "exit trigger for $DAY: $(tr -d '\n' < "$TRIG" | cut -c1-200)"
fi
[ -f "$IMP/$DAY.done" ] && exit 0                       # hourly 08:40-16:40: first run after te-close does the work
# hold-to-exit leaves the runner alive all day, so a live runner no longer means the day is unfinished: wait for te-close until 16:00, then analyse anyway.
# An exit trigger overrides that wait entirely - the trade is finished, which is the only thing the wait was ever proxying for.
NOCLOSE=0
if [ ! -f "$CRON_DIR/close-$DAY.log" ] && [ ! -f "$TRIG" ]; then [ "$(date +%H)" -ge 16 ] || exit 0; NOCLOSE=1; fi
# Friday used to be analyze-only, which parked Friday's lesson until Monday - a weekly batch by another name. Every day
# deploys now; the per-day baseline comparison and the revert net are what catch a bad change, not the day of the week.
DEPLOY="${TE_DEPLOY:-1}"
cd "$PLUG" || exit 1
inc() { echo "$DAY improver: $*" >> "$IMP/incidents.md"; log "$*"; }
# the 17:30 te-learncheck only ran once: after a successful (possibly retried) night, re-render its report quietly (TE_DRY=1: no push, no write) over the stored file. Never fails the night.
relc() { local t; t="$(mktemp "$IMP/.lc.XXXXXX")" && TE_DAY="$DAY" TE_DRY=1 bash "$(dirname "$0")/te-learncheck.sh" 2>/dev/null | sed 's/^\[dry\] //' > "$t"; if [ -s "$t" ]; then mv -f "$t" "$IMP/learncheck-$DAY.txt"; else rm -f "$t"; inc "learncheck refresh failed"; fi; true; }
# .done is written only once the agent is about to run: a skip that did no work (dirty tree, failed checkout) must leave the day retryable at the next hourly slot.
# Duplicate work is still impossible: flock above stops overlap, and .done exists from here on for every path that ran the agent.
_TE_STASHED=""
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  git stash push -q -m "te-improve auto-stash $DAY" || { inc "dirty worktree and stash failed, skipped (retrying at the next hourly slot)"; exit 0; }
  _TE_STASHED=1; inc "dirty worktree stashed ($(git stash list | head -1 | cut -d: -f1))"
fi
_unstash() { [ -z "$_TE_STASHED" ] && return 0; git checkout -q main 2>/dev/null; git stash pop -q 2>/dev/null && _TE_STASHED="" || log "stash pop failed; run 'git stash pop' by hand"; }
# _unstash is folded into the later trap statements
git checkout -q main || { inc "checkout main failed (retrying at the next hourly slot)"; exit 0; }
touch "$IMP/$DAY.done"
# R7 needs the day's USDJPY minute bars in the researcher cache, or the missed-setup control is INERT; fetch them (cached files are skipped, a failure only leaves the control inert)
timeout 300 "$PY" -c 'import sys; sys.path.insert(0, sys.argv[1]); import datetime, dukas; d = datetime.date.fromisoformat(sys.argv[2]); dukas.download([("USDJPY", d, "BID"), ("USDJPY", d - datetime.timedelta(days=1), "BID")])' "${TE_RESEARCHER:-$HOME/trading-researcher}" "$DAY" >/dev/null 2>&1 || inc "price cache fetch for $DAY failed: setup_existed control will be INERT"
[ "$NOCLOSE" = 1 ] && inc "te-close never ran by 16:00; $DAY analysed without it"
BASE="$(git rev-parse HEAD)"; BR="auto/$DAY"
git checkout -q -B "$BR" || { inc "checkout -B $BR failed (retrying at the next hourly slot)"; rm -f "$IMP/$DAY.done"; git checkout -q -f main 2>/dev/null; exit 0; }
P="$(sed -e "s|{{DAY}}|$DAY|g" -e "s|{{DEPLOY}}|$DEPLOY|g" -e "s|{{IMP}}|$IMP|g" -e "s|{{BRANCH}}|$BR|g" cron/improve-prompt.md)"
# a retry must see why the last try was rejected, or all three repeat the same mistake. Empty on the first attempt. Bash substitution, not sed: the reason is free text.
LF=""; [ -s "$IMP/$DAY.lastfail" ] && LF="The previous attempt tonight was rejected for this reason, fix exactly that: $(cat "$IMP/$DAY.lastfail")"
shopt -u patsub_replacement 2>/dev/null; P="${P//\{\{LASTFAIL\}\}/$LF}"
log "== improver $DAY deploy=$DEPLOY base=${BASE:0:12}"
# Remove a backfilled auto-row (from ensure-row.py) so the agent writes its own richer one.
# The snapshot taken below won't contain it, so the tamper check won't see a "lost row".
"$PY" -I -c '
import json, sys
f, d = sys.argv[1:]
try: lines = open(f).read().splitlines()
except OSError: sys.exit()
kept = [l for l in lines if not (l.strip() and (lambda r: isinstance(r, dict) and r.get("day") == d and r.get("backfilled"))(json.loads(l)))]
if len(kept) < len(lines):
    open(f, "w").write("\n".join(kept) + ("\n" if kept else ""))
    print("removed backfilled row for %s" % d)
' "$IMP/learning-data.jsonl" "$DAY" 2>/dev/null || true
# Black box learning input: labelled rows (skipped / trade / incomplete) for DAY and the 6 days before it -> $IMP/blackbox-learning.jsonl (rewritten each run, read-only for the grader).
# CAVEAT: exits are paired to entries BY COUNT (first N entries get the N exits), not by order id; if an exit is lost mid-day the wrong entry is called incomplete. Incomplete rows are never outcomes.
# A loader failure must never break the improver run: it is logged and the step is skipped.
BBL="$("$PY" -I - "$(dirname "$(readlink -f "$0")")/../scripts" "$DAY" "$IMP/blackbox-learning.jsonl" 2>&1 <<'PYBB'
import sys, json, datetime, collections, os
sys.path.insert(0, sys.argv[1]); import blackbox_learn as b
d = datetime.date.fromisoformat(sys.argv[2])
rows, cnt = b.load_all([(d - datetime.timedelta(days=i)).isoformat() for i in range(6, -1, -1)])
tmp = sys.argv[3] + ".tmp"
with open(tmp, "w") as f: f.write("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
os.replace(tmp, sys.argv[3])
c = collections.Counter(r["label"] for r in rows)
print("blackbox rows loaded=%d skipped=%d trade=%d incomplete=%d dropped=%s (exits paired to entries by count, not id)" % (len(rows), c["skipped"], c["trade"], c["incomplete"], dict(cnt)))
PYBB
)" && log "$BBL" || { inc "blackbox loader failed (improver continues without it): $(printf '%s' "$BBL" | tail -1 | cut -c1-200)"; }
LB=$(stat -c %s "$IMP/learnings.md" 2>/dev/null || echo 0)   # learnings.md survives the branch discard: only text appended after this point counts
# R10: the agent has Bash+Write and owns the same uid as fills-opus.csv, so the file the grader checks claims against is writable by the graded agent.
# Everything graded is therefore SNAPSHOTTED here, before the agent exists, into a 0700 dir the prompt never names, and graded from the snapshot only. At the end the live file is
# compared with the snapshot (and the snapshot's hash with a copy held in this shell's memory): any divergence is an incident, not a score.
# Limit: same uid, so an attacker-grade agent could still find the dir, or ptrace this shell; the goal is "not possible without leaving evidence", not "impossible".
# A missing fills file is a snapshot of "no fills": a no-trade day can still be graded, but a row claiming a trade then disagrees with the (empty) snapshot and is rejected = fail closed for any traded claim.
# If the agent creates the file while it runs, the end-of-run comparison below calls it tampering.
SNAP="$(mktemp -d "${TMPDIR:-/tmp}/.cache-XXXXXXXX")"; chmod 700 "$SNAP"
if [ -e "$TE_HOME/fills-opus.csv" ]; then cp "$TE_HOME/fills-opus.csv" "$SNAP/f" || { alert "improver $DAY: fills-opus.csv unreadable, agent NOT run (fail closed)"; inc "fills-opus.csv unreadable: agent not run"; rm -f "$IMP/$DAY.done"; git checkout -q -f main; exit 0; }; else : > "$SNAP/f"; NOFILLS=1; fi; { cat "$IMP/learning-data.jsonl" 2>/dev/null || true; } > "$SNAP/l"; chmod 400 "$SNAP/f" "$SNAP/l"
SNAPH="$(sha256sum "$SNAP/f" "$SNAP/l" | cut -d' ' -f1 | tr -d '\n')"; chmod 500 "$SNAP"
CTRL="$SNAP.controls"                                   # outside the dir only so python can write it after the dir is read-only
OUT="$(mktemp)"; trap 'chmod -R u+w "$SNAP" 2>/dev/null; rm -rf "$SNAP" "$CTRL" "$OUT"; _unstash' EXIT
timeout 5400 "$CLAUDE_BIN" -p "$P" --model "${TE_IMPROVE_MODEL:-claude-opus-5-5}" --permission-mode acceptEdits \
  --allowedTools "Bash Read Edit Write Glob Grep WebSearch WebFetch Skill mcp__plugin_surf_surf__*" < /dev/null 2>&1 | tee "$OUT"; RC=${PIPESTATUS[0]}; log "claude rc=$RC"
back() { git checkout -q -f main; inc "$1"; exit 0; }
retry() {                                               # a lost or lazy agent must not burn the day: retry at the next hourly slot, 3 tries max
  git checkout -q -f main 2>/dev/null
  printf '%s\n' "$1" > "$IMP/$DAY.lastfail"
  # a rejected row must not survive into the next attempt: the agent appends a fresh one, and two rows for a day inflate reward.table()'s day count
  python3 -I -c 'import json,sys
f,d=sys.argv[1:]
try: L=open(f).read().splitlines()
except OSError: sys.exit()
def keep(l):
    try: return json.loads(l).get("day")!=d
    except Exception: return True
open(f,"w").write("".join(l+"\n" for l in L if keep(l)))' "$IMP/learning-data.jsonl" "$DAY"
  A="$IMP/$DAY.attempts"; N=$(cat "$A" 2>/dev/null || echo 1)
  if [ "$N" -lt "${TE_IMPROVE_TRIES:-3}" ]; then echo $((N+1)) > "$A"; rm -f "$IMP/$DAY.done"; inc "$1 (attempt $N), retrying at the next hourly slot"
  else inc "$1 (attempt $N), giving up today"; fi
  exit 0
}
infra() {                                               # sign-in/quota/network: no retry can fix it now, so it must not burn the 3 tries; capped separately
  git checkout -q -f main 2>/dev/null
  I="$IMP/$DAY.infra"; N=$(cat "$I" 2>/dev/null || echo 0)
  if [ "$N" -lt "${TE_IMPROVE_INFRA_TRIES:-6}" ]; then echo $((N+1)) > "$I"; rm -f "$IMP/$DAY.done"; alert "improver $DAY: claude infra failure rc=$RC (auth/quota/network), will retry at a later slot (infra attempt $((N+1)))"
  else inc "claude infra failure rc=$RC, $N infra attempts used, giving up today"; fi
  exit 0
}
tamper() { git checkout -q -f main 2>/dev/null; alert "improver $DAY: GROUND TRUTH TAMPERED, night rejected, not retried, needs a human: $1"; inc "ground truth tampered: $1"; exit 0; }
[ "$(git rev-parse main)" = "$BASE" ] || tamper "main moved from ${BASE:0:12} to $(git rev-parse --short main) during the agent run (the grader and gates are read from main)"
[ "$(sha256sum "$SNAP/f" "$SNAP/l" 2>/dev/null | cut -d' ' -f1 | tr -d '\n')" = "$SNAPH" ] || tamper "the pre-run snapshot itself was altered or removed"
if [ "${NOFILLS:-0}" = 1 ]; then [ ! -e "$TE_HOME/fills-opus.csv" ] || tamper "fills-opus.csv did not exist before the agent ran and does now"
else cmp -s "$SNAP/f" "$TE_HOME/fills-opus.csv"; fi || { diff "$SNAP/f" "$TE_HOME/fills-opus.csv" > "$IMP/$DAY.fills.diff" 2>&1; tamper "fills-opus.csv changed while the agent ran ($(grep -c '^[<>]' "$IMP/$DAY.fills.diff") rows differ, see $IMP/$DAY.fills.diff; first: $(grep -m1 '^[<>]' "$IMP/$DAY.fills.diff" | cut -c1-120))"; }
[ -z "$(grep -vxFf <(cat "$IMP/learning-data.jsonl" 2>/dev/null) "$SNAP/l" | head -1)" ] || tamper "learning-data.jsonl lost or rewrote rows that existed before the agent ran (it may only append the day's row)"
if [ "$RC" != 0 ]; then tail -n 40 "$OUT" | grep -qiE 'login|log in|sign.?in|expired|unauthorized|authentication|credential|quota|rate.?limit|network|could not resolve|connection refused|offline' && infra; retry "claude rc=$RC"; fi
# The day must produce a learning whether it traded, won, lost or waited: a NEW dated learnings.md entry and a researched source in the verdict.
V="$IMP/$DAY.verdict"
[ "$(stat -c %s "$IMP/learnings.md" 2>/dev/null || echo 0)" -gt "$LB" ] && NEW="$(tail -c +$((LB+1)) "$IMP/learnings.md")" || NEW=""
{ grep -q "$DAY" <<<"$NEW" && [ "${#NEW}" -ge 200 ] && grep -qE 'https?://' <<<"$NEW"; } || retry "no new dated $DAY learnings.md entry (>=200 chars with a source URL); nothing was learned"
research_ok() {                                         # a real source: not none/n/a, >=40 chars, a URL that is not a placeholder host
  local l
  while IFS= read -r l; do
    [ "${#l}" -ge 40 ] && ! grep -qiE '^RESEARCH:[[:space:]]*(none|n/a|nothing|skipped)\b' <<<"$l" \
      && grep -oE 'https?://[^][ )>"]+' <<<"$l" | grep -qviE '^https?://([^/]*@)?([a-z0-9.-]*\.)?(example\.(com|org)|localhost|127\.0\.0\.1)([:/?#]|$)' && return 0
  done < <(grep '^RESEARCH:' "$V" 2>/dev/null); return 1
}
research_ok || retry "verdict has no RESEARCH: line with a real source URL"
# ground truth: the RESULT line must agree with the fills log about whether the day traded
RL="$(grep -m1 '^RESULT:' "$V" 2>/dev/null)"
[ -n "$(sed 's/^RESULT:[[:space:]]*//' <<<"$RL")" ] || retry "verdict has no non-empty RESULT: line (cannot check it against the fills log)"   # an omitted line must not skip the check
NOTRADE='^RESULT:[[:space:]]*(none|no trade|no fill|no position|flat)\b'   # anchored: "none of the partials hit" is not a no-trade claim
if grep -q "^$DAY," "$SNAP/f"; then grep -qiE "$NOTRADE" <<<"$RL" && retry "RESULT says no trade but fills-opus.csv has a $DAY trade"
else grep -qiE "$NOTRADE" <<<"$RL" || retry "RESULT claims a trade but fills-opus.csv has no $DAY row"; fi   # snapshot, never the live file; its absence was refused before the agent ran
RWL="$(grep -m1 '^REWARD:' "$V" 2>/dev/null)"
[ -n "$(sed 's/^REWARD:[[:space:]]*//' <<<"$RWL")" ] || retry "verdict has no non-empty REWARD: line"   # same rule as RESULT: omission must not skip the check
# prose cannot be queried: the day must also land as one structured row, so a month of days is a dataset and a hypothesis survives across nights
# PRINCIPLE: the graded agent is never graded by its own copy of the grader. The branch holds the agent's edits, so grade with main's reward.py.
RWTMP="$(mktemp --suffix=.py)"
git show "$BASE:executor/reward.py" > "$RWTMP" 2>/dev/null || : > "$RWTMP"   # BASE == main (checked above)
LHTMP="$(mktemp --suffix=.py)"; trap 'chmod -R u+w "$SNAP" 2>/dev/null; rm -rf "$SNAP" "$CTRL" "$OUT" "$RWTMP" "$LHTMP"; _unstash' EXIT
git show "$BASE:scripts/label-history.py" > "$LHTMP" 2>/dev/null || : > "$LHTMP"
export FINALTRY=$([ "$(cat "$IMP/$DAY.attempts" 2>/dev/null || echo 1)" -ge "${TE_IMPROVE_TRIES:-3}" ] && echo 1 || echo 0)   # last try: an uncomputable replay must not lose the day
export LESSON="$(grep -h '^LESSON:' "$V" 2>/dev/null)" NEWTXT="$NEW"   # exported: the python below reads them from its environment
WHY="$(python3 -I - "$IMP/learning-data.jsonl" "$DAY" "$SNAP/f" "$RWTMP" "$PY" "$PLUG" "$LHTMP" "$CTRL" "$RWL" <<'PYJSON'
import csv, importlib.util, json, math, os, subprocess, sys
need = {"day","traded","result_r","exit_reason","mfe_r","mae_r","decision_quality","hypothesis","hypothesis_status","sources","change","code_sha","planned_tp_r","reward","reward_components","reward_version"}
day = sys.argv[2]
# finite only: nan/inf are truthy numbers that defeat every abs(a-b)>tol comparison and make reward.score() silently drop components
num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
def cell(f, col):                                 # fills cell as a finite float, or None when the column is absent, blank, nan or text ("n/a (no target)")
    try: c = float(f[0][rows[0].index(col)])
    except (ValueError, IndexError): return None
    return c if math.isfinite(c) else None
try: rows = list(csv.reader(open(sys.argv[3])))
except OSError: rows = None                       # R10: fail CLOSED. The snapshot exists by construction, so this is a real fault, never "nothing to check against"
def scell(f, col):                                # fills text cell lower-cased, or None when absent/blank/nan
    try: c = f[0][rows[0].index(col)].strip().lower()
    except (ValueError, IndexError): return None
    return c if c and c != "nan" else None
def load_classify():                              # R6: label-history.py's OWN definition, lifted by AST (the script imports pandas, which this -I interpreter lacks): thresholds and classify() are not re-implemented
    import ast
    t = ast.parse(open(sys.argv[7]).read()); keep = [n for n in t.body if (isinstance(n, ast.Assign) and "WIN_R" in ast.unparse(n.targets[0])) or (isinstance(n, ast.FunctionDef) and n.name == "classify")]
    ns = {}; exec(compile(ast.Module(keep, []), "label-history.py", "exec"), ns); return ns["classify"]
try: classify = load_classify()
except Exception as e: classify = e
def sha_ok(sha):                                  # R11: a real commit already on main, so a made-up sha cannot open its own measurement era
    import re
    if not re.fullmatch(r"[0-9a-f]{7,40}", sha): return False
    g = lambda *a: subprocess.run(["git", "-C", sys.argv[6]] + list(a), capture_output=True).returncode == 0
    return g("cat-file", "-e", sha + "^{commit}") and g("merge-base", "--is-ancestor", sha, "main")
def ctrl(msg):                                    # R7b: a control that cannot run must look inert to an operator, not like a passing one
    open(sys.argv[8], "a").write(msg + "\n")
try:                                              # by path: -I drops PYTHONPATH, and this skips executor/__init__ side effects
    if not open(sys.argv[4]).read().strip(): raise ImportError("git show main:executor/reward.py gave nothing")
    spec = importlib.util.spec_from_file_location("reward", sys.argv[4])
    rw = importlib.util.module_from_spec(spec); spec.loader.exec_module(rw)
except Exception as e: rw = e
UNVER = []
def setup_existed(day):
    """F13: did the mechanical z-fade rule see a signal that day? executor/baseline.py replays it (the venv python has pandas; this -I interpreter does not).
    True/False only on a computable replay; anything else (no bars yet, import or replay failure) -> None, and the flag is then NOT set: a wrong flag is worse than a missing one."""
    code = "import json;from executor import baseline;b=baseline.setup_fact(%r);print(json.dumps(b['setup_existed']))" % day
    try:
        out = subprocess.run([sys.argv[5], "-c", code], cwd=sys.argv[6], env=dict(os.environ, PYTHONPATH=sys.argv[6]), capture_output=True, text=True, timeout=300)
        v = json.loads(out.stdout.strip().splitlines()[-1])
    except Exception: return None
    return v if isinstance(v, bool) else None
def check(o):
    if isinstance(rw, Exception): return "executor/reward.py cannot be imported from main (%s: %s): a repo problem, not the night's work" % (type(rw).__name__, rw)
    if need - set(o): return "missing keys " + ",".join(sorted(need - set(o)))
    if not isinstance(o["sources"], list): return "sources is not a list"
    if not o["decision_quality"]: return "decision_quality is empty"
    if not isinstance(o["code_sha"], str) or not o["code_sha"].strip(): return "code_sha must be a non-empty string"
    if not sha_ok(o["code_sha"].strip()): return "code_sha=%r is not a commit on main (use `git rev-parse --short HEAD`): a made-up sha would start its own measurement era" % o["code_sha"]
    if rows is None: return "fills-opus.csv snapshot unreadable: cannot grade (fail closed)"
    for k in ("result_r", "mfe_r", "mae_r", "planned_tp_r"):     # every number the reward reads: a non-finite or non-numeric value is rejected whether or not the day traded
        if o[k] is not None and not num(o[k]): return "%s must be a finite number or null (got %r)" % (k, o[k])
    h = o["hypothesis"]                           # falsifiable in form: needs a number, an N-fills horizon or a date
    if h is not None and not (isinstance(h, str) and any(c.isdigit() for c in h)): return "hypothesis has no digit (no testable horizon)"
    dr = rows[0].index("dry_run") if rows and "dry_run" in rows[0] else None   # dry-run fills are not trades: te.py and backfill skip them too
    f = [r for r in rows[1:] if r and r[0] == day and (dr is None or dr >= len(r) or r[dr].strip() != "True")] if rows is not None else []
    if rows is not None:
        if o["traded"] is not bool(f): return "traded=%r disagrees with fills-opus.csv (%s a %s row)" % (o["traded"], "has" if f else "has no", day)
        if f:
            r = cell(f, "R")
            if r is None:                         # R8: same rule as mfe/mae below: an unverifiable number is not free
                if o["result_r"] is not None: return "result_r=%s but fills-opus.csv R is blank/unusable for this fill, so the claim cannot be verified: write null" % o["result_r"]
            elif not num(o["result_r"]): return "result_r must be a number (fills-opus.csv has a %s fill)" % day
            elif abs(r - o["result_r"]) > 0.02: return "result_r=%s disagrees with fills-opus.csv R=%s" % (o["result_r"], r)
            # R9: exit_reason decides the r4 heat charge (a stop removes it), so it is a measurement: the executor's own `reason` column
            fr = scell(f, "reason"); er = o["exit_reason"].strip().lower() if isinstance(o["exit_reason"], str) else o["exit_reason"]
            if fr is None:
                if er not in (None, ""): return "exit_reason=%r but fills-opus.csv reason is blank for this fill, so the claim cannot be verified: write null" % o["exit_reason"]
            elif er != fr: return "exit_reason=%r disagrees with fills-opus.csv reason=%r" % (o["exit_reason"], fr)
            # mfe_r/mae_r/planned_tp_r drive the giveback and heat penalties, so they are measurements, not claims. Limit: decision_quality and hypothesis_status are judgement calls with no ground truth anywhere, so they stay self-reported.
            # A fill that has a value must be matched. A fill with a blank/nan/absent/text cell cannot be verified, so the claim must be null (reward then omits that component with a note): an unverifiable number is not free.
            for k, col, tol in (("mfe_r", "mfe_R", 0.02), ("mae_r", "mae_R", 0.02), ("planned_tp_r", "planned_rr", 0.05)):
                c = cell(f, col)
                if c is None:
                    if o[k] is not None: return "%s=%s but fills-opus.csv %s is blank/unusable for this fill, so the claim cannot be verified: write null" % (k, o[k], col)
                elif not num(o[k]) or abs(c - o[k]) > tol: return "%s=%s disagrees with fills-opus.csv %s=%s" % (k, o[k], col, c)
    if f and any(c is None for c in (cell(f, "R"), cell(f, "mfe_R"), cell(f, "mae_R"))) and o["decision_quality"] != "unknowable":   # R6b: a blank measured cell must not be a loophole to a free "correct" label
        return "decision_quality=%r but fills-opus.csv R/mfe_R/mae_R has a blank cell for this fill, so the label cannot be derived: use unknowable" % o["decision_quality"]
    if f and all(c is not None for c in (cell(f, "R"), cell(f, "mfe_R"), cell(f, "mae_R"))):   # R6: the label of a traded day is derived from the executor's measured R/MFE/MAE, never taken from the agent
        if isinstance(classify, Exception): return "scripts/label-history.py classify() cannot be loaded from main (%s): a repo problem, not the night's work" % classify
        mech = classify(cell(f, "R"), cell(f, "mfe_R"), cell(f, "mae_R"))
        if o["decision_quality"] != mech: return "decision_quality=%r but the executor's measured R=%s mfe_R=%s mae_R=%s are %r under scripts/label-history.py's definition: use %s" % (o["decision_quality"], cell(f, "R"), cell(f, "mfe_R"), cell(f, "mae_R"), mech, mech)
    # the agent cannot assert its own score: recompute it from the row and the day's real fill
    o = dict(o); o.pop("setup_existed", None); o.pop("reward_unverified", None)   # the agent cannot assert these flags either: only the wrapper sets them
    if o["traded"] is False:                      # R7: every label on a no-trade day, not just no_setup
        se = setup_existed(day)
        if se is None:                            # a missed setup would silently score 0.0 as no_setup: retry; on the last try keep the day but mark the row
            if os.environ.get("FINALTRY") != "1": return "setup_existed replay not computable for %s: price cache missing; retrying" % day
            UNVER.append(1); ctrl("setup_existed replay not computable for %s on the final attempt: row accepted but marked reward_unverified (a no-trade label is UNVERIFIED)" % day)
        else:
            o["setup_existed"] = se
            if not se and o["decision_quality"] != "no_setup": return "decision_quality=%r on a no-trade day but the mechanical replay found no setup on %s: the only fitting label is no_setup" % (o["decision_quality"], day)
            if se and o["decision_quality"] not in ("missed", "unknowable"): return "decision_quality=%r on a no-trade day but the mechanical replay found a setup on %s: only missed/unknowable fit a day with a setup (the replay found a setup, so a no_setup claim is priced as missed)" % (o["decision_quality"], day)
    got = rw.score(o, dict(zip(rows[0], f[0])) if f else None)
    if o["reward_version"] != rw.VERSION: return "reward_version=%r but executor/reward.py is %r" % (o["reward_version"], rw.VERSION)
    if not num(o["reward"]) or abs(o["reward"] - got["total"]) > 0.001: return "reward=%r but recomputed %r from the row (stated reward is not a measurement)%s" % (o["reward"], got["total"], "; the mechanical replay found a setup on %s, so a no_setup claim is priced as missed: use decision_quality missed or justify no_setup" % day if o.get("setup_existed") else "")
    rc = o["reward_components"]
    if not isinstance(rc, dict) or set(rc) != set(got["components"]) or any(not num(v) or abs(v - got["components"][k]) > 0.001 for k, v in rc.items()):
        return "reward_components=%r but recomputed %r" % (rc, got["components"])
    import re
    if o["traded"] is False:                      # evidence rule, narrow: a counterfactual R claim on a no-trade day must be anchored to the advantage table's baseline figure
        claim = re.compile(r"\b(saved|avoided|cost|would have)\b.*\d+(\.\d+)?\s*R\b", re.I)
        for name, txt in (("LESSON", os.environ.get("LESSON", "")), ("learnings.md entry", os.environ.get("NEWTXT", ""))):
            if any(claim.search(l) for l in txt.splitlines()) and not (re.search(r"baseline", txt, re.I) and re.search(r"(?<![\w.])[+-]\d+(\.\d+)?", txt)):
                return "%s makes a counterfactual R claim (saved/avoided/cost/would have ... R) on a no-trade day without the word 'baseline' and a signed number: quote the advantage-table baseline figure (e.g. 'baseline +0.4R') or drop the claim" % name
    les = os.environ.get("LESSON", "")         # the trader is shown this line: it must cite today's data (a number), not a maxim (improve-prompt.md LESSON)
    if les.strip() and not re.search(r"\d", les.split(":", 1)[-1]): return "verdict LESSON line has no number: cite a figure from today's data (exit reason with MFE_R/MAE_R, slippage, spread, a time)"
    if les.strip() and not re.search(r"\b\d{1,2}:\d{2}\b|baseline", les, re.I):   # a stray digit is not data: one figure must match today's row or fill (a time, or the baseline rule above, also count)
        known = {round(abs(float(x)), 2) for x in [v for v in o.values() if num(v)] + [c for c in (f[0] if f else []) if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", str(c).strip())]}   # numeric fields only: dates and ids are not figures
        if not any(round(abs(float(x)), 2) in known for x in re.findall(r"\d+(?:\.\d+)?", les.split(":", 1)[-1])): return "verdict LESSON line cites no figure from today's row or fills-opus.csv: quote one (e.g. mfe_r, mae_r, result_r, slippage, spread) or a time"
    m = re.fullmatch(r"REWARD:\s*([+-]?\d+(?:\.\d+)?)\s*\(.+\)\s*", sys.argv[9])   # the verdict line is read by humans: it must carry the recomputed number, not any text
    if not m: return "verdict REWARD line %r is not 'REWARD: <number> (<components>)'" % sys.argv[9]
    if abs(float(m.group(1)) - got["total"]) > 0.01: return "verdict REWARD line says %s but the wrapper recomputed %r" % (m.group(1), got["total"])
    return None
why = "no row for the day"
try: lines = open(sys.argv[1]).read().splitlines()
except OSError: lines = []
mine = []
for l in lines:
    try: o = json.loads(l)
    except ValueError: continue
    if isinstance(o, dict) and o.get("day") == day: mine.append(o)
if len(mine) > 1: print("learning-data.jsonl has %d rows for %s (the agent appended twice; one row per day)" % (len(mine), day)); sys.exit(1)
if mine:                                          # last row wins if this ever relaxes
    why = check(mine[-1])
    if why is None:
        if UNVER or "reward_unverified" in mine[-1]:   # the wrapper owns this key: drop any agent-written one, set it only when the replay was uncomputable
            row = {k: v for k, v in mine[-1].items() if k != "reward_unverified"}
            if UNVER: row["reward_unverified"] = True
            keep = []
            for l in lines:
                try: ok = json.loads(l).get("day") == day
                except (ValueError, AttributeError): ok = False
                keep.append(json.dumps(row, separators=(",", ":")) if ok else l)
            open(sys.argv[1], "w").write("".join(l + "\n" for l in keep))
        sys.exit(0)
print(why); sys.exit(1)
PYJSON
)"; WRC=$?
[ -s "$CTRL" ] && inc "$(head -1 "$CTRL")"                  # visible in incidents.md, not buried in the day log
[ "$WRC" = 0 ] || retry "no valid $DAY row in learning-data.jsonl (the day was not recorded as data): $WHY"
[ "$(git rev-parse --abbrev-ref HEAD)" = "$BR" ] || back "agent left branch $BR; discarded"
git add -A >/dev/null; git diff --cached --quiet || git commit -qm "auto/$DAY: uncommitted agent edits"
CH="$(git diff --name-only "$BASE"..HEAD)"
# Protected set: the grader, its invigilator and everything that clears the gate or touches the live order path.
# tests/ is NOT banned wholesale: improve-prompt.md step 4 obliges the agent to add or update a test for a logic change. Design: the agent may ADD new tests/ files
# (status A) but may not modify, delete or rename an existing one (anything but A), so it can extend the gate that judges it and cannot weaken it.
# --no-renames makes a rename a D+A, so moving a test away is a rejected deletion. Added tests only run if gate-check.sh lists them, and that file is protected: a human wires them in.
BADT="$(git diff --name-status --no-renames "$BASE"..HEAD -- tests | grep -v '^A' || true)"
[ -z "$BADT" ] || back "existing test modified/deleted (tests may only be added); discarded $BR"
# policy memory write, as a function: a "no change tonight" night passed the agent and the validator too, and its lessons must reach the trader (it used to exit before this)
pm_write() {
NF=$(tail -n +2 "$SNAP/f" 2>/dev/null | grep -vic ',True,'); NF=${NF:-0}   # grep -c prints 0 and exits 1 on no match: `|| echo 0` made NF "0\n0", which errored the -lt test and skipped the cap
PMN="${TE_PM_MIN_FILLS:-${TE_MIN_FILLS:-1}}"
if [ "${TE_DRY:-0}" != 1 ]; then PM="$IMP/policy-memory.txt"
  if [ "$NF" -lt "$PMN" ]; then
    # Writing the state is not enough: NOT writing a new .txt leaves any EARLIER one on disk, and
    # opus_trader.py feeds the live trader whatever .txt it finds that is younger than TE_POLICY_MAX_AGE_H.
    # So a day that drops back below the threshold would still serve the old prior while the state said
    # WITHHELD. Withholding means the file must not be there at all.
    rm -f "$PM"
    # Lessons (not the reward-ranked block) must still reach the trader below the threshold; a failed/empty lessons call keeps the withholding.
    PMT="$(mktemp "$PM.XXXXXX")"
    if { echo "# as_of $DAY"; timeout "${TE_PM_TIMEOUT:-600}" "$PY" "$TE_PY" policy-memory --lessons-only 2>/dev/null; } > "$PMT" && [ "$(wc -l < "$PMT")" -gt 1 ]; then mv -f "$PMT" "$PM"
      echo "WITHHELD as_of $DAY: $NF live fills < $PMN (TE_PM_MIN_FILLS); reward-ranked prior withheld, policy-memory.txt holds the lessons section only" > "$IMP/policy-memory.state"
    else rm -f "$PMT"
      echo "WITHHELD as_of $DAY: $NF live fills < $PMN (TE_PM_MIN_FILLS); policy-memory.txt is removed, the live trader sees no prior" > "$IMP/policy-memory.state"; fi
    inc "policy memory WITHHELD: $NF live fills < $PMN"
  else PMT="$(mktemp "$PM.XXXXXX")"
    PRC=0; { echo "# as_of $DAY"; timeout "${TE_PM_TIMEOUT:-600}" "$PY" "$TE_PY" policy-memory 2>/dev/null; PRC=$?; } > "$PMT"   # it took >2 min once: a hang must not hold the night
    if [ "$PRC" = 124 ]; then rm -f "$PMT"; inc "policy-memory regeneration timed out after ${TE_PM_TIMEOUT:-600}s; previous file kept"
    elif [ "$PRC" = 0 ] && [ "$(wc -l < "$PMT")" -gt 1 ]; then mv -f "$PMT" "$PM"; echo "ACTIVE as_of $DAY: $NF live fills >= $PMN" > "$IMP/policy-memory.state"; else rm -f "$PMT"; inc "policy-memory regeneration failed; previous file kept"; fi; fi; fi
}
[ -z "$CH" ] && { pm_write; git checkout -q main; log "no change tonight"; relc; exit 0; }
printf '%s\n' "$CH" | grep -qxE 'scripts/set-login.sh|cron/te-improve.sh|cron/te-weekly.sh|cron/improve-prompt.md|cron/te-learncheck.sh|executor/reward.py|scripts/verify-rewards.py|tools/gate-check.sh|scripts/te.py|executor/opus_trader.py|executor/shadow.py|executor/baseline.py|executor/__init__.py|executor/config.py|scripts/label-history.py|tests/test_reward\.py|tests/test_baseline[a-z_]*\.py|tests/test_label_history\.py' && back "protected file edited; discarded $BR"   # reward.py grades the agent, te-learncheck.sh reports on it: a graded agent may not edit its own grader or invigilator
grep -q 'TRADE_MODE_DEMO = 0' executor/risk.py && grep -q 'is not DEMO (0); live trading is not supported' executor/risk.py || back "DEMO lock altered; discarded $BR"
# Run MAIN's gate-check, as main's reward.py grades: the branch's copy is the agent's. It must live in tools/ because it cd's to its own parent dir; removed straight after.
GC="tools/.gate-main.sh"; git show main:tools/gate-check.sh > "$GC" 2>/dev/null; bash "$GC" > "$IMP/$DAY.gates" 2>&1; rm -f "$GC"; tail -1 "$IMP/$DAY.gates" | grep -q 'ALL OFFLINE GATES PASS' || back "gates failed; discarded $BR (see $DAY.gates)"
grep -q '^REPLAY: worse' "$IMP/$DAY.verdict" 2>/dev/null && back "replay worse; discarded $BR"
# the night passed every check: only now may its policy memory reach the next 02:00 live prompt. Temp file in the same dir + mv: the live trader never reads a half-written file. Never on a failure path or a dry run.
# F3: the live trader reads this file, so it is the thing that must wait for evidence, not just the code. Same discipline as the deploy gate, own documented threshold:
# TE_PM_MIN_FILLS (default = TE_MIN_FILLS, 1 live fill). Below it NO file is written; improve/policy-memory.state says which state it is in (WITHHELD/ACTIVE, fills, threshold, day) for any reader (17:30 report) and an incident is logged.
pm_write
# rebuild the memory graph (structured session history for the trader)
timeout 120 "$PY" -I "$PLUG/scripts/build-memory-graph.py" >>"$IMP/$DAY.log" 2>&1 || true
# TE_MIN_FILLS default is 1: one finished trade earns one learning cycle. The old default of 20 meant roughly a month at
# ~0.5 trades/day before any lesson reached the strategy, which is not caution, it is a feedback loop too slow to be one.
# What protects a change is not the number of trades BEFORE it, it is what measures it AFTER: main's gate-check, the
# replay verdict (never "worse"), the protected-file and DEMO locks above, and the per-day baseline comparison
# (executor/baseline.py) that scores each session against the mechanical rule, so a bad change shows up the next day
# rather than in a month. Set TE_MIN_FILLS higher to go back to batching.
if [ "$NF" -lt "${TE_MIN_FILLS:-1}" ]; then git checkout -q main
  inc "proposed a change on $BR, NOT deployed: $NF live fills < ${TE_MIN_FILLS:-1} (merge by hand: git merge --ff-only $BR)"; relc; exit 0; fi
if [ "$DEPLOY" != 1 ] || [ "${TE_DRY:-0}" = 1 ]; then git checkout -q main; log "passed, not deployed (deploy=$DEPLOY dry=${TE_DRY:-0}); branch kept"; relc; exit 0; fi
git checkout -q main && git merge -q --ff-only "$BR" || back "merge failed"
git push -q origin main || inc "push failed (deployed locally anyway)"
log "DEPLOYED $(git rev-parse --short HEAD): $(grep '^CHANGE:' "$IMP/$DAY.verdict" 2>/dev/null)"; relc
