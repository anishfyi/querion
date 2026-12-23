// The conversation: the questions and answers of one thread, and the place to write the next one.
import { h, fill, icon, toast, bytes, calm } from './dom.js'
import { call, get, post } from './api.js'
import { state } from './state.js'
import { turn } from './answer.js'
import { dots } from './dots.js'
import * as proof from './proof.js'

const STARTERS = ['How is the business doing?', 'Revenue by week for the last 8 weeks', 'What changed since last week, and why?', 'Which 5 products sold most this month?']

export async function chat(main, id) {
  let answers = [], thread = id || '', files = [], clean = null, stuck = true
  const name = h('h1', { class: 'unseen', hidden: true }), list = h('div', { class: 'turns' }), hello = h('div', { class: 'hello' }), starters = h('div', { class: 'column starters', hidden: true })
  const box = composer()
  const page = h('div', { class: 'chat' }, h('div', { class: 'column' }, name, hello, list), h('div', { class: 'dock' }, h('div', { class: 'column' }, box.el)), starters)
  fill(main, page)

  const scroller = main
  const near = () => scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 140
  scroller.onscroll = () => { stuck = near() }
  const down = (smooth = false) => { if (stuck || smooth) scroller.scrollTo({ top: scroller.scrollHeight, behavior: smooth && !calm() ? 'smooth' : 'auto' }) }

  const on = {
    ask: (words) => ask(words),
    changed: () => { box.busy(null); state.refresh(); down() },
    moved: () => down(),
  }

  if (id) {
    try {
      const found = await get(`/api/threads/${encodeURIComponent(id)}`)
      answers = found.answers
      document.title = `${found.title} | Querion`
      fill(name, found.title)
      name.hidden = false
    } catch (error) {
      if (error.status === 404) { toast(error.message, { bad: true }); return state.go('/') }
      throw error
    }
    list.append(...answers.map((a) => turn(a, on)))
    if (answers.length) box.clear()
    const working = answers.find((a) => a.status === 'working')
    if (working) box.busy(working.id)
    requestAnimationFrame(() => { scroller.scrollTop = scroller.scrollHeight; stuck = true })
  } else {
    document.title = 'Querion'
    clean = welcome(hello, starters, ask, page)
  }
  if (matchMedia('(pointer: fine)').matches) box.focus()

  async function ask(words) {
    words = words.trim()
    if (!words) return box.focus()
    const sent = files
    try {
      const made = await post('/api/ask', { question: words, ...(thread && { thread }), ...(sent.length && { files: sent.map((f) => f.id) }) })
      proof.close(false)
      if (!thread) {
        thread = made.thread
        history.replaceState({}, '', `/c/${thread}`)
        document.title = `${words} | Querion`
        fill(name, words)
        name.hidden = false
        clean?.()
        clean = null
      }
      files = []
      box.clear()
      const answer = { id: made.id, thread, question: words, sent, status: 'working', at: Date.now() / 1000 }
      answers.push(answer)
      box.busy(made.id)
      // The question before this one no longer needs its suggestions.
      list.querySelectorAll('.next').forEach((n) => n.remove())
      const el = turn(answer, on)
      list.append(el)
      stuck = true
      down(true)
      state.refresh()
    } catch (error) {
      box.keep(words)
      toast(error.message, { bad: true })
    }
  }

  function composer() {
    let running = null
    const area = h('textarea', { rows: 1, id: 'ask', placeholder: 'Ask about your data', 'aria-label': 'Your question', autocomplete: 'off', enterkeyhint: 'send', maxlength: 8000,
      oninput: () => fit(),
      onkeydown: (e) => {
        if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && !e.altKey) { e.preventDefault(); if (!running) submit() }
        if (e.key === 'ArrowUp' && !area.value && answers.length) { e.preventDefault(); area.value = answers.at(-1).question; fit(); area.setSelectionRange(area.value.length, area.value.length) }
      },
      onpaste: (e) => { const found = [...(e.clipboardData?.files || [])]; if (found.length) { e.preventDefault(); take(found) } } })
    const pick = h('input', { type: 'file', multiple: true, hidden: true, accept: state.me.uploads.kinds.join(','), onchange: () => { take([...pick.files]); pick.value = '' } })
    const chips = h('ul', { class: 'chips', hidden: true })
    const send = h('button', { class: 'send', type: 'submit' }, 'Ask')
    const form = h('form', { class: 'composer', onsubmit: (e) => { e.preventDefault(); running ? stop() : submit() } }, chips,
      h('div', { class: 'composer-row' }, h('button', { type: 'button', class: 'square clip', 'aria-label': 'Add a CSV or Excel file', title: 'Add a CSV or Excel file', onclick: () => pick.click() }, icon('clip', 18)), pick, area, send))
    const fit = () => { area.style.height = 'auto'; area.style.height = `${Math.min(area.scrollHeight, innerHeight * 0.36)}px` }
    const submit = () => ask(area.value)

    for (const kind of ['dragover', 'drop']) main.addEventListener(kind, (e) => {
      if (![...(e.dataTransfer?.types || [])].includes('Files')) return
      e.preventDefault()
      form.classList.toggle('over', kind === 'dragover')
      if (kind === 'drop') take([...e.dataTransfer.files])
    })
    main.addEventListener('dragleave', () => form.classList.remove('over'))

    async function take(found) {
      const { size, count, kinds } = state.me.uploads
      for (const file of found) {
        if (files.length >= count) { toast(`Add at most ${count} files to one question.`, { bad: true }); break }
        if (!kinds.some((k) => file.name.toLowerCase().endsWith(k))) { toast('Querion reads CSV, TSV and Excel (.xlsx) files.', { bad: true }); continue }
        if (file.size > size) { toast(`${file.name} is larger than ${bytes(size)}.`, { bad: true }); continue }
        const chip = h('li', { class: 'loading' }, icon('file', 14), file.name, h('span', { class: 'faint' }, bytes(file.size)))
        chips.append(chip)
        chips.hidden = false
        try {
          const kept = await call(`/api/files?name=${encodeURIComponent(file.name)}`, { method: 'POST', body: file })
          files.push(kept)
          chip.classList.remove('loading')
          chip.append(h('button', { type: 'button', 'aria-label': `Remove ${file.name}`, onclick: () => { files = files.filter((f) => f !== kept); chip.remove(); chips.hidden = !chips.children.length } }, icon('close', 12)))
        } catch (error) { chip.remove(); chips.hidden = !chips.children.length; toast(error.message, { bad: true }) }
      }
      area.focus()
    }

    async function stop() {
      const id = running
      send.disabled = true
      try { await post(`/api/answers/${id}/stop`) } catch (error) { toast(error.message, { bad: true }) }
      send.disabled = false
    }

    return {
      el: form,
      focus: () => area.focus({ preventScroll: true }),
      clear: () => { area.placeholder = 'Ask a follow-up'; area.value = ''; chips.replaceChildren(); chips.hidden = true; fit() },
      keep: (words) => { if (!area.value) { area.value = words; fit() } area.focus() },
      busy: (id) => { running = id; form.classList.toggle('running', Boolean(id)); fill(send, id ? [icon('stop', 14), 'Stop'] : 'Ask'); send.disabled = false },
    }
  }

  return () => { answers.forEach((a) => a.leave?.()); clean?.(); proof.close(false); scroller.onscroll = null }
}

function welcome(place, below, ask, page) {
  page.classList.add('empty')
  const art = h('canvas', { class: 'art', 'aria-hidden': 'true' }), me = state.me
  const starters = me.starters?.length ? me.starters : STARTERS
  below.hidden = false
  fill(place, h('h1', {}, 'What do you want to know?'),
    me.sources.length ? h('p', { class: 'lead' }, `Querion reads ${names(me.sources)} for ${me.company}. It can\u2019t change anything there.`)
      : h('p', { class: 'lead' }, 'No data is connected yet. Run ', h('code', {}, 'querion setup --source'), ' in the terminal, or add a CSV or Excel file here.'))
  fill(below, h('p', { class: 'small-head', id: 'starters' }, 'Ask it something'),
    h('ul', { class: 'next', 'aria-labelledby': 'starters' }, starters.map((words) => h('li', {}, h('button', { onclick: () => ask(words) }, words)))))
  page.append(art)
  const end = dots(art)
  return () => { end(); art.remove(); place.replaceChildren(); below.replaceChildren(); below.hidden = true; page.classList.remove('empty') }
}

function names(list) {
  const shown = list.slice(0, 3), more = list.length - shown.length
  if (more) return `${shown.join(', ')} and ${more} more`
  return shown.length > 1 ? `${shown.slice(0, -1).join(', ')} and ${shown.at(-1)}` : shown[0]
}
