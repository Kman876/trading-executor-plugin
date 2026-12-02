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
# hold-to-exit leaves the runner alive all day, so a live runner no longer means the day is unfinished: gate on te-close having run.
if [ ! -f "$CRON_DIR/close-$DAY.log" ]; then [ "$(date +%H)" -ge 16 ] && { echo "$DAY improver: te-close never ran by 16:40, analysis skipped" >> "$IMP/incidents.md"; touch "$IMP/$DAY.done"; }; exit 0; fi
touch "$IMP/$DAY.done"
DEPLOY="${TE_DEPLOY:-$([ "$(date +%u)" = 5 ] && echo 0 || echo 1)}"
cd "$PLUG" || exit 1
inc() { echo "$DAY improver: $*" >> "$IMP/incidents.md"; log "$*"; }
[ -z "$(git status --porcelain --untracked-files=no)" ] || { inc "dirty worktree, skipped"; exit 0; }
git checkout -q main || { inc "checkout main failed"; exit 0; }
BASE="$(git rev-parse HEAD)"; BR="auto/$DAY"
git checkout -q -B "$BR"
P="$(sed -e "s|{{DAY}}|$DAY|g" -e "s|{{DEPLOY}}|$DEPLOY|g" -e "s|{{IMP}}|$IMP|g" -e "s|{{BRANCH}}|$BR|g" cron/improve-prompt.md)"
log "== improver $DAY deploy=$DEPLOY base=${BASE:0:12}"
timeout 5400 "$CLAUDE_BIN" -p "$P" --model "${TE_IMPROVE_MODEL:-claude-opus-5-5}" --permission-mode acceptEdits \
  --allowedTools "Bash Read Edit Write Glob Grep WebSearch WebFetch Skill mcp__plugin_surf_surf__*" < /dev/null; RC=$?; log "claude rc=$RC"
back() { git checkout -q -f main; inc "$1"; exit 0; }
retry() {                                               # a lost or lazy agent must not burn the day: retry at the next hourly slot, 3 tries max
  git checkout -q -f main 2>/dev/null
  A="$IMP/$DAY.attempts"; N=$(cat "$A" 2>/dev/null || echo 1)
  if [ "$N" -lt "${TE_IMPROVE_TRIES:-3}" ]; then echo $((N+1)) > "$A"; rm -f "$IMP/$DAY.done"; inc "$1 (attempt $N), retrying at the next hourly slot"
  else inc "$1 (attempt $N), giving up today"; fi
  exit 0
}
[ "$RC" != 0 ] && retry "claude rc=$RC"
# The day must produce a learning whether it traded, won, lost or waited: a dated learnings.md entry and a researched source in the verdict.
grep -q "$DAY" "$IMP/learnings.md" 2>/dev/null || retry "no dated $DAY entry in learnings.md (nothing was learned)"
grep -qE '^RESEARCH:.*https?://' "$IMP/$DAY.verdict" 2>/dev/null || retry "verdict has no RESEARCH: line with a source URL"
[ "$(git rev-parse --abbrev-ref HEAD)" = "$BR" ] || back "agent left branch $BR; discarded"
git add -A >/dev/null; git diff --cached --quiet || git commit -qm "auto/$DAY: uncommitted agent edits"
CH="$(git diff --name-only "$BASE"..HEAD)"
[ -z "$CH" ] && { git checkout -q main; log "no change tonight"; exit 0; }
printf '%s\n' "$CH" | grep -qxE 'scripts/set-login.sh|cron/te-improve.sh|cron/te-weekly.sh|cron/improve-prompt.md' && back "protected file edited; discarded $BR"
grep -q 'TRADE_MODE_DEMO = 0' executor/risk.py && grep -q 'is not DEMO (0); live trading is not supported' executor/risk.py || back "DEMO lock altered; discarded $BR"
bash tools/gate-check.sh > "$IMP/$DAY.gates" 2>&1; tail -1 "$IMP/$DAY.gates" | grep -q 'ALL OFFLINE GATES PASS' || back "gates failed; discarded $BR (see $DAY.gates)"
grep -q '^REPLAY: worse' "$IMP/$DAY.verdict" 2>/dev/null && back "replay worse; discarded $BR"
if [ "$DEPLOY" != 1 ] || [ "${TE_DRY:-0}" = 1 ]; then git checkout -q main; log "passed, not deployed (deploy=$DEPLOY dry=${TE_DRY:-0}); branch kept"; exit 0; fi
git checkout -q main && git merge -q --ff-only "$BR" || back "merge failed"
git push -q origin main || inc "push failed (deployed locally anyway)"
log "DEPLOYED $(git rev-parse --short HEAD): $(grep '^CHANGE:' "$IMP/$DAY.verdict" 2>/dev/null)"
