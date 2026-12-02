#!/usr/bin/env node
// Usage: node scripts/verify-backfill.mjs <YYYY-MM-DD>
// Checks the improver's recorded artefacts for a day against each other and against fills-opus.csv.
import { readFileSync, existsSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { homedir } from 'node:os';

const day = process.argv[2];
if (!/^\d{4}-\d{2}-\d{2}$/.test(day || '')) { console.error('usage: node scripts/verify-backfill.mjs <YYYY-MM-DD>'); process.exit(2); }
const home = process.env.TE_HOME || join(homedir(), '.trading-executor');
const imp = join(home, 'improve');
const read = (p) => (existsSync(p) ? readFileSync(p, 'utf8') : null);
const fails = [];
const check = (label, ok, why = '') => { console.log(`${ok ? 'PASS' : 'FAIL'}  ${label}${ok || !why ? '' : ' -- ' + why}`); if (!ok) fails.push(label); };

const verdict = read(join(imp, `${day}.verdict`));
check(`${day}.verdict exists`, verdict !== null, 'missing');
const lines = (verdict || '').split('\n');
const field = (k) => lines.find((l) => l.startsWith(k + ':')) ?? '';
for (const k of ['CHANGE', 'RESULT', 'LESSON']) check(`verdict ${k}: non-empty`, field(k).slice(k.length + 1).trim() !== '', `no ${k}: line with content`);
check('verdict RESEARCH: has http(s) URL', /^RESEARCH:.*https?:\/\//m.test(verdict || ''), 'no RESEARCH: line with a URL');

const logp = join(imp, `${day}.log`);
check(`${day}.log non-empty`, existsSync(logp) && statSync(logp).size > 0, 'missing or empty');
check('learnings.md mentions the day', (read(join(imp, 'learnings.md')) || '').includes(day), `no line mentioning ${day}`);

const fills = read(join(home, 'fills-opus.csv'));
check('fills-opus.csv readable', fills !== null, 'missing');
if (fills !== null) {
  const traded = fills.split('\n').some((l) => l.startsWith(day + ','));
  const none = /\bnone\b/i.test(field('RESULT'));
  check(`RESULT matches ground truth (${traded ? 'fill exists' : 'no fill'})`, traded ? !none : none,
    traded ? 'RESULT says none but fills-opus.csv has a row for the day' : 'no fill that day but RESULT does not mention none');
}

if (fails.length) { console.log(`BACKFILL FAILED: ${fails.length} check(s): ${fails.join('; ')}`); process.exit(1); }
console.log('BACKFILL OK');
