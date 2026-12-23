// Finds a conversation, a page or an action from the keyboard.
import { h, fill, icon, isMac } from './dom.js'
import { get } from './api.js'
import { state } from './state.js'
import { places } from './rail.js'

export function palette(actions) {
  if (document.querySelector('dialog[open]')) return
  const from = document.activeElement
  const input = h('input', { type: 'search', placeholder: 'Find a question or a page', 'aria-label': 'Find', role: 'combobox', 'aria-expanded': 'true', 'aria-controls': 'found', 'aria-autocomplete': 'list', autocomplete: 'off', spellcheck: 'false' })
  const list = h('ul', { id: 'found', role: 'listbox', 'aria-label': 'Results' })
  const box = h('dialog', { class: 'palette', 'aria-label': 'Find' }, h('div', { class: 'palette-head' }, icon('search', 18), input), list)
  let shown = [], at = 0, timer = 0, asked = 0
  const go = (path) => ({ run: () => state.go(path) })

  function draw(threads) {
    const words = input.value.trim().toLowerCase(), has = (t) => !words || t.toLowerCase().includes(words)
    const pages = [...places(), { path: '/settings', words: 'Settings', sign: 'gear' }].filter((p) => has(p.words)).map((p) => ({ words: p.words, sign: p.sign, kind: 'Page', ...go(p.path) }))
    const acts = actions.filter((a) => has(a.words)).map((a) => ({ kind: 'Action', ...a }))
    const old = threads.slice(0, 8).map((t) => ({ words: t.title, sign: 'search', kind: 'Question', ...go(`/c/${t.id}`) }))
    const fresh = words ? [{ words: `Ask: ${input.value.trim()}`, sign: 'up', kind: 'New', run: () => state.ask(input.value.trim()) }] : []
    shown = words ? [...old, ...pages, ...acts, ...fresh] : [...acts, ...pages, ...old]
    at = 0
    fill(list, shown.map((s, i) => h('li', { role: 'option', id: `found-${i}`, 'aria-selected': 'false', onclick: () => pick(i), onpointermove: () => i !== at && move(i) }, icon(s.sign), h('span', {}, s.words), h('small', {}, s.kind))))
    move(0)
  }
  function move(i) {
    if (!shown.length) return
    list.children[at]?.setAttribute('aria-selected', 'false')
    at = (i + shown.length) % shown.length
    list.children[at].setAttribute('aria-selected', 'true')
    list.children[at].scrollIntoView({ block: 'nearest' })
    input.setAttribute('aria-activedescendant', `found-${at}`)
  }
  function pick(i) { const chosen = shown[i]; box.close(); chosen?.run() }

  input.addEventListener('input', () => {
    draw(state.threads.filter((t) => t.title.toLowerCase().includes(input.value.trim().toLowerCase())))
    clearTimeout(timer)
    const words = input.value.trim(), mine = ++asked
    if (words.length > 1) timer = setTimeout(async () => { try { const found = await get(`/api/threads?q=${encodeURIComponent(words)}`); if (mine === asked && box.open) draw(found.threads) } catch { /* the list on the page is enough */ } }, 160)
  })
  box.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); move(at + 1) } else if (e.key === 'ArrowUp') { e.preventDefault(); move(at - 1) } else if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); pick(at) }
  })
  box.addEventListener('click', (e) => { if (e.target === box) box.close() })
  box.addEventListener('close', () => { box.remove(); if (document.activeElement === document.body) from?.focus?.() })
  document.body.append(box)
  draw(state.threads)
  box.showModal()
  input.focus()
}

export const KEYS = [
  [isMac ? '⌘ K' : 'Ctrl K', 'Find a question or a page'], ['/', 'Go to the question field'], ['N', 'New question'], ['E', 'Show how the last answer was found'],
  ['↑', 'In an empty field: your last question again'], ['Shift Enter', 'New line in a question'], ['Esc', 'Close what is open, or stop the answer'], ['?', 'Show these keys'],
]
