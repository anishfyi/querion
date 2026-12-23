// Small helpers to build the page. Everything that comes from data goes in as text, never as HTML.

const SVG = 'http://www.w3.org/2000/svg'
const SHAPES = new Set(['svg', 'g', 'path', 'rect', 'circle', 'line', 'polyline', 'polygon', 'text', 'tspan', 'defs', 'clipPath', 'title'])

/** h('button', {class: 'x', onclick: f}, 'Words', child) */
export function h(tag, props, ...children) {
  const el = SHAPES.has(tag) ? document.createElementNS(SVG, tag) : document.createElement(tag)
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue
    if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2), value)
    else if (key === 'style') for (const [name, v] of Object.entries(value)) el.style.setProperty(name, v)
    else if (key === 'value' || key === 'checked' || key === 'disabled' || key === 'hidden' || key === 'indeterminate') el[key] = value
    else if (key === 'data') Object.assign(el.dataset, value)
    else el.setAttribute(key, value === true ? '' : String(value))
  }
  add(el, children)
  return el
}

export function add(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue
    el.append(child instanceof Node ? child : document.createTextNode(String(child)))
  }
  return el
}

export function fill(el, ...children) {
  el.replaceChildren()
  return add(el, children)
}

const PATHS = {
  plus: 'M8 3v10M3 8h10', search: 'M7 11.5a4.5 4.5 0 1 0 0-9 4.5 4.5 0 0 0 0 9ZM10.3 10.3 14 14', close: 'M4 4l8 8M12 4l-8 8',
  menu: 'M2.5 5h11M2.5 11h11', up: 'M8 13V3.5M3.8 7.5 8 3.3l4.2 4.2', stop: 'M4.5 4.5h7v7h-7z', clip: 'M12.5 7.2 7.6 12a2.9 2.9 0 0 1-4.1-4.1l5.3-5.2a1.9 1.9 0 0 1 2.7 2.7L6.300 10.500a.9.9 0 0 1-1.300-1.300l4.500-4.400',
  copy: 'M5.500 5.500V3h7.500v7.500h-2.500M3 5.500h7.500V13H3z', check: 'M3 8.500 6.500 12 13 4.500', down: 'M8 3v9.500M3.800 8.500 8 12.700l4.200-4.200',
  chart: 'M3 13V7.500M8 13V3M13 13V9.500', board: 'M2.500 3h11v10h-11zM2.500 7h11M7 7v6', ruler: 'M2.500 10.500 10.500 2.500l3 3-8 8zM6 7l1.500 1.500M8 5l1 1M4 9l1 1',
  clock: 'M8 13.500a5.500 5.500 0 1 0 0-11 5.500 5.500 0 0 0 0 11ZM8 5v3.300l2.200 1.300', people: 'M6 7.500a2.300 2.300 0 1 0 0-4.600 2.300 2.300 0 0 0 0 4.600ZM1.800 13c.2-2.500 1.900-3.800 4.200-3.800s4 1.300 4.200 3.800M10.500 3.200a2.200 2.200 0 0 1 0 4.100M12 9.600c1.400.5 2.200 1.700 2.300 3.400',
  source: 'M8 6c3 0 5-.8 5-1.900S11 2.300 8 2.300 3 3 3 4.100 5 6 8 6ZM3 4.100v7.800c0 1.100 2 1.900 5 1.900s5-.8 5-1.900V4.100M3 8c0 1.100 2 1.900 5 1.900S13 9.100 13 8', gear: 'M8 10a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM8 2v1.700M8 12.300V14M14 8h-1.700M3.700 8H2M12.200 3.800 11 5M5 11l-1.200 1.200M12.200 12.200 11 11M5 5 3.800 3.800',
  sheet: 'M3 2.500h10v11H3zM3 6h10M3 9.700h10M7 6v7.500', deck: 'M2.500 3h11v7.500h-11zM8 10.500V13M5.500 13.500h5', table: 'M2.500 3.500h11v9h-11zM2.500 6.500h11M6.200 6.500v6', bolt: 'M9 2 3.500 9H8l-1 5 5.500-7H8z',
  more: 'M3.500 8h.01M8 8h.01M12.500 8h.01', link: 'M6.700 9.300l2.600-2.600M7.300 4.700l1.400-1.400a2.700 2.700 0 0 1 3.900 3.900l-1.400 1.400M8.700 11.300l-1.400 1.400a2.700 2.700 0 0 1-3.900-3.900l1.400-1.400', refresh: 'M13 8a5 5 0 1 1-1.500-3.600L13 6M13 2.700V6H9.700',
  warn: 'M8 2.500 14 13H2zM8 6.500v3M8 11.200v.01', file: 'M4 2.500h5l3 3v8H4zM9 2.500v3h3', pencil: 'M3 13l.7-2.900 7-7 2.200 2.200-7 7z', bin: 'M3 4.500h10M6.500 4.500V3h3v1.500M4.500 4.500l.6 8.500h5.800l.6-8.500', out: 'M6.500 3H3v10h3.500M7 8h6.500M11 5.500 13.500 8 11 10.500', half: 'M8 13.500a5.500 5.500 0 1 0 0-11 5.500 5.500 0 0 0 0 11ZM8 2.500v11',
}

export function icon(name, size = 16) {
  return h('svg', { viewBox: '0 0 16 16', width: size, height: size, class: `icon icon-${name}`, 'aria-hidden': 'true' }, h('path', { d: PATHS[name] || '' }))
}

/** Querion's mark: a round letter Q cut into three columns. The last one is gold. */
export function mark(props = {}) {
  return h('svg', { viewBox: '0 0 97 97', 'aria-hidden': 'true', ...props, class: `mark ${props.class || ''}` },
    h('path', { class: 'loop', d: 'M41.3 87.84A43 43 0 1 1 86.92 54.58L76.62 52.39A33.7 33.7 0 1 0 41.87 79.69Z' }),
    h('path', { class: 'loop inner', d: 'M36.84 78.1A30.5 30.5 0 1 1 67.43 32.81L52.29 41.55A18 18 0 1 0 37.5 68.72Z' }),
    h('circle', { class: 'dot-gold', cx: 81.77, cy: 81.77, r: 13 }))
}

/** The name in its own letters, with the gold dot of the mark as the tail of the Q. */
export function wordmark() {
  return h('svg', { class: 'word', viewBox: '-1 -4 212.9 71.1', role: 'img', 'aria-label': 'Querion' },
    h('path', { d: 'M18.76 66.70L16.36 66.70Q8.48 66.70 4.24 61.93Q0.00 57.16 0.00 47.57L0.00 19.33Q0.00 9.54 4.24 4.77Q8.48 -0.00 16.36 -0.00Q24.28 -0.00 28.55 4.77Q32.82 9.54 32.82 19.33L32.82 42.07L25.14 45.30L25.14 19.73Q25.14 13.16 22.92 10.22Q20.69 7.27 16.36 7.27Q12.13 7.27 9.91 10.22Q7.68 13.16 7.68 19.73L7.68 47.07Q7.68 53.54 9.91 56.48Q12.13 59.43 16.36 59.43L18.16 59.43ZM51.89 66.70Q47.21 66.70 45.31 63.73Q43.42 60.76 43.42 54.37L43.42 18.32Q43.42 17.33 44.21 17.33L50.24 17.33Q51.02 17.33 51.02 18.32L51.02 53.89Q51.02 57.28 51.81 58.42Q52.60 59.55 54.41 59.55Q56.76 59.55 58.94 57.74Q61.12 55.93 63.11 52.83L63.96 58.52Q61.40 62.06 58.32 64.38Q55.23 66.70 51.89 66.70ZM63.85 66.10Q63.20 66.10 63.00 65.16Q62.80 63.14 62.63 60.36Q62.46 57.57 62.46 56.08L61.83 55.10L61.83 18.32Q61.83 17.33 62.68 17.33L68.65 17.33Q69.43 17.33 69.43 18.32L69.43 53.97Q69.43 58.05 69.51 60.74Q69.59 63.43 69.73 64.96Q69.83 66.10 69.05 66.10ZM91.44 66.70Q84.44 66.70 81.10 62.50Q77.75 58.30 77.75 49.50L77.75 32.93Q77.75 24.58 81.14 20.66Q84.53 16.73 91.09 16.73Q97.67 16.73 101.06 20.77Q104.46 24.80 104.46 32.85L104.46 42.58Q104.46 43.47 103.68 43.47L85.35 43.47L85.35 49.57Q85.35 54.95 86.77 57.36Q88.20 59.77 91.46 59.77Q94.25 59.77 95.56 58.20Q96.86 56.63 96.71 53.46Q96.51 52.42 97.35 52.42L103.08 52.42Q103.81 52.42 103.81 53.25Q104.02 59.82 100.82 63.26Q97.62 66.70 91.44 66.70ZM85.35 37.07L96.91 37.07L96.91 32.49Q96.91 27.77 95.54 25.69Q94.17 23.61 91.11 23.61Q88.14 23.61 86.74 25.74Q85.35 27.86 85.35 32.49ZM111.72 66.10Q110.98 66.10 110.98 65.16L110.98 29.46Q110.98 25.38 110.93 22.69Q110.88 20.00 110.68 18.47Q110.58 17.33 111.32 17.33L116.71 17.33Q117.29 17.33 117.41 18.27Q117.61 20.19 117.81 23.00Q118.01 25.80 118.01 27.35L118.58 28.33L118.58 65.16Q118.58 66.10 117.79 66.10ZM117.94 31.49L117.41 24.39Q118.61 22.53 120.17 20.78Q121.74 19.03 123.61 17.88Q125.47 16.73 127.59 16.73Q128.55 16.73 129.18 16.87Q129.58 16.98 129.73 17.29Q129.88 17.60 129.88 18.12Q129.88 19.94 129.83 21.65Q129.78 23.37 129.57 25.25Q129.46 26.02 128.84 25.92Q128.33 25.72 127.77 25.67Q127.21 25.62 126.49 25.62Q124.41 25.62 122.02 27.20Q119.64 28.78 117.94 31.49ZM134.92 66.10Q134.18 66.10 134.18 65.16L134.18 18.27Q134.18 17.33 134.92 17.33L141.04 17.33Q141.78 17.33 141.78 18.27L141.78 65.16Q141.78 66.10 141.04 66.10ZM163.54 66.70Q156.62 66.70 153.23 62.67Q149.84 58.63 149.84 50.39L149.84 33.10Q149.84 24.80 153.23 20.77Q156.62 16.73 163.54 16.73Q170.49 16.73 173.86 20.77Q177.23 24.80 177.23 33.10L177.23 50.39Q177.23 58.63 173.86 62.67Q170.49 66.70 163.54 66.70ZM163.54 59.55Q166.78 59.55 168.23 57.40Q169.67 55.25 169.67 50.29L169.67 33.30Q169.67 28.24 168.23 26.03Q166.78 23.82 163.54 23.82Q160.33 23.82 158.89 26.03Q157.44 28.24 157.44 33.30L157.44 50.29Q157.44 55.25 158.92 57.40Q160.39 59.55 163.54 59.55ZM204.06 66.10Q203.27 66.10 203.27 65.16L203.27 29.75Q203.27 26.67 202.34 25.24Q201.40 23.82 199.37 23.82Q197.50 23.82 195.44 25.32Q193.38 26.82 191.09 29.68L190.33 24.20Q193.15 20.64 196.08 18.69Q199.02 16.73 202.44 16.73Q206.63 16.73 208.75 19.75Q210.87 22.77 210.87 29.06L210.87 65.16Q210.87 66.10 210.09 66.10ZM184.93 66.10Q184.15 66.10 184.15 65.16L184.15 29.46Q184.15 25.38 184.10 22.69Q184.05 20.00 183.85 18.47Q183.75 17.33 184.49 17.33L189.63 17.33Q190.48 17.33 190.58 18.27Q190.88 20.13 191.03 22.97Q191.18 25.80 191.18 27.35L191.74 28.33L191.74 65.16Q191.74 66.10 190.96 66.10Z' }), h('circle', { class: 'dot-gold', cx: 33.42, cy: 61.1, r: 5.6 }), h('circle', { cx: 137.96, cy: 3.3, r: 5.6 }))
}

/** Tells a screen reader something, without moving the focus. */
export function say(words) {
  const place = document.getElementById('says')
  if (!place) return
  place.textContent = ''
  requestAnimationFrame(() => { place.textContent = words })
}

let toastTimer = 0
/** A short note at the bottom. Errors stay longer. */
export function toast(words, { bad = false, action = null } = {}) {
  document.querySelector('.toast')?.remove()
  clearTimeout(toastTimer)
  const note = h('div', { class: `toast${bad ? ' bad' : ''}`, role: bad ? 'alert' : 'status' }, h('span', {}, words),
    action && h('button', { class: 'plain', onclick: () => { note.remove(); action.run() } }, action.words))
  document.body.append(note)
  toastTimer = setTimeout(() => note.remove(), bad || action ? 8000 : 3200)
}

export async function copy(text, done = 'Copied') {
  try {
    await navigator.clipboard.writeText(text)
  } catch {                             // plain http on another computer has no clipboard, so use the old way
    const area = h('textarea', { class: 'unseen', value: text })
    document.body.append(area)
    area.select()
    const worked = document.execCommand('copy')
    area.remove()
    if (!worked) return toast('The browser refused to copy. Select the text and copy it yourself.', { bad: true })
  }
  toast(done)
}

/** A modal window. It closes with Escape, with a click outside, and with the button. */
export function dialog(title, content, { wide = false, onclose = null } = {}) {
  const from = document.activeElement
  const box = h('dialog', { class: `dialog${wide ? ' wide' : ''}`, 'aria-labelledby': 'dialog-title' },
    h('div', { class: 'dialog-head' }, h('h2', { id: 'dialog-title' }, title), h('button', { class: 'square', 'aria-label': 'Close', onclick: () => box.close() }, icon('close'))),
    h('div', { class: 'dialog-body' }, content))
  box.addEventListener('click', (e) => { if (e.target === box) box.close() })
  box.addEventListener('close', () => { box.remove(); onclose?.(); from?.focus?.() })
  document.body.append(box)
  box.showModal()
  return box
}

/** Asks before something is lost, or before it counts for everyone (calm). */
export function sure(title, words, yes, { calm = false, no = 'Keep it' } = {}) {
  return new Promise((resolve) => {
    let answer = false
    const box = dialog(title, [...[words].flat().map((w) => (typeof w === 'string' ? h('p', {}, w) : w)), h('div', { class: 'dialog-acts' },
      h('button', { class: 'button', onclick: () => box.close() }, no),
      h('button', { class: `button ${calm ? 'gold' : 'danger'}`, onclick: () => { answer = true; box.close() } }, yes))], { onclose: () => resolve(answer) })
  })
}

export const isMac = /mac|iphone|ipad/i.test(navigator.userAgentData?.platform || navigator.platform || '')
export const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches

export function when(seconds) {
  const then = new Date(seconds * 1000), now = new Date()
  const days = Math.round((new Date(now).setHours(0, 0, 0, 0) - new Date(then).setHours(0, 0, 0, 0)) / 864e5)
  const time = then.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
  if (days === 0) return time
  if (days === 1) return `yesterday, ${time}`
  return then.toLocaleDateString([], { day: 'numeric', month: 'short', ...(then.getFullYear() !== now.getFullYear() && { year: 'numeric' }) })
}

export function bytes(size) {
  return size < 1024 ? `${size} bytes` : size < 1048576 ? `${Math.round(size / 1024)} KB` : `${(size / 1048576).toFixed(1)} MB`
}
