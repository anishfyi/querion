// Shared by every page: the theme, the menu, copy buttons, tabs and the search. The pages read and work without it.
const root = document.documentElement;
const dark = () => root.dataset.theme ? root.dataset.theme === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;
for (const b of document.querySelectorAll('.theme')) {
  const say = () => b.setAttribute('aria-label', dark() ? 'Use the light theme' : 'Use the dark theme');
  say();
  b.addEventListener('click', () => {
    root.dataset.theme = dark() ? 'light' : 'dark';
    try { localStorage.setItem('theme', root.dataset.theme) } catch {}
    say(); dispatchEvent(new Event('themechange'));
  });
}

const menu = document.querySelector('.menu');
document.querySelector('.open').addEventListener('click', () => menu.showModal());
menu.addEventListener('click', e => { if (e.target.closest('.shut') || e.target.closest('a[href]')) menu.close() });

async function copy(text, label, fallback) {
  try { await navigator.clipboard.writeText(text); label.textContent = 'Copied' }
  catch { label.textContent = 'Press Ctrl+C'; getSelection().selectAllChildren(fallback) }
  setTimeout(() => { label.textContent = 'Copy' }, 1800);
}
for (const b of document.querySelectorAll('.copy')) b.addEventListener('click', () => copy(b.querySelector('code').textContent, b.querySelector('span'), b.querySelector('code')));
for (const b of document.querySelectorAll('.take')) b.addEventListener('click', () => { const code = b.parentElement.querySelector('code'); copy(code.textContent, b.querySelector('span'), code) });

for (const list of document.querySelectorAll('[role=tablist]')) {
  const tabs = [...list.querySelectorAll('[role=tab]')];
  const pick = (t, focus) => {
    for (const x of tabs) {
      const on = x === t;
      x.setAttribute('aria-selected', on); x.tabIndex = on ? 0 : -1;
      const id = x.getAttribute('aria-controls'), panel = tabs.some(y => y !== x && y.getAttribute('aria-controls') === id) ? null : document.getElementById(id);
      if (panel) panel.hidden = !on;
    }
    if (focus) t.focus();
    if (list.scrollWidth > list.clientWidth) list.scrollTo({left: t.offsetLeft - list.offsetLeft - 20, behavior: 'smooth'});
    t.dispatchEvent(new CustomEvent('pick', {bubbles: true}));
  };
  list.addEventListener('click', e => { const t = e.target.closest('[role=tab]'); if (t) pick(t) });
  list.addEventListener('keydown', e => {
    const step = {ArrowRight: 1, ArrowLeft: -1, ...(list.getAttribute('aria-orientation') === 'vertical' && {ArrowDown: 1, ArrowUp: -1})}[e.key];
    const to = step ? tabs[(tabs.indexOf(document.activeElement) + step + tabs.length) % tabs.length] : e.key === 'Home' ? tabs[0] : e.key === 'End' ? tabs.at(-1) : null;
    if (to) { e.preventDefault(); pick(to, true) }
  });
}

// The search: the whole text is one file, fetched when somebody starts to look for something. After that it works offline.
let parts;
const load = async () => parts ??= (await import('/assets/js/index.js')).default.map(p => ({...p, title: `${p.p} ${p.h}`.toLowerCase(), text: p.t.toLowerCase()}));
const clean = s => s.toLowerCase().split(/[^\p{L}\p{N}_.-]+/u).filter(Boolean);
function look(query) {
  const words = clean(query); if (!words.length) return [];
  return parts.map(p => {
    let score = 0;
    for (const w of words) {
      const at = p.title.indexOf(w), start = at >= 0 && (at === 0 || p.title[at - 1] === ' '), n = p.text.split(w).length - 1;
      if (at < 0 && !n) return null;
      score += (start ? 12 : at >= 0 ? 6 : 0) + (p.h ? 0 : at >= 0 ? 3 : 0) + Math.min(4, n);
    }
    return {p, score};
  }).filter(Boolean).sort((a, b) => b.score - a.score).slice(0, 9).map(x => x.p);
}
function marked(text, words) {
  const out = document.createDocumentFragment(), re = new RegExp(`(${words.map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'giu');
  for (const [i, bit] of text.split(re).entries()) { if (i % 2) { const m = document.createElement('mark'); m.textContent = bit; out.append(m) } else out.append(bit) }
  return out;
}
for (const seek of document.querySelectorAll('.seek')) {
  const box = seek.querySelector('input'), list = seek.querySelector('.found'), status = seek.querySelector('[role=status]'); let at = -1;
  const shut = () => { list.hidden = true; box.setAttribute('aria-expanded', 'false'); box.removeAttribute('aria-activedescendant'); at = -1 };
  const go = k => {
    const all = [...list.querySelectorAll('a')]; if (!all.length) return; at = (k + all.length) % all.length;
    all.forEach((a, i) => a.setAttribute('aria-selected', i === at)); all[at].scrollIntoView({block: 'nearest'}); box.setAttribute('aria-activedescendant', all[at].id);
  };
  const show = async () => {
    const q = box.value.trim(); if (!q) return shut();
    await load(); if (q !== box.value.trim()) return;
    const words = clean(q), found = look(q);
    list.replaceChildren(...found.map((p, i) => {
      const a = document.createElement('a'), b = document.createElement('b'), t = document.createElement('i'), k = Math.max(0, p.text.search(new RegExp(words.map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|'), 'u')) - 50);
      a.href = p.u; a.id = `${list.id}-${i}`; a.setAttribute('role', 'option'); a.setAttribute('aria-selected', 'false'); a.tabIndex = -1;
      b.append(marked(p.h || p.p, words)); if (p.h) { const s = document.createElement('span'); s.textContent = ` in ${p.p}`; b.append(s) }
      t.append(marked((k ? '… ' : '') + p.t.slice(k, k + 150), words)); a.append(b, t); return a;
    }));
    if (!found.length) { const p = document.createElement('p'); p.textContent = `Nothing here mentions “${q}”.`; list.append(p) }
    status.textContent = found.length ? `${found.length} results` : 'No results';
    list.hidden = false; box.setAttribute('aria-expanded', 'true'); at = -1; if (found.length) go(0);
  };
  box.addEventListener('focus', load, {once: true}); box.addEventListener('input', show);
  box.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown') { e.preventDefault(); list.hidden ? show() : go(at + 1) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); go(at - 1) }
    else if (e.key === 'Enter') { const a = list.querySelectorAll('a')[at]; if (a) { e.preventDefault(); a.click() } }
    else if (e.key === 'Escape' && !list.hidden) { e.preventDefault(); e.stopPropagation(); shut() }
  });
  document.addEventListener('pointerdown', e => { if (!seek.contains(e.target)) shut() });
  seek.addEventListener('focusout', e => { if (!seek.contains(e.relatedTarget)) shut() });
}
addEventListener('keydown', e => {
  if (e.key !== '/' || e.metaKey || e.ctrlKey || /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName)) return;
  const box = [...document.querySelectorAll('.seek input')].find(b => b.offsetParent); if (box) { e.preventDefault(); box.focus() }
});
