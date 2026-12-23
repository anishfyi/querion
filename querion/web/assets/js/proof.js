// Where a number comes from. Every figure in an answer becomes a button that opens its query,
// with the value marked in the rows it was read from.
import { h, icon } from './dom.js'
import { grid, pretty, unitsOf } from './table.js'
import { block } from './words.js'

const SCALE = { k: 1e3, thousand: 1e3, m: 1e6, mn: 1e6, million: 1e6, b: 1e9, bn: 1e9, billion: 1e9, lakh: 1e5, lakhs: 1e5, l: 1e5, cr: 1e7, crore: 1e7, crores: 1e7 }
const FIGURE = /(?<![\w.,/:-])([-\u2212+]?)((?:Rs\.?|INR|USD|EUR|GBP|[₹$€£¥])\s?)?([-\u2212]?)(\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)(\s?(?:thousand|lakhs?|million|crores?|billion|mn|bn|cr|[kKmMbBL])(?![A-Za-z]))?(\s?(?:%|percent\b|per cent\b))?(?![\w]|[.,:/-]\d)/g
const MONTH = /^\s*(?:st|nd|rd|th)?\s*(?:to\s+\d+\s+)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)/i
const MONTH_BEFORE = /(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*$/i

export function figures(text) {
  const out = []
  for (const m of text.matchAll(FIGURE)) {
    const [whole, sign, money, sign2, digits, scale, percent] = m, value = Number(digits.replaceAll(',', '')) * (scale ? SCALE[scale.trim().toLowerCase()] : 1)
    const bare = !money && !scale && !percent && !digits.includes('.')
    if (bare && (value <= 12 || (value >= 1900 && value < 2100 && !digits.includes(',')))) continue
    if (bare && (MONTH.test(text.slice(m.index + whole.length)) || MONTH_BEFORE.test(text.slice(0, m.index)))) continue
    const places = (digits.split('.')[1] || '').length, step = 10 ** -places * (scale ? SCALE[scale.trim().toLowerCase()] : 1)
    out.push({ text: whole, start: m.index, value: /[-\u2212]/.test(sign + sign2) ? -value : value, step, percent: Boolean(percent) })
  }
  return out
}

/** Finds a figure in the results: as a value, or as a total, an average, a difference, a share or a change. */
export function trace(figure, tables) {
  const near = (v) => v !== null && Number.isFinite(v) && Math.abs(Math.abs(v) - Math.abs(figure.value)) <= figure.step * 0.51 + Math.abs(figure.value) * 1e-9
  const columns = tables.flatMap((t, table) => t.columns.map((name, column) => ({ table, column, name: pretty(name), values: t.kinds?.[column] === 'number' ? t.rows.map((r) => (r[column] === null ? null : Number(r[column]))) : null }))).filter((c) => c.values)
  for (const c of columns) {
    const row = c.values.findIndex((v) => near(v) || (figure.percent && v !== null && near(v * 100)))
    if (row >= 0) return { ...c, row, how: `is the ${c.name.toLowerCase()} in row ${row + 1} of the result` }
  }
  for (const c of columns) {
    const all = c.values.filter((v) => v !== null)
    if (all.length < 2) continue
    const sum = all.reduce((a, b) => a + b, 0)
    if (near(sum)) return { ...c, row: -1, how: `is the total of ${c.name.toLowerCase()} over ${all.length} rows` }
    if (near(sum / all.length)) return { ...c, row: -1, how: `is the average of ${c.name.toLowerCase()} over ${all.length} rows` }
    if (all.length <= 60) {
      for (let i = 0; i < c.values.length; i++) for (let k = 0; k < c.values.length; k++) {
        const a = c.values[i], b = c.values[k]
        if (i === k || a === null || b === null) continue
        if (!figure.percent && k < i && near(a - b)) return { ...c, row: i, how: `is the difference between rows ${k + 1} and ${i + 1} of the result` }
        if (figure.percent && b && near((a / b - 1) * 100)) return { ...c, row: i, how: `is the change from row ${k + 1} to row ${i + 1} of the result` }
      }
      if (figure.percent && sum) { const i = c.values.findIndex((v) => v !== null && near((v / sum) * 100)); if (i >= 0) return { ...c, row: i, how: `is row ${i + 1} as a share of the total` } }
    }
  }
  if (tables.some((t) => near(t.count ?? t.rows.length))) return { table: tables.findIndex((t) => near(t.count ?? t.rows.length)), column: -1, row: -2, how: 'is the number of rows in the result' }
  return null
}

/** Makes the figures in a finished answer clickable. */
export function link(root, answer) {
  if (!answer.queries?.length) return
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, { acceptNode: (n) => (n.parentElement.closest('code, pre, a, button, h3, h4') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT) })
  const nodes = []
  while (walk.nextNode()) nodes.push(walk.currentNode)
  for (const node of nodes) {
    const found = figures(node.data)
    if (!found.length) continue
    const parts = []
    let at = 0
    for (const f of found) {
      parts.push(node.data.slice(at, f.start), h('button', { class: 'figure', 'aria-label': `${f.text}. Show where it comes from`, onclick: (e) => open(answer, f, e.currentTarget) }, f.text))
      at = f.start + f.text.length
    }
    node.replaceWith(...parts.filter(Boolean), node.data.slice(at))
  }
}

let from = null

/** The sheet with the work behind an answer. Beside the text on a large screen, over it on a phone. */
export function open(answer, figure = null, button = null) {
  close(false)
  from = button || document.activeElement
  from?.classList?.add('lit')
  const tables = answer.tables || [], found = figure && trace(figure, tables), first = found ? tables[found.table] : null
  const ofQuery = (q) => tables.find((t) => t.id && t.id === q.table) || tables.find((t) => t.query && t.query === q.text)
  const queries = [...(answer.queries || [])]
  if (first) queries.sort((a, b) => (ofQuery(b) === first) - (ofQuery(a) === first))
  const sheet = h('aside', { class: 'sheet', id: 'proof', 'aria-label': 'How this was found', tabindex: -1, onkeydown: (e) => { if (e.key === 'Escape') { e.stopPropagation(); close() } } },
    h('div', { class: 'sheet-head' }, h('h2', {}, 'How this was found'), h('button', { class: 'square', 'aria-label': 'Close', onclick: () => close() }, icon('close'))),
    h('div', { class: 'sheet-body' },
      figure && h('p', { class: 'sheet-lead' }, h('strong', {}, figure.text), ` ${found ? found.how : 'was worked out from the results below'}.`),
      queries.map((q, i) => {
        const table = ofQuery(q)
        return h('section', { class: 'step' },
          h('p', { class: 'step-head' }, h('strong', {}, q.source || 'Workbench'), h('span', {}, `${(q.rows ?? table?.count ?? 0).toLocaleString('en')} ${q.rows === 1 ? 'row' : 'rows'}${q.seconds ? ` in ${time(q.seconds)}` : ''}`)),
          block(q.text, 'sql'),
          table && grid(table, { few: 6, tools: false, units: unitsOf(table, answer.charts), name: `Result of query ${i + 1}`, mark: found && table === first ? found : null }))
      }),
      answer.notes?.length > 0 && h('section', { class: 'step' }, h('p', { class: 'step-head' }, h('strong', {}, 'Checks')), h('ul', { class: 'notes' }, answer.notes.map((n) => h('li', {}, n)))),
      h('p', { class: 'faint' }, 'Querion only reads. These are the exact queries that ran.')))
  document.getElementById('app').append(sheet)
  document.body.classList.add('with-sheet')
  sheet.focus()
}

export function close(back = true) {
  const sheet = document.getElementById('proof')
  document.querySelectorAll('.figure.lit, .plain.lit').forEach((b) => b.classList.remove('lit'))
  if (!sheet) return
  sheet.remove()
  document.body.classList.remove('with-sheet')
  if (back) from?.focus?.()
}

export const time = (s) => (s < 0.995 ? `${Math.max(1, Math.round(s * 1000))} ms` : `${s < 9.95 ? s.toFixed(1) : Math.round(s)} s`)

