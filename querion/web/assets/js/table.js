// A table that sorts, copies and stays readable with many rows.
import { h, fill, icon, copy, say } from './dom.js'
import { cell } from './figures.js'

/** data: {columns, kinds, rows, count, truncated}. few: rows shown before "Show all". */
export function grid(data, { few = 10, unit = '', units = {}, name = 'Table', download = '', mark = null, tools = true } = {}) {
  let sorted = -1, up = true, all = false
  const kinds = data.columns.map((_, i) => data.kinds?.[i] || 'other')
  const order = data.rows.map((_, i) => i)
  const right = (i) => kinds[i] === 'number'
  // A column with amounts such as 12.5 and 7.25 shows two places in every row, so that the points stand in line.
  const places = data.columns.map((_, i) => (right(i) ? Math.max(0, ...data.rows.map((r) => (typeof r[i] === 'number' && Math.abs(r[i]) >= 1 ? (String(r[i]).split('.')[1] || '').length : 0))) : 0))
  // Exact amounts come as text, such as 560000.00. When the whole column has only zeros there, they say nothing.
  const whole = data.columns.map((_, i) => right(i) && data.rows.every((r) => typeof r[i] !== 'string' || /^-?\d+(\.0+)?$/.test(r[i])))
  const text = (v, i) => cell(whole[i] && typeof v === 'string' ? v.replace(/\.0+$/, '') : v, kinds[i], units[data.columns[i]] ?? (i ? unit : ''), places[i] ? 2 : 0)
  const body = h('tbody'), heads = data.columns.map((column, i) => h('th', { scope: 'col', class: right(i) ? 'right' : '', 'aria-sort': 'none' },
    h('button', { onclick: () => sort(i) }, h('span', {}, pretty(column) || '\u00a0'), h('i', { class: 'arrow', 'aria-hidden': 'true' }))))
  const more = h('button', { class: 'plain small', onclick: () => { all = !all; draw(); say(all ? `All ${order.length} rows are shown` : `${few} rows are shown`) } })
  const table = h('table', {}, h('thead', {}, h('tr', {}, heads)), body)
  const scroll = h('div', { class: 'table-scroll', tabindex: 0, role: 'region', 'aria-label': `${name}, ${data.rows.length} rows` }, table)

  function sort(i) {
    if (sorted === i && !up) { sorted = -1; up = true } else if (sorted === i) up = false
    else { sorted = i; up = !right(i) }                     // numbers start with the largest, names with A
    order.sort((a, b) => a - b)
    if (sorted >= 0) order.sort((a, b) => (up ? 1 : -1) * compare(data.rows[a][i], data.rows[b][i], right(i)) || a - b)
    heads.forEach((th, k) => th.setAttribute('aria-sort', k === sorted ? (up ? 'ascending' : 'descending') : 'none'))
    draw()
    say(sorted < 0 ? 'Back in the first order' : `Sorted by ${pretty(data.columns[i])}, ${up ? 'lowest' : 'highest'} first`)
  }

  function draw() {
    const shown = all || order.length <= few + 3 ? order : order.slice(0, few)
    // A marked row must be seen, even when it stands far down.
    const rows = mark && !shown.includes(mark.row) && mark.row < data.rows.length ? [...shown, mark.row] : shown
    fill(body, rows.map((r) => h('tr', {}, data.rows[r].map((v, i) => {
      const words = v === null || v === undefined ? h('span', { class: 'none' }, 'none') : text(v, i)
      const hit = mark && mark.column === i && (mark.row === r || mark.row === -1)
      return h(i === 0 && !right(0) ? 'th' : 'td', { scope: i === 0 && !right(0) ? 'row' : null, class: `${right(i) ? 'right' : ''}${hit ? ' hit' : ''}` }, words)
    }))))
    more.hidden = order.length <= few + 3
    more.textContent = all ? 'Show fewer rows' : `Show all ${order.length.toLocaleString('en')} rows`
  }
  draw()

  const cutOff = data.truncated || data.count > data.rows.length
  return h('div', { class: 'grid' }, scroll,
    (tools || cutOff || order.length > few + 3) && h('div', { class: 'grid-foot' }, more, cutOff && h('span', { class: 'faint' }, `Only the first ${data.rows.length.toLocaleString('en')} rows were read`),
      tools && h('span', { class: 'grid-tools' }, h('button', { class: 'plain small', onclick: () => copy(asText(), 'Table copied. Paste it into a spreadsheet.') }, icon('copy', 14), 'Copy'),
        download && h('a', { class: 'plain small', href: download, download: '' }, icon('down', 14), 'CSV'))))

  function asText() {
    const clean = (v) => (v === null || v === undefined ? '' : String(v).replace(/[\t\r\n]+/g, ' '))
    // Text that a spreadsheet would run as a formula gets an apostrophe.
    const safe = (v, i) => (kinds[i] !== 'number' && /^[=+\-@]/.test(clean(v)) ? `'${clean(v)}` : clean(v))
    return [data.columns.join('\t'), ...order.map((r) => data.rows[r].map(safe).join('\t'))].join('\n')
  }
}

const words = new Intl.Collator('en', { numeric: true, sensitivity: 'base' })
function compare(a, b, number) {
  const none = (v) => v === null || v === undefined || v === ''
  if (none(a) || none(b)) return none(a) - none(b)
  return number ? Number(a) - Number(b) : words.compare(String(a), String(b))
}

/** The units that the charts of an answer give to the columns of a table. */
export function unitsOf(table, charts) {
  const out = {}
  for (const c of charts || []) {
    if (!c.unit || c.table !== table.id) continue
    for (const s of c.series) {
      const i = table.columns.findIndex((_, k) => table.kinds?.[k] === 'number' && s.values.length === table.rows.length && s.values.every((v, r) => v === table.rows[r][k]))
      if (i >= 0) out[table.columns[i]] = c.unit
    }
  }
  return out
}

/** order_count reads better as "Order count". */
export function pretty(column) {
  if (!/^[a-z0-9]+(_[a-z0-9]+)*$/.test(column)) return column
  const out = column.replaceAll('_', ' ')
  return out[0].toUpperCase() + out.slice(1)
}
