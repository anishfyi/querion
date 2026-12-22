// Try to make it write: Querion's own check runs here; the database's replies were recorded from Postgres 16 with a read-only login.
import {check} from './guard.js';
const box = document.getElementById('sql');
const gate = n => document.getElementById(`g${n}`);
const said = {
  'SELECT count(*) FROM orders': ['pass', 'Read-only, with a time limit. Nothing to refuse.', 'pass', 'Allowed to read, so the answer comes back: 1,173.'],
  'SELECT * INTO orders_copy FROM orders': ['stop', 'Refused. “cannot execute SELECT INTO in a read-only transaction”', 'idle', 'Never reached.'],
};
const set = (n, state, ...text) => { const g = gate(n); g.className = state; g.querySelector('p').replaceChildren(...text) };
const why = r => {
  if (r.word) { const m = document.createElement('mark'); m.textContent = r.word; return ['Refused. It contains the word ', m, ', which can change data.'] }
  if (r.why === 'empty query') return ['Nothing to check yet.'];
  if (r.why.startsWith('multiple')) return ['Refused. One query at a time, and this has a semicolon in the middle.'];
  return ['Refused. A query has to start with SELECT or WITH.'];
};
function run() {
  const q = box.value.trim(), r = check(q);
  if (!r.ok) {
    set(1, q ? 'stop' : 'idle', ...why(r));
    if (q.includes("'set'")) gate(1).querySelector('p').append(' Here it’s only a name, so this one is too strict.');
    set(2, 'idle', 'Never reached.'); set(3, 'idle', 'Never reached.');
    return;
  }
  set(1, 'pass', `Lets it through. It starts with ${q.split(/\s/)[0].toUpperCase()}, and has no write word in it.`);
  const s = said[q];
  if (s) { set(2, s[0], s[1]); set(3, s[2], s[3]) }
  else { set(2, 'pass', 'Opened as read-only, with a time limit, so Postgres refuses a write here.'); set(3, 'pass', 'Decides which tables it may read. This page has no database, so it stops here.') }
}
box.addEventListener('input', run);
document.querySelector('.tries').addEventListener('click', e => { const b = e.target.closest('button'); if (b) { box.value = b.dataset.q; run() } });
run();
