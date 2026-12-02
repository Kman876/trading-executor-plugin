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
[ -f "$IMP/$DAY.done" ] && exit 0                       # hourly 08:40-16:40: first run after te-close does the work
# hold-to-exit leaves the runner alive all day, so a live runner no longer means the day is unfinished: wait for te-close until 16:00, then analyse anyway.
NOCLOSE=0; if [ ! -f "$CRON_DIR/close-$DAY.log" ]; then [ "$(date +%H)" -ge 16 ] || exit 0; NOCLOSE=1; fi
touch "$IMP/$DAY.done"
DEPLOY="${TE_DEPLOY:-$([ "$(date +%u)" = 5 ] && echo 0 || echo 1)}"
cd "$PLUG" || exit 1
inc() { echo "$DAY improver: $*" >> "$IMP/incidents.md"; log "$*"; }
[ "$NOCLOSE" = 1 ] && inc "te-close never ran by 16:00; $DAY analysed without it"
[ -z "$(git status --porcelain --untracked-files=no)" ] || { inc "dirty worktree, skipped"; exit 0; }
git checkout -q main || { inc "checkout main failed"; exit 0; }
BASE="$(git rev-parse HEAD)"; BR="auto/$DAY"
git checkout -q -B "$BR"
P="$(sed -e "s|{{DAY}}|$DAY|g" -e "s|{{DEPLOY}}|$DEPLOY|g" -e "s|{{IMP}}|$IMP|g" -e "s|{{BRANCH}}|$BR|g" cron/improve-prompt.md)"
log "== improver $DAY deploy=$DEPLOY base=${BASE:0:12}"
LB=$(stat -c %s "$IMP/learnings.md" 2>/dev/null || echo 0)   # learnings.md survives the branch discard: only text appended after this point counts
OUT="$(mktemp)"; trap 'rm -f "$OUT"' EXIT
timeout 5400 "$CLAUDE_BIN" -p "$P" --model "${TE_IMPROVE_MODEL:-claude-opus-5-5}" --permission-mode acceptEdits \
  --allowedTools "Bash Read Edit Write Glob Grep WebSearch WebFetch Skill mcp__plugin_surf_surf__*" < /dev/null 2>&1 | tee "$OUT"; RC=${PIPESTATUS[0]}; log "claude rc=$RC"
back() { git checkout -q -f main; inc "$1"; exit 0; }
retry() {                                               # a lost or lazy agent must not burn the day: retry at the next hourly slot, 3 tries max
  git checkout -q -f main 2>/dev/null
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
if [ "$RC" != 0 ]; then grep -qiE 'login|log in|sign.?in|expired|unauthorized|authentication|credential|quota|rate.?limit|network|could not resolve|connection refused|offline' "$OUT" && infra; retry "claude rc=$RC"; fi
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
if [ -n "$RL" ] && [ -f "$TE_HOME/fills-opus.csv" ]; then
  NOTRADE='^RESULT:[[:space:]]*(none|no trade|no fill|no position|flat)\b'   # anchored: "none of the partials hit" is not a no-trade claim
  if grep -q "^$DAY," "$TE_HOME/fills-opus.csv"; then grep -qiE "$NOTRADE" <<<"$RL" && retry "RESULT says no trade but fills-opus.csv has a $DAY trade"
  else grep -qiE "$NOTRADE" <<<"$RL" || retry "RESULT claims a trade but fills-opus.csv has no $DAY row"; fi
fi
# prose cannot be queried: the day must also land as one structured row, so a month of days is a dataset and a hypothesis survives across nights
python3 -I - "$IMP/learning-data.jsonl" "$DAY" <<'PYJSON' || retry "no valid $DAY row in learning-data.jsonl (the day was not recorded as data)"
import json, sys
need = {"day","traded","result_r","exit_reason","mfe_r","mae_r","decision_quality","hypothesis","hypothesis_status","sources","change"}
try: lines = open(sys.argv[1]).read().splitlines()
except OSError: sys.exit(1)
for l in lines:
    if not l.strip(): continue
    try: o = json.loads(l)
    except ValueError: continue
    if isinstance(o, dict) and o.get("day") == sys.argv[2] and need <= set(o):
        sys.exit(0 if isinstance(o.get("sources"), list) and o.get("decision_quality") else 1)
sys.exit(1)
PYJSON
[ "$(git rev-parse --abbrev-ref HEAD)" = "$BR" ] || back "agent left branch $BR; discarded"
git add -A >/dev/null; git diff --cached --quiet || git commit -qm "auto/$DAY: uncommitted agent edits"
CH="$(git diff --name-only "$BASE"..HEAD)"
[ -z "$CH" ] && { git checkout -q main; log "no change tonight"; exit 0; }
printf '%s\n' "$CH" | grep -qxE 'scripts/set-login.sh|cron/te-improve.sh|cron/te-weekly.sh|cron/improve-prompt.md' && back "protected file edited; discarded $BR"
grep -q 'TRADE_MODE_DEMO = 0' executor/risk.py && grep -q 'is not DEMO (0); live trading is not supported' executor/risk.py || back "DEMO lock altered; discarded $BR"
bash tools/gate-check.sh > "$IMP/$DAY.gates" 2>&1; tail -1 "$IMP/$DAY.gates" | grep -q 'ALL OFFLINE GATES PASS' || back "gates failed; discarded $BR (see $DAY.gates)"
grep -q '^REPLAY: worse' "$IMP/$DAY.verdict" 2>/dev/null && back "replay worse; discarded $BR"
# "not worse" cannot tell an improvement from noise on a few trades: nothing auto-deploys until the live-fill history is big enough. The branch is kept to merge by hand.
NF=$(tail -n +2 "$TE_HOME/fills-opus.csv" 2>/dev/null | grep -vic ',True,' || echo 0)
if [ "$NF" -lt "${TE_MIN_FILLS:-20}" ]; then git checkout -q main
  inc "proposed a change on $BR, NOT deployed: $NF live fills < ${TE_MIN_FILLS:-20} (merge by hand: git merge --ff-only $BR)"; exit 0; fi
if [ "$DEPLOY" != 1 ] || [ "${TE_DRY:-0}" = 1 ]; then git checkout -q main; log "passed, not deployed (deploy=$DEPLOY dry=${TE_DRY:-0}); branch kept"; exit 0; fi
git checkout -q main && git merge -q --ff-only "$BR" || back "merge failed"
git push -q origin main || inc "push failed (deployed locally anyway)"
log "DEPLOYED $(git rev-parse --short HEAD): $(grep '^CHANGE:' "$IMP/$DAY.verdict" 2>/dev/null)"
