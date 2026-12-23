// A small copy of Querion's own check (querion/guard/sql.py), for the home page. The real one parses the whole
// query with sqlglot. This one reads it word by word, knows texts from names, and gives the same messages.
import calculates from './functions.js';
const tables = new Set(['orders', 'order_items', 'products', 'customers', 'tickets']);
const clause = new Set('where group order having limit offset union intersect except fetch window for on using join left right full inner cross natural lateral as into'.split(' '));
const notCalls = new Set(('select from where and or not in exists any all some values as on using over filter within group by having union intersect except join lateral case when then else end between like '
  + 'ilike is null distinct limit offset partition order rows range with recursive materialized returning set numeric decimal varchar char time timestamp timestamptz interval bit').split(' '));
const no = say => ({ok: false, say});

function words(sql) {
  const out = [], n = sql.length; let i = 0;
  const until = (end, from) => { const k = sql.indexOf(end, from); return k < 0 ? n : k + end.length };
  while (i < n) {
    const c = sql[i], two = sql.slice(i, i + 2);
    if (/\s/.test(c)) i++;
    else if (two === '--') i = until('\n', i);
    else if (two === '/*') { let deep = 1; i += 2; while (i < n && deep) { if (sql.startsWith('/*', i)) { deep++; i += 2 } else if (sql.startsWith('*/', i)) { deep--; i += 2 } else i++ } }
    else if (c === "'") { let k = i + 1; while (k < n && !(sql[k] === "'" && sql[k + 1] !== "'")) k += sql[k] === "'" ? 2 : 1; out.push({t: 'text'}); i = k + 1 }
    else if (c === '"') { const k = until('"', i + 1); out.push({t: 'name', v: sql.slice(i + 1, k - 1)}); i = k }
    else if (c === '$' && /^\$\w*\$/.test(sql.slice(i))) { const tag = sql.slice(i).match(/^\$\w*\$/)[0]; out.push({t: 'text'}); i = until(tag, i + tag.length) }
    else if (/[\p{L}_]/u.test(c)) { const m = sql.slice(i).match(/^[\p{L}\p{N}_$]+/u)[0]; out.push({t: 'word', v: m.toLowerCase()}); i += m.length }
    else if (/\d/.test(c)) { const m = sql.slice(i).match(/^[\d.]+(e[+-]?\d+)?/i)[0]; out.push({t: 'number'}); i += m.length }
    else { out.push({t: 'sign', v: c}); i++ }
  }
  return out;
}

export function check(sql) {
  const parts = [[]];
  for (const w of words(sql || '')) if (w.t === 'sign' && w.v === ';') parts.push([]); else parts.at(-1).push(w);
  const found = parts.filter(p => p.length);
  if (!found.length) return no('There is no query here.');
  if (found.length > 1) return no('Send one query at a time.');
  const q = found[0], is = (k, v) => q[k]?.t === 'word' && q[k].v === v, sign = (k, v) => q[k]?.t === 'sign' && q[k].v === v;
  let first = 0; while (sign(first, '(')) first++;
  if (!is(first, 'select') && !is(first, 'with')) return no('Only a SELECT is allowed. Querion never changes data.');
  const made = new Set(); for (let k = 0; k < q.length; k++) if (is(k + 1, 'as') && q[k].v && (sign(k + 2, '(') || is(k + 2, 'materialized') || is(k + 2, 'not')) && (is(k - 1, 'with') || is(k - 1, 'recursive') || sign(k - 1, ','))) made.add(q[k].v.toLowerCase());
  const deep = [{}];
  for (let k = 0; k < q.length; k++) {
    const w = q[k], here = deep.at(-1);
    if (sign(k, '(')) { here.next = false; deep.push({call: q[k - 1]?.t === 'word' && !notCalls.has(q[k - 1].v)}); continue }
    if (sign(k, ')')) { if (deep.length > 1) deep.pop(); continue }
    if (w.t === 'word') {
      if (['insert', 'update', 'delete', 'merge'].includes(w.v) && sign(k - 1, '(') && !here.call) return no(`Only reading is allowed here, and this query uses ${w.v.toUpperCase()}.`);
      if (w.v === 'select') here.select = true;
      if (w.v === 'into' && here.select) return no('Only reading is allowed here, and this query uses INTO.');
      if (w.v === 'for' && here.select && (is(k + 1, 'update') || is(k + 1, 'share') || is(k + 1, 'no') || is(k + 1, 'key'))) return no('Only reading is allowed here, and this query uses a row lock.');
      if (sign(k + 1, '(') && !notCalls.has(w.v) && !calculates.has(w.v) && !tables.has(w.v) && !made.has(w.v)) {
        return no(`The function ${w.v} isn't on the list of functions that only calculate.`);
      }
      if (clause.has(w.v)) here.from = w.v === 'join' && here.select;
      if (w.v === 'from' && here.select && !is(k - 1, 'distinct')) { here.from = true; here.next = true; continue }
      if (w.v === 'join' && here.select) { here.next = true; continue }
    }
    if (sign(k, ',') && here.from && here.select) { here.next = true; continue }
    if (here.next && (w.t === 'word' || w.t === 'name') && w.v !== 'lateral' && w.v !== 'only') {
      here.next = false; let name = w.v.toLowerCase();
      while (sign(k + 1, '.')) { name = `${name}.${(q[k + 2]?.v || '').toLowerCase()}`; k += 2 }
      const last = name.replace(/^public\./, '');
      if (!sign(k + 1, '(') && !tables.has(last) && !made.has(name)) return no(`There is no table called ${name} here. Look at the list of tables first.`);
    } else here.next = false;
  }
  return {ok: true};
}
