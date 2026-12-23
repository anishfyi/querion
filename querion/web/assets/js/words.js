// Turns the Markdown of an answer into parts of the page. Nothing in it is ever read as HTML,
// links lead nowhere except to Querion itself, and pictures are left out.
import { h, copy, icon } from './dom.js'

export function prose(text) {
  const out = [], lines = String(text || '').replace(/\r\n?/g, '\n').split('\n')
  let i = 0
  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) { i++; continue }
    const fence = /^\s*(```|~~~)\s*(\w*)/.exec(line)
    if (fence) {
      const code = []
      for (i++; i < lines.length && !lines[i].trim().startsWith(fence[1]); i++) code.push(lines[i])
      i++
      out.push(block(code.join('\n'), fence[2]))
      continue
    }
    const head = /^(#{1,6})\s+(.*)$/.exec(line)
    if (head) { out.push(h('h3', head[1].length < 3 ? {} : { class: 'minor' }, inline(head[2].replace(/\s#+$/, '')))); i++; continue }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { out.push(h('hr')); i++; continue }
    if (line.includes('|') && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(lines[i + 1])) {
      const rows = [cells(line)]
      for (i += 2; i < lines.length && lines[i].includes('|') && lines[i].trim(); i++) rows.push(cells(lines[i]))
      out.push(plainTable(rows))
      continue
    }
    if (/^\s*>\s?/.test(line)) {
      const quote = []
      for (; i < lines.length && /^\s*>\s?/.test(lines[i]); i++) quote.push(lines[i].replace(/^\s*>\s?/, ''))
      out.push(h('blockquote', {}, prose(quote.join('\n'))))
      continue
    }
    if (ITEM.test(line)) { const [list, next] = items(lines, i); out.push(list); i = next; continue }
    const words = []
    for (; i < lines.length && lines[i].trim() && !/^\s*(```|~~~|#{1,6}\s|>)/.test(lines[i]) && !(words.length && ITEM.test(lines[i])); i++) words.push(lines[i].trim())
    out.push(h('p', {}, inline(words.join('\n'))))
  }
  return out
}

const ITEM = /^(\s*)([-*+]|\d{1,3}[.)])\s+(.*)$/

function items(lines, i) {
  const first = ITEM.exec(lines[i]), depth = first[1].length, numbered = /\d/.test(first[2]), list = h(numbered ? 'ol' : 'ul', numbered && parseInt(first[2]) !== 1 ? { start: parseInt(first[2]) } : {})
  let item = null
  while (i < lines.length) {
    const found = ITEM.exec(lines[i])
    if (found && found[1].length > depth + 1 && item) { const [inner, next] = items(lines, i); item.append(inner); i = next; continue }
    if (found && found[1].length >= depth - 1 && found[1].length <= depth + 1) {
      if (/\d/.test(found[2]) !== numbered) break
      item = h('li', {}, inline(found[3])); list.append(item); i++; continue
    }
    if (!found && lines[i].trim() && /^\s+/.test(lines[i]) && item) { item.append(' ', ...inline(lines[i].trim())); i++; continue }
    if (!lines[i].trim() && i + 1 < lines.length && ITEM.test(lines[i + 1])) { i++; continue }
    break
  }
  return [list, i]
}

const cells = (line) => line.trim().replace(/^\||\|$/g, '').split(/(?<!\\)\|/).map((c) => c.trim().replaceAll('\\|', '|'))

function plainTable(rows) {
  const number = /^[^\d-]{0,3}-?[\d,.]+\s?(%|[a-z]{0,3})?$/i, plain = (t) => t.replace(/\*\*|`/g, '')
  const kinds = rows[0].map((_, i) => (rows.slice(1).every((r) => !r[i] || number.test(plain(r[i]))) ? 'number' : 'text'))
  return h('div', { class: 'table-scroll', tabindex: 0, role: 'region', 'aria-label': 'Table' }, h('table', {},
    h('thead', {}, h('tr', {}, rows[0].map((c, i) => h('th', { scope: 'col', class: kinds[i] === 'number' ? 'right' : '' }, inline(c))))),
    h('tbody', {}, rows.slice(1).map((r) => h('tr', {}, rows[0].map((_, i) => h('td', { class: kinds[i] === 'number' ? 'right' : '' }, inline(r[i] || ''))))))))
}

const INLINE = /(`+)(.+?)\1|\*\*(.+?)\*\*|__(.+?)__|\*(?!\s)(.+?)(?<!\s)\*|(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)|~~(.+?)~~|!?\[([^\]]*)\]\(([^)\s]*)[^)]*\)|\\([\\`*_{}[\]()#+\-.!|~])/s

function inline(text) {
  const out = []
  while (text) {
    const found = INLINE.exec(text)
    if (!found) { out.push(...breaks(text)); break }
    if (found.index) out.push(...breaks(text.slice(0, found.index)))
    const [whole, , code, strong, strong2, em, em2, gone, label, link, escaped] = found
    if (code !== undefined) out.push(h('code', {}, code))
    else if (strong ?? strong2) out.push(h('strong', {}, inline(strong ?? strong2)))
    else if (em ?? em2) out.push(h('em', {}, inline(em ?? em2)))
    else if (gone !== undefined) out.push(h('s', {}, inline(gone)))
    else if (escaped !== undefined) out.push(escaped)
    // An address in an answer may come from the data, so only a place in Querion becomes a link.
    else if (/^\/(d|c|files)\/[\w-]+$/.test(link || '') && !whole.startsWith('!')) out.push(h('a', { href: link }, label || link))
    else out.push(label || link || '')
    text = text.slice(found.index + whole.length)
  }
  return out
}

const breaks = (text) => text.split(/ {2,}\n|\n/).flatMap((part, i) => (i ? [' ', part] : [part])).filter(Boolean)

const KEYWORDS = /^(select|from|where|group|by|order|having|limit|offset|join|left|right|inner|outer|full|cross|lateral|on|using|as|and|or|not|in|is|null|between|like|ilike|case|when|then|else|end|with|recursive|union|all|except|intersect|distinct|over|partition|rows|range|preceding|following|current|row|asc|desc|nulls|first|last|interval|cast|exists|filter|within|qualify|true|false|date|timestamp|extract|sum|count|avg|min|max|coalesce|round|date_trunc)$/i

/** A query with its words of SQL a little brighter. */
export function sql(text) {
  const parts = String(text).split(/('(?:[^']|'')*'|"(?:[^"]|"")*"|--[^\n]*|\b\d+(?:\.\d+)?\b|\b[a-z_][\w$]*\b)/gi)
  return parts.map((p) => (KEYWORDS.test(p) ? h('b', {}, p) : /^'/.test(p) || /^\d/.test(p) ? h('i', {}, p) : p.startsWith('--') ? h('s', {}, p) : p))
}

export function block(code, language = '') {
  return h('div', { class: 'code' }, h('pre', { tabindex: 0 }, h('code', {}, /sql/i.test(language) || /^\s*(select|with)\b/i.test(code) ? sql(code) : code)),
    h('button', { class: 'square', 'aria-label': 'Copy the code', title: 'Copy', onclick: () => copy(code, 'Query copied') }, icon('copy')))
}

