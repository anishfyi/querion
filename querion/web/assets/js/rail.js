// The rail on the left: earlier conversations and the other pages. On a phone it slides in.
import { h, fill, icon, mark, wordmark, toast, sure, dialog, isMac } from './dom.js'
import { patch, remove } from './api.js'
import { state } from './state.js'

export const PLACES = [
  { path: '/dashboards', words: 'Dashboards', sign: 'board' },
  { path: '/metrics', words: 'Metrics', sign: 'ruler' },
  { path: '/schedules', words: 'Schedules', sign: 'clock' },
  { path: '/sources', words: 'Sources', sign: 'source' },
  { path: '/people', words: 'People', sign: 'people', manage: true },
]
export const places = () => PLACES.filter((p) => !p.manage || state.me.manage)

export function rail({ search, ask }) {
  const list = h('div', { class: 'threads' }), nav = h('nav', { 'aria-label': 'Pages' }), wide = matchMedia('(min-width: 900px)')
  const link = (path, ...inside) => h('a', { href: path, onclick: (e) => { if (e.metaKey || e.ctrlKey || e.shiftKey) return; e.preventDefault(); open(false); state.go(path) } }, inside)
  const el = h('aside', { class: 'rail', id: 'rail', 'aria-label': 'Conversations and pages' },
    h('div', { class: 'rail-head' }, link('/', mark(), wordmark()), h('button', { class: 'square', 'aria-label': 'Close the menu', onclick: () => open(false) }, icon('close'))),
    h('div', { class: 'rail-acts' }, h('button', { class: 'new', onclick: () => { open(false); ask() } }, icon('plus'), 'New question'),
      h('button', { class: 'find', onclick: () => { open(false); search() } }, icon('search'), 'Search', h('kbd', {}, isMac ? '⌘K' : 'Ctrl K'))),
    list, nav,
    h('div', { class: 'rail-foot' }, link('/settings', h('span', { class: 'face', 'aria-hidden': 'true' }, (state.me.person.name || '?')[0].toUpperCase()), h('span', { class: 'who' }, h('strong', {}, state.me.person.name), h('span', {}, state.me.company)), icon('gear'))))
  const shade = h('div', { class: 'shade', onclick: () => open(false) })
  const bar = h('header', { class: 'bar' }, h('button', { class: 'square', 'aria-label': 'Open the menu', 'aria-controls': 'rail', 'aria-expanded': 'false', onclick: () => open(true) }, icon('menu', 20)),
    link('/', mark(), wordmark()), h('button', { class: 'square', 'aria-label': 'New question', onclick: ask }, icon('plus', 20)))

  function open(yes) {
    document.body.classList.toggle('rail-open', yes)
    bar.firstChild.setAttribute('aria-expanded', String(yes))
    el.inert = !yes && !wide.matches
    if (yes) el.querySelector('.new').focus()
  }
  wide.addEventListener('change', () => open(false))
  open(false)
  el.addEventListener('keydown', (e) => { if (e.key === 'Escape' && document.body.classList.contains('rail-open')) { open(false); bar.firstChild.focus() } })

  function draw() {
    const here = location.pathname
    fill(nav, places().map((p) => { const a = link(p.path, icon(p.sign), p.words); if (here === p.path || (p.path === '/dashboards' && here.startsWith('/d/'))) a.setAttribute('aria-current', 'page'); return a }))
    const groups = new Map()
    for (const t of state.threads) { const name = age(t.touched); groups.set(name, [...(groups.get(name) || []), t]) }
    fill(list, state.threads.length ? [...groups].map(([name, threads]) => h('section', {}, h('h2', {}, name), h('ul', {}, threads.map((t) => thread(t, here))))) : h('p', { class: 'none' }, 'Your questions will be kept here.'))
  }

  function thread(t, here) {
    const a = link(`/c/${t.id}`, h('span', { class: 'thread-title' }, t.title), t.working && h('span', { class: 'pulse', title: 'Working' }))
    if (here === `/c/${t.id}`) a.setAttribute('aria-current', 'page')
    return h('li', {}, a, h('button', { class: 'more', 'aria-label': `Rename or delete: ${t.title}`, onclick: () => edit(t) }, icon('more')))
  }

  function edit(t) {
    const field = h('input', { value: t.title, maxlength: 200, 'aria-label': 'Name' })
    const save = async (e) => { e.preventDefault(); try { await patch(`/api/threads/${t.id}`, { title: field.value }); box.close(); state.refresh() } catch (error) { toast(error.message, { bad: true }) } }
    const box = dialog('This conversation', h('form', { onsubmit: save }, h('label', {}, 'Name', field), h('div', { class: 'dialog-acts' }, h('button', { type: 'button', class: 'button danger', onclick: async () => {
      box.close()
      if (!(await sure('Delete this conversation?', 'Its answers and the files that belong to it are deleted too. Saved dashboards stay.', 'Delete'))) return
      try { await remove(`/api/threads/${t.id}`); if (location.pathname === `/c/${t.id}`) state.go('/'); state.refresh() } catch (error) { toast(error.message, { bad: true }) }
    } }, 'Delete'), h('button', { class: 'button gold' }, 'Save'))))
    field.select()
  }
  return { el, bar, shade, draw, open }
}

function age(seconds) {
  const midnight = new Date().setHours(0, 0, 0, 0), t = seconds * 1000
  return t >= midnight ? 'Today' : t >= midnight - 864e5 ? 'Yesterday' : t >= midnight - 6 * 864e5 ? 'This week' : t >= midnight - 30 * 864e5 ? 'This month' : 'Earlier'
}
