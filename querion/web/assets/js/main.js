// Starts the page, and moves between its places without loading it again.
import { h, fill, dialog, toast } from './dom.js'
import { call, get, post, setToken } from './api.js'
import { state } from './state.js'
import { useIndian } from './figures.js'
import { rail } from './rail.js'
import { palette, KEYS } from './palette.js'
import { chat } from './chat.js'
import * as pages from './pages.js'
import * as proof from './proof.js'

const app = document.getElementById('app'), main = h('main', { id: 'main', tabindex: -1 })
let leave = null, turnNo = 0, side = null

const ROUTES = [
  [/^\/$/, () => chat(main)], [/^\/c\/([\w-]+)$/, (id) => chat(main, id)], [/^\/d\/([\w-]+)$/, (id) => pages.dashboard(main, id)],
  [/^\/dashboards$/, () => pages.dashboards(main)], [/^\/metrics$/, () => pages.metrics(main)], [/^\/schedules$/, () => pages.schedules(main)],
  [/^\/sources$/, () => pages.sources(main)], [/^\/people$/, () => pages.people(main)], [/^\/settings$/, () => pages.settings(main)],
]

async function show() {
  const mine = ++turnNo
  leave?.()
  leave = null
  proof.close(false)
  main.scrollTop = 0
  side.draw()
  for (const [pattern, page] of ROUTES) {
    const found = pattern.exec(location.pathname)
    if (!found) continue
    try {
      const end = await page(...found.slice(1))
      if (mine === turnNo) leave = end || null
      else end?.()
    } catch (error) {
      if (mine === turnNo) pages.trouble(main, error, show)
    }
    return
  }
  pages.trouble(main, new Error('There is nothing at this address.'))
}

state.go = (path) => {
  if (path !== location.pathname) history.pushState({}, '', path)
  show().then(() => { if (!main.contains(document.activeElement)) main.focus({ preventScroll: true }) })
}
state.refresh = async () => {
  try { state.threads = (await get('/api/threads')).threads; side.draw() } catch { /* the list is shown again with the next answer */ }
}
state.ask = async (words) => {
  try { const made = await post('/api/ask', { question: words }); state.refresh(); state.go(`/c/${made.thread}`) } catch (error) { toast(error.message, { bad: true }) }
}
state.theme = (name) => {
  if (name === 'auto') { delete document.documentElement.dataset.theme; localStorage.removeItem('querion-theme') }
  else { document.documentElement.dataset.theme = name; localStorage.setItem('querion-theme', name) }
  dispatchEvent(new Event('querion-theme'))
}

const fresh = () => { if (location.pathname === '/') document.getElementById('ask')?.focus(); else state.go('/') }
const keys = () => dialog('Keys', h('dl', { class: 'keys' }, KEYS.map(([key, words]) => h('div', {}, h('dt', {}, h('kbd', {}, key)), h('dd', {}, words)))))
const ACTIONS = [
  { words: 'New question', sign: 'plus', run: fresh },
  { words: 'Use the light theme', sign: 'half', run: () => state.theme('light') }, { words: 'Use the dark theme', sign: 'half', run: () => state.theme('dark') }, { words: 'Follow the theme of this device', sign: 'half', run: () => state.theme('auto') },
  { words: 'Show the keys', sign: 'more', run: keys },
]

addEventListener('popstate', show)
addEventListener('keydown', (e) => {
  const find = (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k'
  if (find) e.preventDefault()
  if (!state.me) return                                   // the page doesn't know yet who is here
  if (find) return palette(ACTIONS)
  if (document.querySelector('dialog[open]') || e.metaKey || e.ctrlKey || e.altKey) return
  const field = e.target.closest?.('input, textarea, select, [contenteditable]')
  if (e.key === 'Escape') {
    if (document.getElementById('proof')) return proof.close()
    if (document.querySelector('.composer.running')) return document.querySelector('.composer .send').click()
    return field?.blur()
  }
  if (field) return
  if (e.key === '/') { e.preventDefault(); const ask = document.getElementById('ask'); ask ? ask.focus() : state.go('/') }
  else if (e.key === 'n') { e.preventDefault(); fresh() }
  else if (e.key === '?') keys()
  else if (e.key === 'e') [...document.querySelectorAll('.proof')].at(-1)?.click()
})

async function start() {
  try {
    state.me = await get('/api/me')
  } catch (error) {
    if (error.status !== 401) fill(app, h('main', { class: 'lost' }, h('h1', {}, 'Querion isn\u2019t answering'), h('p', {}, error.message), h('button', { class: 'button gold', onclick: () => location.reload() }, 'Try again')))
    return
  }
  setToken(state.me.csrf)
  useIndian(state.me.numbers === 'indian')
  side = rail({ search: () => palette(ACTIONS), ask: fresh })
  fill(app, side.bar, side.el, side.shade, main)
  await Promise.all([state.refresh(), document.fonts?.ready])
  await show()
}

state.out = async () => { try { await call('/logout', { method: 'POST' }) } finally { location.assign('/login') } }
start()
