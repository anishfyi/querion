// One question with its answer: first while it is being made, then as it stays.
import { h, fill, icon, mark, copy, say, sure, toast, bytes } from './dom.js'
import { follow, post } from './api.js'
import { state } from './state.js'
import { prose } from './words.js'
import { chart } from './chart.js'
import { grid, unitsOf } from './table.js'
import { link, open, time } from './proof.js'

const MAKES = { slides: ['deck', 'Deck'], excel: ['sheet', 'Spreadsheet'], dashboard: ['board', 'Dashboard'], powerbi: ['chart', 'Power BI'] }

/** A finished or running turn. on: {ask, changed}. */
export function turn(answer, on) {
  const box = h('article', { class: 'turn', id: `turn-${answer.id}`, 'aria-label': answer.question })
  const long = answer.question.length > 110
  const head = h('h2', { class: `question${long ? ' long' : ''}` }, answer.question)
  const files = answer.sent?.length ? h('ul', { class: 'chips' }, answer.sent.map((f) => h('li', {}, h('a', { href: `/files/${f.id}`, download: '' }, icon('file', 14), f.name, h('span', { class: 'faint' }, bytes(f.size)))))) : null
  const body = h('div', { class: 'reply' })
  add(box, head, files, body)
  if (answer.status === 'working') live(answer, body, on)
  else done(answer, body, on)
  return box
}

const add = (box, ...parts) => box.append(...parts.filter(Boolean))

// While it is being made

function live(answer, body, on) {
  const words = h('span', { class: 'status-words' }, 'Thinking'), clock = h('span', { class: 'faint clock' })
  const status = h('p', { class: 'status' }, mark({ class: 'busy' }), words, clock)
  const team = h('ul', { class: 'team', hidden: true, 'aria-label': 'Helpers at work' }), text = h('div', { class: 'prose' }), charts = h('div', { class: 'charts' }), steps = h('ol', { class: 'steps', 'aria-label': 'What was read' })
  add(body, status, steps, team, text, charts)
  let said = '', waiting = false
  const began = Date.now() - (answer.at ? Math.max(0, Date.now() - answer.at * 1000) : 0)
  const tick = setInterval(() => { if (!body.isConnected) return clearInterval(tick); const s = Math.round((Date.now() - began) / 1000); clock.textContent = s >= 3 ? `${s} s` : '' }, 500)
  const helpers = new Map()

  const write = () => { waiting = false; fill(text, prose(said)); text.classList.add('typing') }
  const later = () => { if (!waiting) { waiting = true; requestAnimationFrame(write) } }
  const stop = follow(answer.id, (event) => {
    const { kind, data } = event
    if (kind === 'status') { words.textContent = event.text; say(event.text) }
    else if (kind === 'text') { if (!said) words.textContent = 'Writing'; said += event.text || ''; later() }
    else if (kind === 'correction') { said = event.text || ''; words.textContent = 'Checking the numbers'; later() }
    else if (kind === 'query' && data) step(event.text || `Read ${data.source}`, data)
    else if (kind === 'chart' && data) { charts.append(chart(data)) }
    else if (kind === 'file' && data) step(`Made ${data.name}`, null)
    else if (kind === 'agent') helper(event)
    else if (kind === 'answer') {
      clearInterval(tick)
      Object.assign(answer, data)
      done(answer, body, on)
      on.changed(answer)
      say(answer.headline || 'The answer is ready')
    }
    on.moved?.()
  }, () => { clearInterval(tick); words.textContent = 'The connection was lost. Reload the page to see the answer.'; status.classList.add('lost') })
  answer.leave = () => { stop(); clearInterval(tick) }

  function step(title, data) {
    steps.append(h('li', {}, icon('check', 14), h('span', {}, title), data && h('span', { class: 'faint' }, `${data.source ? `${data.source}, ` : ''}${data.rows.toLocaleString('en')} ${data.rows === 1 ? 'row' : 'rows'}, ${time(data.seconds)}`)))
    while (steps.children.length > 4) steps.firstChild.remove()
  }

  function helper(event) {
    const name = event.text || 'Helper', stateNow = event.data?.state || (helpers.has(name) ? 'done' : 'started')
    let row = helpers.get(name)
    if (!row) {
      row = h('li', {}, h('span', { class: 'team-mark' }), h('span', { class: 'team-name' }, name), h('span', { class: 'team-job' }, event.data?.job || ''), h('span', { class: 'team-state' }, 'at work'))
      helpers.set(name, row)
      team.append(row)
      team.hidden = false
    }
    if (stateNow !== 'started') {
      row.classList.add(stateNow === 'failed' ? 'failed' : 'done')
      row.querySelector('.team-state').textContent = stateNow === 'failed' ? 'stopped' : 'done'
    }
  }
}

// When it is done

function done(answer, body, on) {
  const text = h('div', { class: 'prose' }, prose(answer.text)), odd = answer.status !== 'done'
  link(text, answer)
  const drawn = new Set((answer.charts || []).map((c) => c.table).filter(Boolean))
  // Results that a chart already shows stay in the proof; so do the small steps on the way.
  const tables = (answer.tables || []).map((t, i) => ({ ...t, place: i })).filter((t) => !drawn.has(t.id) && t.rows.length > 1)
  const shown = answer.charts?.length ? [] : tables.slice(-1), told = /^\s*\|.+\|\s*$/m.test(answer.text || '')
  const result = (t) => {
    const name = t.title || 'Result', whole = grid(t, { few: 10, units: unitsOf(t, answer.charts), name, download: `/api/answers/${answer.id}/tables/${t.id || t.place}.csv` })
    // The answer has a table of its own already, so every column and row stays folded until somebody wants it.
    return told ? h('details', { class: 'result whole' }, h('summary', {}, `${name}, all ${t.columns.length} columns`), whole)
      : h('div', { class: 'result' }, t.title && h('h3', { class: 'result-title' }, t.title), whole)
  }
  fill(body,
    odd && answer.status !== 'unsure' && h('p', { class: `note ${answer.status}` }, icon(answer.status === 'stopped' ? 'stop' : 'warn'), { refused: 'Querion didn\u2019t do this', stopped: 'You stopped this', error: 'This didn\u2019t work' }[answer.status] || ''),
    answer.status === 'unsure' && h('p', { class: 'note unsure' }, icon('warn'), 'Querion isn\u2019t sure about this. Check the queries before you use it.'),
    text,
    (answer.charts?.length > 0) && h('div', { class: 'charts' }, answer.charts.map((c) => chart(c))),
    shown.map(result),
    files(answer), foot(answer, on), next(answer, on))
}

function files(answer) {
  return answer.files?.length ? h('ul', { class: 'files' }, answer.files.map((f) => h('li', {}, h('a', { href: `/files/${f.id}`, download: '' }, icon('file', 20), h('span', {}, h('strong', {}, f.name), h('span', { class: 'faint' }, bytes(f.size))), icon('down'))))) : null
}

function foot(answer, on) {
  const n = answer.queries?.length || 0, box = h('div', { class: 'foot' })
  const makes = (n || answer.charts?.length || answer.tables?.length) && answer.status !== 'refused' ? Object.entries(MAKES).filter(([kind]) => state.me.makes.includes(kind)) : []
  if (n) box.append(h('button', { class: 'plain proof', onclick: (e) => open(answer, null, e.currentTarget) }, `Ran ${n} ${n === 1 ? 'query' : 'queries'}${answer.seconds ? ` in ${time(answer.seconds)}` : ''}`))
  box.append(h('span', { class: 'acts' },
    h('button', { class: 'plain', onclick: () => copy(answer.text.replace(/\*\*|__|`/g, ''), 'Answer copied') }, icon('copy', 14), 'Copy'),
    makes.map(([kind, [sign, words]]) => h('button', { class: 'plain', onclick: (e) => make(kind, words, e.currentTarget, answer, on) }, icon(sign, 14), words)),
    state.me.manage && n === 1 && answer.status === 'done' && h('button', { class: 'plain', title: 'The same question will start from this query', onclick: (e) => approve(answer, e.currentTarget) }, icon('check', 14), 'Mark as right')))
  return box
}

async function make(kind, words, button, answer, on) {
  button.disabled = true
  button.classList.add('making')
  try {
    const made = await post(`/api/answers/${answer.id}/make`, { kind })
    if (made.url) {
      toast('The dashboard is saved.', { action: { words: 'Open it', run: () => state.go(made.url) } })
    } else {
      answer.files = [...(answer.files || []), made.file]
      const body = document.querySelector(`#turn-${CSS.escape(answer.id)} .reply`), old = body?.querySelector('.files'), fresh = files(answer)
      if (old) old.replaceWith(fresh)
      else body?.querySelector('.foot')?.before(fresh)
      location.assign(`/files/${made.file.id}`)       // it comes as a download, so the page stays
      toast(`${words} is ready.`)
    }
    on.moved?.()
  } catch (error) { toast(error.message, { bad: true }) } finally { button.disabled = false; button.classList.remove('making') }
}

async function approve(answer, button) {
  const { source, text } = answer.queries[0]
  if (!(await sure('Is this query right?', [`Whenever somebody asks \u201c${answer.question}\u201d, Querion will start from this query on ${source}.`, h('div', { class: 'code' }, h('pre', { tabindex: 0 }, h('code', {}, text)))], 'Yes, use it', { calm: true, no: 'Not yet' }))) return
  button.disabled = true
  try { await post(`/api/answers/${answer.id}/approve`); button.lastChild.textContent = 'Marked as right' } catch (error) { button.disabled = false; toast(error.message, { bad: true }) }
}

function next(answer, on) {
  return answer.next?.length ? h('ul', { class: 'next', 'aria-label': 'Ask next' }, answer.next.map((words) => h('li', {}, h('button', { onclick: () => on.ask(words) }, words)))) : null
}
