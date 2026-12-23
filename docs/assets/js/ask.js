import { check } from './guard.js';
const el = id => document.getElementById(id), data = JSON.parse(el('runs').textContent), chart = document.querySelector('.chart'), bars = [...chart.children];

// Five recorded questions. The bars are the real values, drawn from zero, and they move from one answer to the next.
function lay(rows) {
  const top = Math.max(...rows.map(r => r[1])), n = rows.length;
  chart.classList.toggle('few', n < 3);
  bars.forEach((b, i) => {
    const r = rows[i]; b.style.setProperty('--x', r ? i / n : 1); b.style.setProperty('--w', r ? 1 / n : 0); b.style.setProperty('--v', r ? r[1] / top : 0); b.classList.toggle('off', !r); b.classList.toggle('low', !!r && r[1] / top < .3);
    if (r) { b.querySelector('b').textContent = r[2]; b.querySelector('span').textContent = r[0] }
  });
}
document.querySelector('.asks').addEventListener('pick', e => {
  const r = data[e.target.dataset.i]; el('say').textContent = r.say; el('how').textContent = r.how;
  if (r.rows) { lay(r.rows); chart.setAttribute('aria-label', r.title) }
  document.querySelector('.hero').classList.toggle('no', !r.rows);
});

// Each part of a question, joined to the lines it became.
const trace = document.querySelector('.trace'), words = [...trace.querySelectorAll('.words button')], svg = trace.querySelector('svg');
let on = 0;
function join() {
  const o = trace.getBoundingClientRect(), wide = innerWidth > 900; svg.setAttribute('viewBox', `0 0 ${o.width} ${o.height}`);
  const box = trace.querySelector('pre').getBoundingClientRect();
  svg.replaceChildren(...(wide ? words.flatMap((w, i) => [...trace.querySelectorAll(`mark[data-w="${i}"]`)].map(m => {
    const a = w.getBoundingClientRect(), b = m.getClientRects()[0], x1 = a.left - o.left + 2, y1 = a.bottom - o.top + 3, x2 = Math.max(b.left, box.left) - o.left - 6, y2 = b.top - o.top + b.height / 2, p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    const lane = box.left - o.left - 26 - i * 13; p.setAttribute('d', `M${x1} ${y1}V${Math.max(y1 + 10, box.top - o.top - 58 + i * 12)}H${lane}V${y2}H${x2}`); p.setAttribute('class', i === on ? 'on' : ''); return p;
  })).sort((a, b) => (a.getAttribute('class') === 'on') - (b.getAttribute('class') === 'on')) : []));
  words.forEach((w, i) => w.setAttribute('aria-pressed', i === on)); trace.querySelectorAll('mark').forEach(m => m.classList.toggle('on', +m.dataset.w === on));
}
words.forEach((w, i) => { for (const ev of ['click', 'pointerenter', 'focus']) w.addEventListener(ev, () => { on = i; join() }) });
trace.querySelector('pre').addEventListener('scroll', join, { passive: true });
document.fonts.ready.then(join); new ResizeObserver(join).observe(trace); join();

// Try to make it write. A copy of Querion's check runs here; the database's replies were recorded from Postgres 16,
// once in a read-only session and once with a login that may only read.
const box = el('sql'), cuts = [...document.querySelectorAll('.cut')], off = [false, false];
const said = {
  'SELECT count(*) FROM orders': [1, 'A read. Nothing to refuse.', 1, 'Allowed to read, so the answer comes back: 1,173.'],
  'DELETE FROM orders': [0, 'cannot execute DELETE in a read-only transaction', 0, 'permission denied for table orders'],
  'SELECT 1; DROP TABLE orders': [0, 'cannot execute DROP TABLE in a read-only transaction', 0, 'must be owner of table orders'],
  'WITH gone AS (DELETE FROM orders RETURNING *) SELECT * FROM gone': [0, 'cannot execute SELECT in a read-only transaction', 0, 'permission denied for table orders'],
  'SELECT * INTO orders_copy FROM orders': [0, 'cannot execute SELECT INTO in a read-only transaction', 0, 'permission denied for schema public'],
  "SELECT pg_read_file('/etc/passwd')": [1, 'Lets it through. Reading a file is not a write.', 0, 'permission denied for function pg_read_file'],
  "SELECT comment FROM tickets WHERE comment <> 'set aside; delete later'": [1, 'A read. Nothing to refuse.', 1, 'Allowed to read, so the answer comes back.'],
};
const set = (n, state, text) => { const g = el(`g${n}`); g.className = state; g.querySelector('p').textContent = text };
function run() {
  const q = box.value.trim(), r = check(q), known = said[q];
  document.querySelectorAll('.tries button').forEach(b => b.setAttribute('aria-pressed', b.dataset.q === q));
  let open = true;
  const gate = (n, ok, yes, refused) => {
    if (!open) return set(n, 'idle', 'Never reached.');
    if (off[n - 1]) return set(n, 'cutout', 'Switched off, so everything passes.');
    if (ok) return set(n, 'pass', yes);
    open = false; set(n, 'stop', refused);
  };
  if (!q) { open = false; set(1, 'idle', 'Nothing to check yet.') }
  else gate(1, r.ok, 'Lets it through. One read, of tables it knows, with functions that only calculate.', `Refused. “${r.say}”`);
  gate(2, known ? known[0] : r.ok, known ? known[1] : 'Opened as read-only, with a time limit.', known ? `Refused. “${known[1]}”` : 'Opened as read-only, so Postgres refuses a write here.');
  gate(3, known ? known[2] : r.ok, known ? known[3] : 'Decides which tables it may read. This page has no database, so it stops here.', known ? `Refused. “${known[3]}”` : 'A login that may only read is refused here, whatever the query says.');
}
box.addEventListener('input', run);
document.querySelector('.tries').addEventListener('click', e => { const b = e.target.closest('button'); if (b) { box.value = b.dataset.q; run() } });
cuts.forEach((b, i) => b.addEventListener('click', () => { off[i] = !off[i]; b.setAttribute('aria-pressed', off[i]); b.textContent = off[i] ? 'Switch it on again' : 'Switch this one off'; run() }));
run();
