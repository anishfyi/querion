import { check } from './guard.js';
const el = id => document.getElementById(id), data = JSON.parse(el('runs').textContent), chart = document.querySelector('.chart'), bars = [...chart.children];

// Five recorded questions. The bars are the real values, drawn from zero, and they move from one answer to the next.
function lay(rows, unit) {
  const top = Math.max(...rows.map(r => r[1])), n = rows.length;
  chart.classList.toggle('few', n < 3);
  bars.forEach((b, i) => {
    const r = rows[i]; b.style.setProperty('--x', r ? i / n : 1); b.style.setProperty('--w', r ? 1 / n : 0); b.style.setProperty('--v', r ? r[1] / top : 0); b.classList.toggle('off', !r);
    if (r) { b.querySelector('b').textContent = unit + r[1].toLocaleString('en'); b.querySelector('span').textContent = r[0] }
  });
}
document.querySelector('.asks').addEventListener('pick', e => {
  const r = data[e.target.dataset.i]; el('say').textContent = r.say; el('how').textContent = r.how;
  if (r.rows) { lay(r.rows, r.unit); chart.setAttribute('aria-label', r.title) }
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

// Try to make it write. Querion's own check runs here; the database's replies were recorded from Postgres 16 with a read-only login.
const box = el('sql'), gate = n => el(`g${n}`);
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
  document.querySelectorAll('.tries button').forEach(b => b.setAttribute('aria-pressed', b.dataset.q === q));
  if (!r.ok) {
    set(1, q ? 'stop' : 'idle', ...why(r));
    if (q.includes("'set'")) gate(1).querySelector('p').append(' Here it’s only a name, so this one is too strict.');
    set(2, 'idle', 'Never reached.'); set(3, 'idle', 'Never reached.'); return;
  }
  set(1, 'pass', `Lets it through. It starts with ${q.split(/\s/)[0].toUpperCase()}, and has no write word in it.`);
  const s = said[q];
  if (s) { set(2, s[0], s[1]); set(3, s[2], s[3]) }
  else { set(2, 'pass', 'Opened as read-only, with a time limit, so Postgres refuses a write here.'); set(3, 'pass', 'Decides which tables it may read. This page has no database, so it stops here.') }
}
box.addEventListener('input', run);
document.querySelector('.tries').addEventListener('click', e => { const b = e.target.closest('button'); if (b) { box.value = b.dataset.q; run() } });
run();
