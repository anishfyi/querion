// Numbers and dates as people read them. The same rules as querion/outputs/figures.py, so that a
// value reads the same on this page, on a slide and in a spreadsheet.

const MINUS = '\u2212', GAP = '\u00a0'
const SYMBOLS = { INR: '₹', RS: '₹', 'RS.': '₹', USD: '$', EUR: '€', GBP: '£', JPY: '¥', CNY: '¥', KRW: '₩', TRY: '₺', RUB: '₽', VND: '₫', NGN: '₦', PHP: '₱', UAH: '₴', ILS: '₪', KZT: '₸', THB: '฿' }
const PREFIXES = new Set([...Object.values(SYMBOLS), '$', 'A$', 'C$', 'S$', 'NZ$', 'HK$', 'US$', 'R$', 'Rp', 'RM', 'R', 'AED', 'SAR', 'CHF', 'SEK', 'NOK', 'DKK', 'PLN'])
const WESTERN = [[1e12, 'T'], [1e9, 'B'], [1e6, 'M'], [1e3, 'K']]
const INDIAN = [[1e7, 'Cr'], [1e5, 'L']]
let indian = false
export const useIndian = (yes) => { indian = yes }

export function splitUnit(unit) {
  unit = (unit || '').trim()
  if (!unit) return ['', '', '']
  const [head, ...rest] = unit.split(' ')
  const symbol = SYMBOLS[head.toUpperCase()] || head
  if (PREFIXES.has(symbol)) return [symbol + (/[a-z]$/i.test(symbol) ? GAP : ''), rest.length ? GAP + rest.join(' ') : '', '']
  if (unit === '%' || /^(percent|per cent)$/i.test(unit)) return ['', '%', '']
  if (PREFIXES.has(unit[0])) return [unit[0], unit.slice(1), '']
  if (unit.length <= 3 || ['mins', '°C', '°F'].includes(unit)) return ['', GAP + unit, '']
  return ['', '', unit]
}

function group(digits) {
  if (indian && digits.length > 3) return digits.slice(0, -3).replace(/\B(?=(\d{2})+$)/g, ',') + ',' + digits.slice(-3)
  return digits.replace(/\B(?=(\d{3})+$)/g, ',')
}

function plain(value, places, trim = true) {
  let [whole, part = ''] = Math.abs(value).toFixed(places).split('.')
  if (trim) part = part.replace(/0+$/, '')
  return group(whole) + (part ? `.${part}` : '')
}

const sign = (value, text) => (value < 0 && /[1-9]/.test(text) ? MINUS : '')

function stepOf(value) {
  const size = Math.abs(value)
  for (const [limit, letter] of indian ? INDIAN : WESTERN) {
    if (letter === 'K' && size < 9999.5) break
    if (size >= limit * 0.9995) return [limit, letter]
  }
  return [1, '']
}

function decimals(value) {
  const size = Math.abs(value)
  if (size === 0 || size >= 99.95) return 0
  if (size >= 9.995) return 1
  if (size >= 0.995) return 2
  return Math.min(8, 2 - Math.floor(Math.log10(size)))
}

/** ₹1.21M */
export function short(value, unit = '') {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return ''
  value = Number(value)
  const [before, after] = splitUnit(unit), [by, letter] = stepOf(value), scaled = value / by, size = Math.abs(scaled)
  let places
  if (letter || after === '%') places = after !== '%' ? decimals(scaled) : size >= 99.95 || Number.isInteger(scaled) ? 0 : size >= 0.95 ? 1 : 2
  else if (Number.isInteger(scaled) || size >= 999.5) places = 0
  else if (before) places = size < 99.995 ? 2 : 0
  else places = decimals(scaled)
  const text = plain(scaled, places, !(before && !letter && places === 2 && size >= 0.01))
  return `${sign(value, text)}${before}${text}${letter}${after}`
}

/** ₹1,205,730. Every figure before the point, and up to two after it. */
export function full(value, unit = '', { word = false, places: fixed = 0 } = {}) {
  if (value === null || value === undefined || value === '' || !Number.isFinite(Number(value))) return ''
  value = Number(value)
  const [before, after, name] = splitUnit(unit), size = Math.abs(value)
  const places = Number.isInteger(value) ? 0 : size >= 0.995 ? 2 : Math.min(8, 2 - Math.floor(Math.log10(size)))
  const text = fixed && size >= 0.995 ? plain(value, fixed, false) : plain(value, places, !(before && places === 2))
  return `${sign(value, text)}${before}${text}${after}${word && name ? ` ${name}` : ''}`
}

export function ticks(low, high, count) {
  if (high <= low) high = low + (Math.abs(low) || 1)
  const rough = (high - low) / Math.max(1, count), power = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= rough * 0.999)
  const first = Math.floor(low / step + 1e-9), last = Math.ceil(high / step - 1e-9), out = []
  for (let i = first; i <= last; i++) out.push(Number((i * step).toPrecision(12)))
  return out
}

export function tickLabels(values, unit = '') {
  const [before, after] = splitUnit(unit), [by, letter] = stepOf(Math.max(...values.map(Math.abs)))
  const step = (values.length > 1 ? Math.min(...values.slice(1).map((v, i) => Math.abs(v - values[i]))) : Math.abs(values[0])) / by || 1
  let places = 0
  while (places < 8 && Math.abs(Number(step.toFixed(places)) - step) >= step * 1e-6) places++
  return values.map((value) => {
    const text = plain(value / by, places), zero = !/[1-9]/.test(text)
    return `${sign(value, text)}${before}${text}${zero ? '' : letter}${after}`
  })
}

// Dates. They come as ISO text without a time zone, and are shown as they were read.

const ISO = /^(\d{4})-(\d{2})(?:-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?)?$/
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

export function asTime(value) {
  const found = typeof value === 'string' ? ISO.exec(value.trim()) : null
  if (!found) return null
  const [, y, m, d, hour, minute, second] = found.map((g) => (g ? Number(g) : 0))
  const at = new Date(Date.UTC(y, m - 1, d || 1, hour, minute, second))
  return at.getUTCMonth() === m - 1 ? at : null
}

export function times(xs) {
  const out = xs.map(asTime)
  return out.length && out.every(Boolean) ? out : null
}

const day = (t) => `${t.getUTCDate()} ${MONTHS[t.getUTCMonth()]}`
const two = (n) => String(n).padStart(2, '0')

function pace(moments) {
  if (moments.some((m) => m.getUTCHours() || m.getUTCMinutes())) return 'hour'
  if (moments.length < 2 || moments.some((m) => m.getUTCDate() !== 1)) return 'day'
  const sorted = [...moments].sort((a, b) => a - b), gap = Math.min(...sorted.slice(1).map((m, i) => (m - sorted[i]) / 864e5))
  if (gap >= 360 && moments.every((m) => m.getUTCMonth() === sorted[0].getUTCMonth())) return sorted[0].getUTCMonth() === 0 ? 'year' : 'month'
  return gap >= 89 ? 'quarter' : gap >= 28 ? 'month' : 'day'
}

/** A short label for each x, with a second line where the year or the day changes. */
export function xLabels(xs) {
  const moments = times(xs)
  if (!moments) return xs.map((x) => [word(x), ''])
  const rhythm = pace(moments), years = new Set(moments.map((m) => m.getUTCFullYear())).size > 1
  const days = new Set(moments.map((m) => m.toISOString().slice(0, 10))).size > 1
  let last = null
  return moments.map((m) => {
    const year = String(m.getUTCFullYear())
    if (rhythm === 'year') return [year, '']
    const month = MONTHS[m.getUTCMonth()]
    const main = rhythm === 'hour' ? `${two(m.getUTCHours())}:${two(m.getUTCMinutes())}` : rhythm === 'month' ? month : rhythm === 'quarter' ? `${month}-${MONTHS[(m.getUTCMonth() + 2) % 12]}` : day(m)
    const turn = rhythm === 'hour' ? day(m) : year
    const sub = rhythm === 'hour' ? (days ? turn : '') : years || rhythm !== 'day' ? year : ''
    const out = [main, turn !== last ? sub : '']
    last = turn
    return out
  })
}

/** The whole date, for a tooltip or a table. */
export function longLabel(x, xs = [x]) {
  const t = asTime(x)
  if (!t) return word(x)
  const rhythm = pace(times(xs) || [t]), year = t.getUTCFullYear(), month = MONTHS[t.getUTCMonth()]
  if (rhythm === 'year') return String(year)
  if (rhythm === 'month') return `${month} ${year}`
  if (rhythm === 'quarter') return `${month} to ${MONTHS[(t.getUTCMonth() + 2) % 12]} ${year}`
  return `${day(t)} ${year}${rhythm === 'hour' ? `, ${two(t.getUTCHours())}:${two(t.getUTCMinutes())}` : ''}`
}

export function word(x) {
  if (x === null || x === undefined || x === '') return '(blank)'
  if (typeof x === 'boolean') return x ? 'Yes' : 'No'
  if (typeof x === 'number') return Number.isInteger(x) && x >= 1000 && x < 3000 ? String(x) : full(x)
  return String(x).split(/\s+/).join(' ').trim()
}

/** One cell of a table. */
export function cell(value, kind, unit = '', places = 0) {
  if (value === null || value === undefined) return ''
  if (kind === 'number') return typeof value === 'number' ? full(value, unit, { places }) : /^-?\d+(\.\d+)?$/.test(value) ? group(value) : String(value)
  if (kind === 'date' || kind === 'time') {
    const t = asTime(value)
    return t ? `${day(t)} ${t.getUTCFullYear()}${kind === 'time' && (t.getUTCHours() || t.getUTCMinutes()) ? `, ${two(t.getUTCHours())}:${two(t.getUTCMinutes())}` : ''}` : String(value)
  }
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  return typeof value === 'number' ? full(value) : String(value)
}
