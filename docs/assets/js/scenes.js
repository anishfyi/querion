// The scenes on the home page: the call, the eight bars that become other things, the helpers, and the learned word.
const el = id => document.getElementById(id), weeks = JSON.parse(el('weeks').textContent), facts = JSON.parse(el('facts').textContent), top = Math.max(...weeks.map(w => w[1]));
const make = (tag, cls, html = '') => { const e = document.createElement(tag); e.className = cls; e.innerHTML = html; return e };
const once = (node, then, at = .3) => new IntersectionObserver((e, o) => { if (e.some(x => x.isIntersecting)) { o.disconnect(); then() } }, {threshold: at}).observe(node);
const still = matchMedia('(prefers-reduced-motion: reduce)');
const money = v => '₹' + Math.round(v).toLocaleString('en'), tall = t => t.replace('₹', '<span class="cur">₹</span>');

// The call. Three things to say; the picture on the phone changes with each.
const phone = document.querySelector('.phone');
if (phone) {
  const screen = phone.querySelector('.screen'), live = phone.querySelector('.live'), said = phone.querySelector('.said'), count = phone.querySelector('.count'), what = phone.querySelector('.what');
  let run = 0;
  weeks.forEach((_, i) => { const li = document.createElement('li'); li.style.setProperty('--i', i); live.append(li) });
  const bars = [...live.children], lay = (values, lit) => bars.forEach((b, i) => { const n = values.length; b.style.setProperty('--x', Math.min(i, n) / n); b.style.setProperty('--w', i < n ? 1 / n : 0); b.style.setProperty('--v', i < n ? values[i] / Math.max(...values) : 0); b.classList.toggle('lit', lit(i)) });
  const beats = [
    {v: facts.last, put: money, what: 'Net sales, 14 to 20 December', bars: [weeks.map(w => w[1]), i => i === 7]},
    {v: facts.share, put: v => Math.round(v) + '%', what: 'of online UPI payments failed, 17 to 20 November. Usually ' + facts.usual + '%', bars: [[facts.usual, facts.share], i => i === 1]},
    {},
  ];
  // Words light up as they are spoken. A person who prefers less motion gets the whole sentence at once.
  function play(i) {
    const b = beats[i], mine = ++run, words = facts.said[i].split(' '), t0 = performance.now(), fast = still.matches; screen.dataset.beat = i;
    said.replaceChildren(...words.map((w, k) => { const s = document.createElement('span'); s.textContent = w + (k < words.length - 1 ? ' ' : ''); if (fast) s.className = 'now'; return s }));
    if (b.bars) { what.textContent = b.what; lay(...b.bars) }
    const from = b.v ? b.v * .82 : 0;
    const step = t => {
      if (mine !== run) return; const s = (t - t0) / 1000, p = fast ? 1 : Math.min(1, s / 1.1);
      if (b.v) count.innerHTML = tall(b.put(from + (b.v - from) * (1 - (1 - p) ** 3)));
      if (!fast) [...said.children].forEach((w, k) => w.classList.toggle('now', s * 3.4 > k - .5));
      if (p < 1 || !fast && s * 3.4 < words.length) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }
  document.querySelector('.call .asks').addEventListener('pick', e => play(+e.target.id.slice(1)));
  // The mark, wound round the phone. Its eight rings are the eight weeks, the largest outside.
  const waves = document.querySelector('.waves'), a = 145 * Math.PI / 180, order = weeks.map(w => w[1]).sort((x, y) => y - x);
  waves.innerHTML = order.map((v, i) => {
    const t = (i + .5) / 8, r = 47 - 22 * t, x = 46 + 9 * t * Math.cos(a), y = 46 + 9 * t * Math.sin(a), s = 92 * Math.PI / 180, e = s + 282 * v / top * Math.PI / 180, at = k => `${(x + r * Math.cos(k)).toFixed(2)} ${(y + r * Math.sin(k)).toFixed(2)}`;
    return `<path d="M${at(s)}A${r.toFixed(2)} ${r.toFixed(2)} 0 ${e - s > Math.PI ? 1 : 0} 1 ${at(e)}" pathLength="1" style="--l:1" stroke-width="1.35"/>`;
  }).join('') + '<circle cx="85.500" cy="85.500" r="9"/>';
  waves.classList.add('wait'); play(0);
  once(document.querySelector('.stage'), () => { waves.classList.remove('wait'); play(0) }, .35);
}

// Eight bars, five things. Places are in hundredths of the sheet. A narrow sheet has places of its own.
const proof = el('proof'), paper = proof.querySelector('.paper'), n = weeks.length, share = weeks.map(w => w[1] / top);
const million = v => (v / 1e6).toFixed(1), last4 = weeks.slice(-4).map(w => w[1]), total = weeks.reduce((a, w) => a + w[1], 0);
const bars = weeks.map(([name, v], i) => {
  const k = make('i', 'k'), num = make('b', 'n', `<span class="full">${money(v)}</span><span class="less">${million(v)}M</span>`), day = make('span', 'd', name);
  for (const e of [k, num, day]) { e.style.setProperty('--i', i); paper.append(e) } return [k, num, day];
});
const put = (e, x, y, w, h) => { e.style.setProperty('--x', x); e.style.setProperty('--y', y); if (w !== undefined) { e.style.setProperty('--w', Math.max(.01, w)); e.style.setProperty('--h', Math.max(.01, h)) } };
const at = (x, y, w, h) => `left:${x}%;top:${y}%;width:${w}%;height:${h}%`, spot = (x, y, w) => `left:${x}%;top:${y}%${w ? `;width:${w}%` : ''}`;
const sheet = (...a) => `<div class="sheet" style="${at(...a)}"></div>`, line = (x, y, w, h, faint = 1) => `<i class="cell" style="${at(x, y, w, h)};opacity:${faint}"></i>`;
const said = `The last four weeks: ₹${million(Math.min(...last4))} to ₹${million(Math.max(...last4))} million.`, headline = 'Back to a steady week after Diwali';
const columns = (x, y, w, h, gap) => i => { const s = w / n; return [[x + i * s, y + h * (1 - share[i]), s - gap, h * share[i]], [x + i * s, y + h * (1 - share[i]) - 5.6], [x + i * s, y + h + 1.6]] };
const table = (x, w, one, two, three, wide) => ({at: i => [[three, 24.2 + i * 7.6, wide * share[i], 5.2], [two, 24.2 + i * 7.6], [one, 24.2 + i * 7.6]],
  more: sheet(x, 0, w, 100) + `<p style="${spot(x + 2.5, 3.5)}">B10</p><pre style="${spot(one + 4, 3.5)};margin:0">=SUM(B2:B9)</pre>`
    + [['Week', one, 14.5], ['Net sales', two, 14.5], ['Beside the best week', three, 14.5], ['Total', one, 87.5], [`<span class="full">${money(total)}</span><span class="less">${million(total)}M</span>`, two, 87.5]].map(([t, a, b]) => `<b style="${spot(a, b)}">${t}</b>`).join('')
    + [11, 21.5, 85].map(y => line(x, y, w, .3)).join('') + [30.3, 37.9, 45.5, 53.1, 60.7, 68.3, 75.9].map(y => line(x, y, w, .3, .16)).join('') + [one, two, three].map(a => line(a - 1.5, 11, .12, 89, .3)).join('')});
const measure = `measure 'Net sales' =
  CALCULATE(
    SUMX(orders, orders[subtotal]
      - orders[discount]),
    orders[status] &lt;&gt; "cancelled",
    orders[is_test] = FALSE())
  formatString: ₹#,0`;
const tiles = (x, y) => facts.tiles.map(([a, b], i) => `<p style="${spot(x[i], y)}">${a}</p><h3 class="tile" style="${spot(x[i], y + 5)}">${tall(b)}</h3>`).join('');
const forms = [
  {say: 'A picture that goes straight into the chat.', name: 'a chart', wide: {at: columns(0, 9, 100, 82, .7), more: ''}, thin: {at: columns(0, 9, 100, 82, .9), more: ''}},
  {say: 'PowerPoint with real charts. Click one, and you can change its numbers.', name: 'slides',
    wide: {at: columns(46, 27, 38, 52, .5), more: sheet(20, 0, 72, 88) + sheet(17, 3.5, 72, 88) + sheet(14, 7, 72, 88) + `<h3 style="${spot(18, 15, 25)}">${headline}</h3><p style="${spot(18, 64, 22)}">${said}</p><p style="${spot(46, 15)}">Net sales by week, ₹</p>`},
    thin: {at: columns(5, 43, 82, 40, .9), more: sheet(8, 0, 92, 90) + sheet(4, 3, 92, 90) + sheet(0, 6, 92, 90) + `<h3 style="${spot(5, 11, 82)}">${headline}</h3><p style="${spot(5, 28)}">Net sales by week, ₹</p>`}},
  {say: 'Excel with formulas that still add up. The queries stand on a sheet of their own.', name: 'a spreadsheet', wide: table(5, 90, 11, 32, 53, 38), thin: table(0, 100, 7, 29, 52, 44)},
  {say: 'A Power BI project with your metrics as measures. Checked against the schemas from Microsoft, not yet opened in Power BI Desktop.', name: 'a Power BI report',
    wide: {at: i => [[17, 20 + i * 8.7, 40 * share[i], 6.2], [-60, -60], [8, 21 + i * 8.7]], more: sheet(5, 0, 90, 100) + `<b style="${spot(8, 6)}">Net sales by week</b>` + line(62, 0, .12, 100) + `<b style="${spot(65, 6)}">Measures</b><pre class="tmdl" style="${spot(65, 16)};margin:0">${measure}</pre>`},
    thin: {at: i => [[19, 11.5 + i * 5.3, 76 * share[i], 3.8], [-90, -60], [5, 11.6 + i * 5.3]], more: sheet(0, 0, 100, 100) + `<b style="${spot(5, 4)}">Net sales by week</b>` + line(0, 57, 100, .25) + `<b style="${spot(5, 60)}">Measures</b><pre class="tmdl" style="${spot(5, 66)};margin:0">${measure}</pre>`}},
  {say: 'A page on your own address. It reads the data again each time you open it.', name: 'a live page',
    wide: {at: columns(9, 47, 82, 41, .7), more: sheet(5, 0, 90, 100) + `<h3 style="${spot(9, 7)}">The week</h3>` + tiles([9, 37, 65], 23)},
    thin: {at: columns(5, 46, 90, 43, .9), more: sheet(0, 0, 100, 100) + `<h3 style="${spot(5, 6)}">The week</h3>` + tiles([5, 46, 67], 22)}},
];
let sheets, thin, shown = 0;
function form(k) {
  shown = k; const f = forms[k], {at} = f[thin ? 'thin' : 'wide']; proof.dataset.form = k; el('made').textContent = f.say; proof.setAttribute('aria-label', `The eight weeks, made into ${f.name}`);
  sheets.forEach((s, i) => s.classList.toggle('on', i === k));
  bars.forEach(([k2, num, day], i) => { const [a, b, c] = at(i); put(k2, ...a); put(num, ...b); put(day, ...c) });
}
function lay() {
  const now = proof.clientWidth < 820; if (now === thin) return; thin = now; proof.classList.toggle('thin', now); sheets?.forEach(s => s.remove());
  sheets = forms.map(f => { const e = make('div', 'f', f[now ? 'thin' : 'wide'].more); paper.prepend(e); return e }); form(shown);
}
lay(); new ResizeObserver(lay).observe(proof);
document.querySelector('.make .tabs').addEventListener('pick', e => form(+e.target.id.slice(1)));

// The helpers: one line from the question to each of them.
const loom = document.querySelector('.loom'), svg = loom.querySelector('svg'), items = [...loom.querySelectorAll('li')];
function join() {
  const o = loom.getBoundingClientRect(), q = loom.querySelector('.q').getBoundingClientRect(); svg.setAttribute('viewBox', `0 0 ${o.width} ${o.height}`);
  const x1 = q.right - o.left + 18, y1 = q.top - o.top + q.height / 2, end = items[0].getBoundingClientRect().left - o.left, mid = x1 + (end - x1) * .42;
  svg.innerHTML = [...items].reverse().map(li => { const b = li.getBoundingClientRect(), y = b.bottom - o.top - (li.className === 'hit' ? 2.5 : 1); return `<path class="${li.className === 'hit' ? 'on' : ''}" d="M${x1} ${y1}H${mid}V${y}H${end}"/>` }).join('');
}
document.fonts.ready.then(join); new ResizeObserver(join).observe(loom);
loom.classList.add('wait'); once(loom, () => loom.classList.remove('wait'));

const pair = document.querySelector('.pair');
pair.classList.add('wait'); once(pair, () => pair.classList.remove('wait'), .45);

// A word learned: the file changes, and so does the number.
const yes = document.querySelector('.yes'), learn = document.querySelector('.learn'), out = learn.querySelector('b[data-on]');
yes.addEventListener('click', () => {
  const on = learn.classList.toggle('set'); yes.setAttribute('aria-pressed', on); yes.textContent = on ? 'Saved. Undo it' : 'Yes, save it'; out.innerHTML = tall(on ? out.dataset.on : out.dataset.off);
});

// Test results, once there are real ones.
const tests = document.querySelector('[data-results]');
fetch('/assets/data/results.json').then(r => r.json()).then(d => {
  if (d.ready !== true) return;
  tests.querySelector('[data-r=about]').textContent = d.about;
  tests.querySelector('[data-r=figures]').replaceChildren(...d.figures.map(f => { const w = document.createElement('div'), a = document.createElement('dt'), b = document.createElement('dd'); a.textContent = f.value; b.textContent = f.label; w.append(a, b); return w }));
  tests.hidden = false;
}).catch(() => {});
