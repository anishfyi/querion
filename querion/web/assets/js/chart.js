// Draws one chart, with hover, keys and a table beside it. The same description becomes a picture,
// a slide and live video in querion/outputs, in the same colours.
import { h, fill, say, calm } from './dom.js'
import { short, full, ticks, tickLabels, xLabels, longLabel, word, splitUnit, times, asTime } from './figures.js'
import { grid } from './table.js'

const MOST = 8          // colours that people can tell apart; what is left over goes into "Other"
let count = 0

const num = (v) => (v === null || v === undefined || v === '' || !Number.isFinite(Number(v)) ? null : Number(v))
const colour = (i) => (i < MOST ? `var(--q-series-${i})` : 'var(--q-other)')
const same = (a, b) => a === b || (asTime(a) && asTime(b) && +asTime(a) === +asTime(b)) || word(a).toLowerCase() === word(b).toLowerCase()

export function chart(data, { compact = false, wide = false } = {}) {
  const c = { ...data, x: data.x || [], series: (data.series || []).map((s) => ({ ...s, values: (s.values || []).map(num) })) }
  if (c.kind === 'waterfall') settle(c)
  // One value says more as a figure than as a single bar.
  if (c.kind === 'number' || (c.x.length === 1 && c.series.length === 1 && c.kind !== 'scatter')) return number(c)
  const id = `chart-${++count}`
  const many = c.series.length > 1 && !['pie', 'waterfall', 'heatmap'].includes(c.kind)
  const plot = h('div', { class: 'plot', tabindex: 0, role: 'group', 'aria-roledescription': 'chart', 'aria-label': `${c.title}. ${summary(c)} Use the arrow keys to read the values.` })
  const tip = h('div', { class: 'tip', hidden: true, 'aria-hidden': 'true' })
  const holder = h('div', { class: 'plot-holder' }, plot, tip)
  const rows = h('div', { hidden: true })
  const toggle = h('button', { class: 'plain small', 'aria-expanded': 'false', onclick: () => {
    const open = rows.hidden
    if (open && !rows.firstChild) rows.append(grid(asTable(c), { unit: c.unit, few: 24 }))
    rows.hidden = !open
    holder.hidden = open
    toggle.textContent = open ? 'Show the chart' : 'Show as a table'
    toggle.setAttribute('aria-expanded', String(open))
  } }, 'Show as a table')
  const figure = h('figure', { class: `chart chart-${c.kind}${compact ? ' compact' : ''}`, id },
    h('figcaption', {}, h('span', { class: 'chart-title' }, c.title), subtitle(c) && h('span', { class: 'chart-note' }, subtitle(c))),
    many && legend(c), holder, rows, h('div', { class: 'chart-foot' }, toggle))

  let drawn = null, width = 0, first = true
  const draw = () => {
    const now = Math.floor(holder.clientWidth)
    if (!now || now === width) return
    width = now
    drawn = paint(c, width, { compact, wide, id })
    fill(plot, drawn.svg)
    if (first && !calm()) plot.classList.add('grow')
    first = false
    at = -1
    hide()
  }
  new ResizeObserver(draw).observe(holder)

  // What is under the pointer or the keys
  let at = -1
  const hide = () => { tip.hidden = true; drawn?.point?.(-1); at = -1 }
  const show = (i, aloud) => {
    if (!drawn || i < 0 || i >= drawn.spots.length) return hide()
    at = i
    const spot = drawn.spots[i]
    fill(tip, h('div', { class: 'tip-head' }, spot.label), spot.rows.map((r) => h('div', { class: 'tip-row' },
      r.colour && h('i', { style: { background: r.colour } }), h('b', {}, r.value), r.name && h('span', {}, r.name))))
    tip.hidden = false
    drawn.point?.(i)
    const box = tip.getBoundingClientRect(), gap = 14
    let left = spot.x + gap
    if (left + box.width > width) left = spot.x - gap - box.width
    tip.style.transform = `translate(${Math.max(0, Math.min(left, width - box.width))}px, ${Math.max(-8, Math.min(spot.y - box.height / 2, drawn.height - box.height))}px)`
    if (aloud) say(`${spot.label}: ${spot.rows.map((r) => `${r.name ? `${r.name} ` : ''}${r.value}`).join(', ')}`)
  }
  plot.addEventListener('pointermove', (e) => {
    if (!drawn) return
    const box = plot.getBoundingClientRect()
    const i = drawn.find(e.clientX - box.left, e.clientY - box.top)
    if (i !== at) i < 0 ? hide() : show(i)
  })
  plot.addEventListener('pointerleave', (e) => { if (e.pointerType !== 'touch') hide() })
  plot.addEventListener('blur', hide)
  plot.addEventListener('keydown', (e) => {
    if (!drawn) return
    const last = drawn.spots.length - 1, step = drawn.across || 1
    const to = { ArrowRight: at + 1, ArrowLeft: at < 0 ? last : at - 1, ArrowDown: at + step, ArrowUp: at < 0 ? last : at - step, Home: 0, End: last }[e.key]
    if (e.key === 'Escape' && at >= 0) { e.stopPropagation(); return hide() }
    if (to === undefined) return
    e.preventDefault()
    show(Math.max(0, Math.min(last, to)), true)
  })
  return figure
}

/** The steps of a waterfall. The first value is where it starts, the next ones are changes, and a total closes it. */
function settle(c) {
  const values = (c.series[0]?.values || []).map((v) => v || 0), room = Math.max(...values.map(Math.abs), 0) * 0.005
  c.steps = []
  let level = 0
  values.forEach((v, i) => {
    const whole = i === 0 || (i === values.length - 1 && i > 1 && Math.abs(v - level) <= room)
    c.steps.push(whole ? { from: 0, to: v, total: true } : { from: level, to: level + v })
    level = whole ? v : level + v
  })
  if (values.length > 1 && !c.steps.at(-1).total) {
    c.x = [...c.x, 'Total']
    c.series = [{ ...c.series[0], values: [...values, level] }]
    c.steps.push({ from: 0, to: level, total: true })
  }
}

/** Shares, rates and amounts per something can't be summed. */
const addsUp = (unit) => !/^(%|percent|per cent|x|ratio|°c|°f|pp)$|\/| per /i.test(` ${(unit || '').trim()} `.replace(/^ (\S+) $/, '$1'))

/** A chart's values as a table, in the shape that table.js takes. */
export function asTable(c) {
  if (c.kind === 'heatmap') {
    return { columns: ['', ...c.x.map(word)], kinds: ['text', ...c.x.map(() => 'number')], rows: c.series.map((s) => [s.name, ...s.values]), count: c.series.length }
  }
  const dates = Boolean(times(c.x))
  return { columns: [c.x_title || (dates ? 'Date' : ''), ...c.series.map((s) => s.name || c.y_title || 'Value')], kinds: [dates ? 'date' : typeof c.x[0] === 'number' ? 'number' : 'text', ...c.series.map(() => 'number')],
    rows: c.x.map((x, i) => [x, ...c.series.map((s) => s.values[i] ?? null)]), count: c.x.length }
}

function subtitle(c) {
  const name = splitUnit(c.unit)[2]
  return [c.note, name && !new RegExp(`\\b${name.replace(/[^\w ]/g, '')}\\b`, 'i').test(`${c.title} ${c.note}`) ? name[0].toUpperCase() + name.slice(1) : ''].filter(Boolean).join(' · ')
}

function summary(c) {
  const found = []
  for (const s of c.series.slice(0, 4)) {
    const values = s.values.map((v, i) => [v, i]).filter(([v]) => v !== null)
    if (!values.length || !c.x.length) continue
    const low = values.reduce((a, b) => (b[0] < a[0] ? b : a)), high = values.reduce((a, b) => (b[0] > a[0] ? b : a))
    found.push(`${s.name ? `${s.name}: ` : ''}lowest ${full(low[0], c.unit)} at ${longLabel(c.x[low[1]], c.x)}, highest ${full(high[0], c.unit)} at ${longLabel(c.x[high[1]], c.x)}.`)
  }
  return found.join(' ')
}

function legend(c) {
  const line = c.kind === 'line'
  const shown = c.series.slice(0, MOST), more = c.series.length > MOST
  return h('ul', { class: `legend${line ? ' lines' : ''}` }, shown.map((s, i) => h('li', {}, h('i', { style: { background: colour(i) } }), s.name || `Series ${i + 1}`)),
    more && h('li', {}, h('i', { style: { background: colour(MOST) } }), `${c.series.length - MOST} others`))
}

function number(c) {
  const values = c.series[0]?.values || [], name = splitUnit(c.unit)[2], one = c.kind !== 'number'
  const more = one ? [] : values.slice(1).map((v, i) => [word(c.x[i + 1]), v]).filter(([, v]) => v !== null)
  return h('figure', { class: 'chart chart-number' }, h('figcaption', {}, h('span', { class: 'chart-title' }, c.title)),
    h('p', { class: 'big' }, full(values[0] ?? null, c.unit) || 'No value', name && h('small', {}, ` ${name}`)),
    more.length > 0 && h('dl', { class: 'beside' }, more.map(([label, v]) => h('div', {}, h('dt', {}, label), h('dd', {}, full(v, c.unit))))),
    (c.note || one) && h('p', { class: 'chart-note' }, [one && longLabel(c.x[0]), c.note].filter(Boolean).join(' · ')))
}

// Drawing. Each kind gives its picture, the places a reader can visit, and how to find the nearest one.

let ruler = null
/** The width of a word in the page's own font. */
function wide(text, size = 12, weight = 400) {
  ruler ||= document.createElement('canvas').getContext('2d')
  ruler.font = `${weight} ${size}px "Schibsted Grotesk", system-ui, sans-serif`
  return ruler.measureText(text).width
}

function cut(text, room, size = 12) {
  if (wide(text, size) <= room) return text
  let end = text.length
  while (end > 1 && wide(`${text.slice(0, end)}…`, size) > room) end--
  return `${text.slice(0, end).trimEnd()}…`
}

function paint(c, width, how) {
  const kind = { bar: bars, column: columns, stacked: columns, waterfall: columns, line: lines, area: lines, scatter: scatter, pie: pie, heatmap: heat }[c.kind] || columns
  // Names that would not fit below upright bars stand beside lying ones.
  if (c.kind === 'column' && !ordered(c) && c.x.length > 1 && Math.max(...c.x.map((x) => wide(word(x)))) + 8 > (width - 50) / c.x.length) return bars(c, width, how)
  return kind(c, width, how)
}

function frame(width, height, ...children) {
  return h('svg', { viewBox: `0 0 ${width} ${height}`, width, height, 'aria-hidden': 'true', focusable: 'false' }, children)
}

function range(values, zero = true) {
  let low = Math.min(...values), high = Math.max(...values)
  if (!Number.isFinite(low)) [low, high] = [0, 1]
  if (zero || (low > 0 && low < high * 0.6)) { low = Math.min(0, low); high = Math.max(0, high) }
  return [low, high]
}

/** The grid with its figures on the left, shared by all charts that stand upright. */
function upright(c, width, height, low, high, bottom) {
  const steps = ticks(low, high, height < 220 ? 3 : 4)
  // The last step goes when the data hardly enters it, so that the marks get the room.
  if (steps.length > 2 && steps.at(-1) - high > (steps.at(-1) - steps.at(-2)) * 0.3 && high > steps.at(-2)) steps.pop()
  const labels = tickLabels(steps, c.unit)
  low = Math.min(low, steps[0]); high = Math.max(high, steps.at(-1))
  const left = Math.ceil(Math.max(...labels.map((l) => wide(l)))) + 12, top = 22
  const y = (v) => top + (height - top - bottom) * (1 - (v - low) / (high - low || 1))
  const lines = steps.map((s, i) => h('g', {}, h('line', { class: s === 0 ? 'axis' : 'gridline', x1: left, x2: width, y1: Math.round(y(s)) + 0.5, y2: Math.round(y(s)) + 0.5 }),
    h('text', { class: 'tick', x: left - 10, y: y(s) + 4, 'text-anchor': 'end' }, labels[i])))
  return { left, top, y, lines, floor: y(Math.max(low, Math.min(high, 0))) }
}

/** Labels below the plot: every one that fits, and always the last when some are left out. */
/** A long name on two lines. */
function folded(text, room, size) {
  if (wide(text, size) <= room || !text.includes(' ')) return [cut(text, room, size)]
  const words = text.split(' ')
  let first = words.shift()
  while (words.length > 1 && wide(`${first} ${words[0]}`, size) <= room) first += ` ${words.shift()}`
  return [cut(first, room, size), cut(words.join(' '), room, size)]
}
const wraps = (c, width) => !ordered(c) && xLabels(c.x).some(([a]) => a.includes(' ') && wide(a) + 10 > (width - 50) / c.x.length)

function below(c, places, base, room, order) {
  const labels = xLabels(c.x), need = Math.max(...labels.map(([a, b]) => Math.max(wide(a), wide(b)))) + 10
  const every = Math.max(1, Math.ceil(need / room))
  if (!order && every > 1) return labels.map(([a], i) => h('text', { class: 'tick small', x: places[i], y: base + 18, 'text-anchor': 'middle' }, ...folded(a, room - 1, 11).map((t, k) => (k ? h('tspan', { x: places[i], dy: 13 }, t) : t))))
  const last = labels.length - 1
  let year = ''
  return labels.map(([a, b], i) => {
    if (b) year = b
    if ((last - i) % every) return null
    const sub = year
    year = ''
    return h('text', { class: 'tick', x: places[i], y: base + 18, 'text-anchor': 'middle' }, a, sub && h('tspan', { x: places[i], dy: 15, class: 'sub' }, sub))
  })
}

const ordered = (c) => Boolean(times(c.x)) || c.x.every((x) => typeof x === 'number') || c.x.every((x) => /^(week|wk|w|day|month|quarter|q|h|fy|step|stage)[ -]?\d+|^\d{1,2}(:\d{2})?( ?[ap]m)?$|^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|mon|tue|wed|thu|fri|sat|sun)/i.test(String(x).trim()))
const twoLines = (c) => xLabels(c.x).some(([, b]) => b)

/** A bar that is square where it stands and has soft corners where it ends. */
function bar(x, y, w, tall, down, props) {
  const r = Math.min(3, w / 2, tall)
  const d = down ? `M${x} ${y}h${w}v${tall - r}q0 ${r} ${-r} ${r}h${-(w - 2 * r)}q${-r} 0 ${-r} ${-r}z` : `M${x} ${y + tall}v${-(tall - r)}q0 ${-r} ${r} ${-r}h${w - 2 * r}q${r} 0 ${r} ${r}v${tall - r}z`
  return h('path', { d, ...props })
}

function lying(x, y, w, tall, left, props) {
  const r = Math.min(3, tall / 2, w)
  const d = left ? `M${x + w} ${y}v${tall}h${-(w - r)}q${-r} 0 ${-r} ${-r}v${-(tall - 2 * r)}q0 ${-r} ${r} ${-r}z` : `M${x} ${y}h${w - r}q${r} 0 ${r} ${r}v${tall - 2 * r}q0 ${r} ${-r} ${r}h${-(w - r)}z`
  return h('path', { d, ...props })
}

function columns(c, width, { compact }) {
  const stacked = c.kind === 'stacked', falls = c.kind === 'waterfall', n = c.x.length, order = ordered(c)
  const height = compact ? 250 : Math.min(340, Math.max(240, width * 0.46)), bottom = twoLines(c) || wraps(c, width) ? 42 : 27
  // For a waterfall each value is a step, and the running total is where it starts.
  const spans = c.x.map((_, i) => {
    if (stacked) {
      let up = 0, down = 0
      return c.series.map((s) => { const v = s.values[i]; if (v === null) return null; const from = v < 0 ? down : up; if (v < 0) down += v; else up += v; return [from, from + v] })
    }
    return c.series.map((s) => (s.values[i] === null ? null : [0, s.values[i]]))
  })
  if (falls) c.steps.forEach((step, i) => { spans[i] = [[step.from, step.to]] })
  const flat = spans.flat().filter(Boolean).flat(), [low, high] = range(flat)
  const { left, y, lines, floor } = upright(c, width, height, low, high, bottom)
  const slot = (width - left) / Math.max(1, n), groups = stacked || falls ? 1 : c.series.length
  const thick = Math.max(2, Math.min(groups > 1 ? 30 : 64, (slot * (n > 16 ? 0.8 : 0.74)) / groups - (groups > 1 ? 2 : 0)))
  const centre = c.x.map((_, i) => left + slot * (i + 0.5))
  const pointed = c.highlight?.length ? c.x.map((x) => c.highlight.some((v) => same(v, x))) : null
  const marks = [], values = []
  spans.forEach((parts, i) => {
    const across = parts.length
    parts.forEach((span, s) => {
      if (!span) return
      const [a, b] = span.map(y), top = Math.min(a, b), tall = Math.max(Math.abs(a - b), span[0] === span[1] ? 0 : 1), down = span[1] < span[0]
      const x = groups > 1 ? centre[i] - (across * (thick + 2) - 2) / 2 + s * (thick + 2) : centre[i] - thick / 2
      const tone = falls ? (c.steps[i].total ? 'var(--q-total)' : down ? 'var(--q-down)' : 'var(--q-up)') : c.series.length === 1 ? (pointed && !pointed[i] ? 'var(--q-rest)' : 'var(--q-one)') : colour(s)
      const props = { class: 'pillar', fill: tone, data: { i }, style: { '--from': `${floor}px`, '--late': `${Math.min(i * 18, 260)}ms` } }
      const last = !stacked || s === parts.findLastIndex((p) => p && p[1] >= p[0] === span[1] >= span[0])
      if (stacked && !last) marks.push(h('rect', { x, y: top + 1, width: thick, height: Math.max(0.5, tall - 2), ...props }))
      else marks.push(bar(x, top, thick, Math.max(0.5, tall - (stacked && s ? 1 : 0)), down, props))
    })
  })
  // Values on the columns when each has room; otherwise only what is pointed at, or the highest and the last.
  if (c.series.length === 1 && !stacked) {
    const label = c.series[0].values.map((v) => short(v, c.unit)), roomy = Math.max(...label.map((l) => wide(l, 12.5, 600))) + 6 <= slot
    const best = c.series[0].values.reduce((a, v, i, all) => (v !== null && (a < 0 || v > all[a]) ? i : a), -1)
    label.forEach((text, i) => {
      if (!text || !(roomy || (pointed ? pointed[i] : i === best || i === n - 1) && n < 60 && wide(text, 12.5, 600) < slot * 4)) return
      if (!roomy && !pointed && i === n - 1 && best !== i && (n - 1 - best) * slot < wide(text, 12.5, 600) + 12) return
      const span = spans[i][0], edge = Math.min(y(span[0]), y(span[1])), under = span[1] < 0, half = wide(text, 12.5, 600) / 2
      values.push(h('text', { class: 'value', x: Math.max(left + half, Math.min(width - half, centre[i])), y: under ? y(span[1]) + 16 : edge - 7, 'text-anchor': 'middle' }, text))
    })
  }
  const joins = falls ? spans.slice(0, -1).map((p, i) => h('line', { class: 'join', x1: centre[i] + thick / 2, x2: centre[i + 1] - thick / 2, y1: Math.round(y(p[0][1])) + 0.5, y2: Math.round(y(p[0][1])) + 0.5 })) : []
  const band = h('rect', { class: 'band', x: 0, y: 6, width: slot, height: height - bottom - 6, hidden: true })
  const svg = frame(width, height, lines, band, joins, marks, values, below(c, centre, height - bottom, slot, order))
  return {
    svg, height, spots: spotsBy(c, centre, spans.map((p) => Math.min(...p.filter(Boolean).flat().map(y), floor)), stacked, falls),
    find: (px) => (px < left - 6 ? -1 : Math.max(0, Math.min(n - 1, Math.floor((px - left) / slot)))),
    point: (i) => { band.style.visibility = i < 0 ? 'hidden' : 'visible'; if (i >= 0) band.setAttribute('x', left + slot * i) },
  }
}

/** What to read out at each x: every series, largest unit in full. */
function spotsBy(c, xs, ys, stacked = false, falls = false) {
  return c.x.map((x, i) => {
    const rows = c.series.map((s, k) => ({ name: c.series.length > 1 ? s.name : '', value: full(s.values[i], c.unit, { word: true }) || 'No value', colour: c.series.length > 1 ? colour(k) : null, has: s.values[i] !== null })).filter((r) => r.has || c.series.length === 1)
    if (stacked && rows.length > 1 && addsUp(c.unit)) rows.push({ name: 'Total', value: full(c.series.reduce((sum, s) => sum + (s.values[i] || 0), 0), c.unit, { word: true }) })
    if (falls && !c.steps[i].total) rows.push({ name: 'so far', value: full(c.steps[i].to, c.unit) })
    return { x: xs[i], y: ys[i], label: longLabel(x, c.x), rows: rows.length > 10 ? [...rows.slice(0, 9), { name: `${rows.length - 9} more in the table`, value: '' }] : rows }
  })
}

function bars(c, width, { compact }) {
  const n = c.x.length, groups = c.series.length, names = c.x.map((x) => longLabel(x, c.x))
  const room = Math.min(width * (width < 480 ? 0.36 : 0.32), Math.max(...names.map((t) => wide(t, 13))) + 4), left = Math.ceil(room) + 12
  const thick = groups > 1 ? Math.max(8, Math.min(18, 44 / groups)) : compact ? 18 : 22, slot = groups > 1 ? groups * (thick + 2) + 14 : thick + (compact ? 10 : 13), height = n * slot + 6
  const values = c.series.flatMap((s) => s.values).filter((v) => v !== null), [low, high] = range(values)
  const label = (v) => short(v, c.unit), end = Math.max(...values.map((v) => wide(label(v), 12.5, 600)), 0) + 10
  const x = (v) => left + (low < 0 ? end : 0) + (width - left - end - (low < 0 ? end : 0)) * ((v - low) / (high - low || 1)), zero = x(0)
  const pointed = c.highlight?.length ? c.x.map((v) => c.highlight.some((p) => same(p, v))) : null
  const back = h('rect', { class: 'band', x: 0, y: 0, width, height: slot, hidden: true })
  const marks = c.x.flatMap((_, i) => [
    h('text', { class: 'name', x: left - 12, y: 3 + slot * i + slot / 2 + 4.5, 'text-anchor': 'end' }, cut(names[i], room, 13)),
    ...c.series.flatMap((s, k) => {
      const v = s.values[i]
      if (v === null) return []
      const at = 3 + slot * i + (slot - groups * (thick + 2) + 2) / 2 + k * (thick + 2), a = Math.min(x(v), zero), w = Math.max(1, Math.abs(x(v) - zero))
      const tone = groups > 1 ? colour(k) : pointed && !pointed[i] ? 'var(--q-rest)' : 'var(--q-one)'
      return [lying(a, at, w, thick, v < 0, { class: 'pillar lying', fill: tone, style: { '--from': `${zero}px`, '--late': `${Math.min(i * 18, 260)}ms` } }),
        (groups === 1 || groups <= 3) && h('text', { class: 'value', x: v < 0 ? a - 6 : a + w + 6, y: at + thick / 2 + 4.5, 'text-anchor': v < 0 ? 'end' : 'start' }, label(v))]
    })])
  const svg = frame(width, height, back, marks, h('line', { class: 'axis', x1: Math.round(zero) + 0.5, x2: Math.round(zero) + 0.5, y1: 0, y2: height }))
  const spots = spotsBy(c, c.x.map((_, i) => Math.max(...c.series.map((s) => x(s.values[i] ?? 0))) * 0.6), c.x.map((_, i) => 3 + slot * (i + 0.5)))
  return { svg, height, spots, find: (px, py) => Math.max(0, Math.min(n - 1, Math.floor((py - 3) / slot))), point: (i) => { back.style.visibility = i < 0 ? 'hidden' : 'visible'; if (i >= 0) back.setAttribute('y', 3 + slot * i) } }
}

function lines(c, width, { compact }) {
  const area = c.kind === 'area', n = c.x.length, moments = times(c.x)
  const height = compact ? 250 : Math.min(340, Math.max(240, width * 0.46)), bottom = twoLines(c) ? 42 : 27
  const [low, high] = range(c.series.flatMap((s) => s.values).filter((v) => v !== null), area)
  // Names at the ends of the lines when there are a few of them and they don't meet.
  const named = c.series.length > 1 && c.series.length <= 4 && width > 520 ? Math.min(130, Math.max(...c.series.map((s) => wide(s.name, 12.5, 600))) + 14) : 10
  const { left, y, lines: gridlines, floor } = upright(c, width, height, low, high, bottom)
  const span = width - left - named - 6
  const at = moments && n > 1 ? moments.map((m) => left + 6 + (span * (m - Math.min(...moments))) / (Math.max(...moments) - Math.min(...moments) || 1)) : c.x.map((_, i) => left + 6 + (n > 1 ? (span * i) / (n - 1) : span / 2))
  const parts = [], ends = [], shown = c.series
  shown.forEach((s, k) => {
    const tone = shown.length === 1 ? 'var(--q-one)' : c.highlight?.length && !c.highlight.some((v) => same(v, s.name)) && c.highlight.some((v) => shown.some((o) => same(o.name, v))) ? 'var(--q-other)' : colour(k)
    const runs = []
    s.values.forEach((v, i) => { if (v === null) return runs.push([]); if (!runs.length) runs.push([]); runs.at(-1).push([at[i], y(v)]) })
    for (const run of runs.filter((r) => r.length)) {
      const path = run.map(([a, b], i) => `${i ? 'L' : 'M'}${a.toFixed(1)} ${b.toFixed(1)}`).join('')
      if (area) parts.unshift(h('path', { class: 'wash', d: `${path}L${run.at(-1)[0].toFixed(1)} ${floor}L${run[0][0].toFixed(1)} ${floor}Z`, fill: tone }))
      parts.push(run.length > 1 ? h('path', { class: 'line', d: path, stroke: tone, pathLength: 1 }) : h('circle', { class: 'dot', cx: run[0][0], cy: run[0][1], r: 4, fill: tone }))
    }
    const last = s.values.findLastIndex((v) => v !== null)
    if (last >= 0) ends.push({ x: at[last], y: y(s.values[last]), tone, name: s.name, value: s.values[last] })
  })
  const texts = []
  if (shown.length === 1 && ends[0]) texts.push(h('text', { class: 'value', x: Math.min(ends[0].x + 6, width - 2), y: ends[0].y - 11, 'text-anchor': 'end' }, short(ends[0].value, c.unit)))
  const sorted = [...ends].sort((a, b) => a.y - b.y)
  if (named > 10 && sorted.every((e, i) => !i || e.y - sorted[i - 1].y > 15)) texts.push(...ends.map((e) => h('text', { class: 'value', x: e.x + 10, y: e.y + 4.5 }, cut(e.name, named - 12, 12.5))))
  const dots = ends.map((e) => h('circle', { class: 'dot', cx: e.x, cy: e.y, r: 4.5, fill: e.tone }))
  const hair = h('line', { class: 'hair', y1: 10, y2: height - bottom }), follow = shown.slice(0, 12).map((_, k) => h('circle', { class: 'dot live', r: 4.5, fill: shown.length === 1 ? 'var(--q-one)' : colour(k) }))
  const svg = frame(width, height, gridlines, parts, hair, dots, follow, texts, below(c, at, height - bottom, n > 1 ? Math.max(1, span / (n - 1)) : span, true))
  return {
    svg, height, spots: spotsBy(c, at, c.x.map((_, i) => Math.min(...c.series.map((s) => (s.values[i] === null ? height / 2 : y(s.values[i])))))),
    find: (px) => (px < left - 12 ? -1 : at.reduce((best, a, i) => (Math.abs(a - px) < Math.abs(at[best] - px) ? i : best), 0)),
    point: (i) => {
      hair.style.visibility = i < 0 ? 'hidden' : 'visible'
      if (i >= 0) { hair.setAttribute('x1', at[i]); hair.setAttribute('x2', at[i]) }
      follow.forEach((dot, k) => { const v = i < 0 ? null : shown[k].values[i]; dot.style.visibility = v === null ? 'hidden' : 'visible'; if (v !== null) { dot.setAttribute('cx', at[i]); dot.setAttribute('cy', y(v)) } })
    },
  }
}

function scatter(c, width, { compact }) {
  const height = compact ? 270 : Math.min(380, Math.max(260, width * 0.52)), bottom = c.x_title ? 46 : 27
  const points = c.series.flatMap((s, k) => s.values.map((v, i) => ({ v, x: num(c.x[i]), k, i })).filter((p) => p.v !== null && p.x !== null))
  const [low, high] = range(points.map((p) => p.v), false), { left, y, lines: gridlines } = upright(c, width, height, low, high, bottom)
  const [a, b] = range(points.map((p) => p.x), false), steps = ticks(a, b, width < 480 ? 4 : 6), from = steps[0], to = steps.at(-1), labels = tickLabels(steps)
  const x = (v) => left + 8 + (width - left - 20) * ((v - from) / (to - from || 1))
  const dots = points.map((p) => h('circle', { class: 'dot', cx: x(p.x), cy: y(p.v), r: points.length > 150 ? 3.5 : 5, fill: c.series.length === 1 ? 'var(--q-one)' : colour(p.k), 'fill-opacity': points.length > 60 ? 0.7 : 1 }))
  const ring = h('circle', { class: 'ring', r: 9 })
  const svg = frame(width, height, gridlines, steps.map((s, i) => h('text', { class: 'tick', x: x(s), y: height - bottom + 18, 'text-anchor': 'middle' }, labels[i])),
    c.x_title && h('text', { class: 'tick', x: (left + width) / 2, y: height - 6, 'text-anchor': 'middle' }, c.x_title), dots, ring)
  const order = [...points].sort((p, q) => p.x - q.x)
  return {
    svg, height, spots: order.map((p) => ({ x: x(p.x), y: y(p.v), label: c.series.length > 1 ? c.series[p.k].name : c.title, rows: [{ value: full(p.v, c.unit, { word: true }), name: c.y_title }, { value: full(p.x), name: c.x_title || 'across' }] })),
    find: (px, py) => { let best = -1, near = 32 * 32; order.forEach((p, i) => { const d = (x(p.x) - px) ** 2 + (y(p.v) - py) ** 2; if (d < near) { near = d; best = i } }); return best },
    point: (i) => { ring.style.visibility = i < 0 ? 'hidden' : 'visible'; if (i >= 0) { ring.setAttribute('cx', x(order[i].x)); ring.setAttribute('cy', y(order[i].v)) } },
  }
}

function pie(c, width) {
  let parts = c.x.map((x, i) => ({ name: word(x), v: Math.max(0, c.series[0]?.values[i] || 0) })).filter((p) => p.v > 0)
  const total = parts.reduce((s, p) => s + p.v, 0) || 1
  if (parts.length > 7) { const rest = parts.sort((a, b) => b.v - a.v).splice(6); parts.push({ name: `${rest.length} others`, v: rest.reduce((s, p) => s + p.v, 0), other: true }) }
  const stack = width < 460, size = Math.min(stack ? width * 0.62 : 230, 230), r = size / 2 - 4, hole = r * 0.62, cx = stack ? width / 2 : r + 8, cy = r + 8
  const row = 30, listTop = stack ? size + 18 : Math.max(8, cy - (parts.length * row) / 2), height = Math.max(size + 8, listTop + parts.length * row + 6), x0 = stack ? 0 : size + 44
  let turn = -Math.PI / 2
  const spots = [], arcs = parts.map((p, i) => {
    const wide = (p.v / total) * Math.PI * 2, from = turn, to = turn + Math.max(0.004, wide), mid = (from + to) / 2, big = wide > Math.PI ? 1 : 0
    turn += wide
    const at = (radius, angle) => `${(cx + radius * Math.cos(angle)).toFixed(2)} ${(cy + radius * Math.sin(angle)).toFixed(2)}`
    spots.push({ x: cx + ((r + hole) / 2) * Math.cos(mid), y: cy + ((r + hole) / 2) * Math.sin(mid), from, to, label: p.name, rows: [{ value: full(p.v, c.unit, { word: true }) }, { value: share(p.v / total), name: 'of the total' }] })
    const whole = parts.length === 1
    return whole ? h('circle', { cx, cy, r: (r + hole) / 2, fill: 'none', stroke: colour(0), 'stroke-width': r - hole }) : h('path', { class: 'arc', d: `M${at(r, from)}A${r} ${r} 0 ${big} 1 ${at(r, to)}L${at(hole, to)}A${hole} ${hole} 0 ${big} 0 ${at(hole, from)}Z`, fill: p.other ? 'var(--q-other)' : colour(i) })
  })
  const list = parts.map((p, i) => { const y = listTop + row * i + row / 2, value = `${short(p.v, c.unit)}`, part = share(p.v / total), end = Math.min(width, x0 + 340); return h('g', {}, h('rect', { x: x0, y: y - 6, width: 12, height: 12, fill: p.other ? 'var(--q-other)' : colour(i) }),
    h('text', { class: 'name start', x: x0 + 22, y: y + 4.5 }, cut(p.name, end - x0 - 22 - 118, 13)), h('text', { class: 'value', x: end - 54, y: y + 4.5, 'text-anchor': 'end' }, value), h('text', { class: 'tick', x: end, y: y + 4.5, 'text-anchor': 'end' }, part)) })
  const svg = frame(width, height, arcs, h('text', { class: 'middle', x: cx, y: cy + 2, 'text-anchor': 'middle' }, short(total, c.unit)), h('text', { class: 'tick', x: cx, y: cy + 20, 'text-anchor': 'middle' }, 'Total'), list)
  return {
    svg, height, spots, point: (i) => svg.querySelectorAll('.arc').forEach((a, k) => a.classList.toggle('back', i >= 0 && k !== i)),
    find: (px, py) => {
      const d = Math.hypot(px - cx, py - cy)
      if (d <= r + 4 && d >= hole - 4) { let a = Math.atan2(py - cy, px - cx); if (a < -Math.PI / 2) a += Math.PI * 2; return spots.findIndex((s) => a >= s.from && a <= s.to) }
      const i = Math.floor((py - listTop) / row)
      return px >= x0 && i >= 0 && i < parts.length ? i : -1
    },
  }
}

const share = (part) => `${part >= 0.1 || part === 0 ? Math.round(part * 100) : (part * 100).toFixed(1)}%`

function heat(c, width, { compact }) {
  const n = c.x.length, rows = c.series.length, names = c.series.map((s) => s.name), left = Math.min(width * 0.3, Math.max(...names.map((t) => wide(t, 13))) + 14)
  const w = (width - left) / n, tall = Math.max(24, Math.min(40, w * 0.8)), top = 24, height = top + rows * tall + 4
  const values = c.series.flatMap((s) => s.values).filter((v) => v !== null), low = Math.min(...values), high = Math.max(...values), both = low < 0 && high > 0, most = Math.max(-low, high)
  const tone = (v) => both ? `color-mix(in oklab, ${v < 0 ? 'var(--q-down)' : 'var(--q-up)'} ${Math.round((Math.abs(v) / most) * 100)}%, var(--q-middle))` : `color-mix(in oklab, var(--q-heat-1) ${Math.round(((v - low) / (high - low || 1)) * 100)}%, var(--q-heat-0))`
  const strong = (v) => (both ? Math.abs(v) / most > 0.65 : (v - low) / (high - low || 1) > 0.5)
  const labels = xLabels(c.x), every = Math.max(1, Math.ceil((Math.max(...labels.map(([a]) => wide(a))) + 8) / w)), fits = Math.max(...values.map((v) => wide(short(v, c.unit), 12))) + 8 <= w && !compact
  const spots = [], cells = c.series.flatMap((s, r) => s.values.map((v, i) => {
    const x = left + i * w, y = top + r * tall
    spots.push({ x: x + w / 2, y: y + tall / 2, label: `${s.name}, ${longLabel(c.x[i], c.x)}`, rows: [{ value: full(v, c.unit, { word: true }) || 'No value' }] })
    return h('g', {}, h('rect', { class: 'heat', x: x + 1, y: y + 1, width: Math.max(1, w - 2), height: tall - 2, fill: v === null ? 'transparent' : tone(v) }),
      fits && v !== null && h('text', { class: `on-heat${strong(v) ? ' strong' : ''}`, x: x + w / 2, y: y + tall / 2 + 4, 'text-anchor': 'middle' }, short(v, c.unit)))
  }))
  const ring = h('rect', { class: 'cell-ring', width: Math.max(1, w), height: tall })
  const svg = frame(width, height, labels.map(([a], i) => (i % every ? null : h('text', { class: 'tick', x: left + w * (i + 0.5), y: 14, 'text-anchor': 'middle' }, a))),
    names.map((t, r) => h('text', { class: 'name', x: left - 10, y: top + tall * (r + 0.5) + 4.5, 'text-anchor': 'end' }, cut(t, left - 14, 13))), cells, ring)
  return {
    svg, height, spots, across: n, find: (px, py) => { const i = Math.floor((px - left) / w), r = Math.floor((py - top) / tall); return i < 0 || r < 0 || i >= n || r >= rows ? -1 : r * n + i },
    point: (i) => { ring.style.visibility = i < 0 ? 'hidden' : 'visible'; if (i >= 0) { ring.setAttribute('x', left + (i % n) * w); ring.setAttribute('y', top + Math.floor(i / n) * tall) } },
  }
}
