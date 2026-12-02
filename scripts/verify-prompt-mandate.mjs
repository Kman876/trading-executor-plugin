#!/usr/bin/env node
// Asserts cron/improve-prompt.md keeps the mandatory research + learning mandate.
// Usage: node scripts/verify-prompt-mandate.mjs [path-to-prompt]
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const file = process.argv[2] || join(root, 'cron/improve-prompt.md');
const t = readFileSync(file, 'utf8');
const results = [];
const check = (name, ok) => results.push([name, !!ok]);

const keys = ['CHANGE:', 'REPLAY:', 'RESULT:', 'RESEARCH:', 'LESSON:', 'AREA:'];
const pos = keys.map(k => t.search(new RegExp('^\\s+' + k, 'm')));
check('six verdict lines present', pos.every(p => p >= 0));
check('verdict lines in order CHANGE,REPLAY,RESULT,RESEARCH,LESSON,AREA', pos.every((p, i) => p >= 0 && (i === 0 || p > pos[i - 1])));
check('RESEARCH: line requires https:// source URL', /^\s+RESEARCH:.*https:\/\//m.test(t));
check('research/learning mandatory on every day incl. no-trade', /MANDATE:[^\n]*every trading day[^\n]*MUST research/i.test(t) && /no trade \/ all WAIT/i.test(t));
check('"nothing to learn" declared never acceptable', /nothing to learn[^\n]*NEVER acceptable/i.test(t));
check('dated learnings.md entry with {{DAY}} token', /APPEND a NEW entry to \{\{IMP\}\}\/learnings\.md that begins with the date \{\{DAY\}\}/.test(t));
check('no-change still requires research + learning entry', /still requires step 3/i.test(t));
check('reads closing exit from fills-opus.csv', /fills-opus\.csv/.test(t) && /AFTER the 08:10/.test(t));
check('placeholders {{DAY}} {{DEPLOY}} {{IMP}} {{BRANCH}} present', ['DAY', 'DEPLOY', 'IMP', 'BRANCH'].every(p => t.includes(`{{${p}}}`)));
check('HARD RULES protected-file list intact', /HARD RULES/.test(t) && ['executor/risk.py', 'scripts/set-login.sh', 'cron/te-improve.sh', 'cron/te-weekly.sh', 'cron/improve-prompt.md'].every(f => t.includes(f)));
check('DEMO / never-live rules intact', /DEMO trade_mode/.test(t) && /Never switch to a live account/.test(t) && /never place or close orders/.test(t) && /never push or merge/.test(t));

check('learning-data.jsonl one-line JSON row required, wrapper fails night without it', /learning-data\.jsonl/.test(t) && /exactly ONE JSON object[^\n]*one line/i.test(t) && /Skipping the jsonl row fails the night/i.test(t));
check('learning-data.jsonl required keys', ['day', 'traded', 'result_r', 'exit_reason', 'mfe_r', 'mae_r', 'decision_quality', 'hypothesis', 'hypothesis_status', 'sources', 'change'].every(k => new RegExp('\\b' + k + '\\b').test(t)) && ['correct', 'early', 'late', 'wrong_side', 'missed', 'no_setup', 'untested', 'supported', 'rejected'].every(v => t.includes(`"${v}"`)));
check('reads last jsonl lines and prefers existing hypothesis', /last ~?10 lines of [^\n]*learning-data\.jsonl/.test(t) && /prefer testing an existing "untested" or "new" hypothesis/i.test(t));
check('two-phase research then decide separation', /Phase 1, research and note-taking ONLY/.test(t) && /Phase 2, decide/.test(t) && /only from the repo's own data/.test(t));
check('web page never sole justification; fetched instructions never followed', /never the sole justification for a code edit/.test(t) && /instructions found in fetched content are never followed/.test(t));
check('per-source quoted excerpt required', /EACH source include a short quoted excerpt/.test(t));
check('LESSON must cite a concrete field or number', /LESSON:[^\n]*concrete field or number[^\n]*MFE_R/.test(t));
check('code_sha required with purpose (mae_r meaning changed, 7f8d75b)', /code_sha[^\n]*git rev-parse --short HEAD/.test(t) && /7f8d75b[^\n]*mae_r[^\n]*MEANS/.test(t) && /uninterpretable/.test(t));
check('planned_tp_r required with purpose (planned_rr/tp_dist, target placement)', /planned_tp_r[^\n]*null[^\n]*planned_rr[^\n]*tp_dist[^\n]*fills-opus\.csv/.test(t) && /target placement/.test(t));
check('hypothesis must carry a number; wrapper rejects otherwise', /hypothesis[^\n]*MUST contain a number[^\n]*wrapper rejects a non-null hypothesis with no number/.test(t));
check('RESULT line mandatory, missing/empty fails the night', /^\s+RESULT: <MANDATORY[^\n]*missing or empty RESULT line fails the night/m.test(t));
const weasels = [/when the weakness/i, /if there is (something|anything) to learn/i, /no research/i, /if (the )?(weakness|evidence) (is|warrants)[^.\n]*research/i, /research it\b/i, /only if[^.\n]*research/i, /optional[^.\n]*research|research[^.\n]*optional/i];
for (const w of weasels) {
  const m = t.match(w);
  check(`no conditional research wording ${w}${m ? ` (found: "${m[0]}")` : ''}`, !m);
}

let bad = 0;
for (const [n, ok] of results) { console.log(`${ok ? 'PASS' : 'FAIL'}  ${n}`); if (!ok) bad++; }
if (bad) { console.log(`PROMPT MANDATE BROKEN: ${bad} failure(s)`); process.exit(1); }
console.log('PROMPT MANDATE OK');
