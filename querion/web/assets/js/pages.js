// Dashboards, metrics, schedules, people, sources and settings.
import { h, fill, icon, toast, dialog, sure, copy, when } from './dom.js'
import { get, post, patch, remove } from './api.js'
import { state } from './state.js'
import { chart } from './chart.js'
import { grid } from './table.js'
import { block } from './words.js'
import { KEYS } from './palette.js'
import * as proof from './proof.js'

const APPS = { slack: 'Slack', telegram: 'Telegram', whatsapp: 'WhatsApp', teams: 'Microsoft Teams', imessage: 'iMessage', discord: 'Discord', call: 'FaceTime', web: 'Web' }
const KINDS = { postgres: 'Postgres', redshift: 'Redshift', mysql: 'MySQL', sqlite: 'SQLite', duckdb: 'DuckDB', files: 'Files', csv: 'CSV files', excel: 'Excel files', bigquery: 'BigQuery', snowflake: 'Snowflake', sqlserver: 'SQL Server', clickhouse: 'ClickHouse', databricks: 'Databricks', sheets: 'Google Sheets', stripe: 'Stripe', shopify: 'Shopify', hubspot: 'HubSpot', razorpay: 'Razorpay', analytics: 'Google Analytics', http: 'Web API', mcp: 'MCP server' }

function frame(main, title, lead, ...content) {
  document.title = `${title} | Querion`
  const page = h('div', { class: 'page' }, h('header', { class: 'page-head' }, h('h1', {}, title), lead && h('p', { class: 'lead' }, lead)), content)
  fill(main, page)
  return page
}

const empty = (title, words, ...more) => h('div', { class: 'empty-note' }, h('h2', {}, title), h('p', {}, words), more)
const tell = (error) => toast(error.message, { bad: true })

export function trouble(main, error, again = null) {
  const missing = error.status === 503
  frame(main, missing ? 'Not running yet' : 'That didn\u2019t work', error.message, again && !missing && h('button', { class: 'button', onclick: again }, 'Try again'))
}

/** Asks the server, and shows a calm note when that part of Querion isn't running. */
async function part(main, title, path) {
  try { return await get(path) } catch (error) {
    if (error.status !== 503) throw error
    frame(main, title, null, empty('Not running yet', error.message))
    return null
  }
}

// Dashboards

export async function dashboards(main) {
  const { dashboards: all } = await get('/api/dashboards')
  frame(main, 'Dashboards', 'Saved answers that run their queries again when you open them.',
    all.length ? h('ul', { class: 'rows' }, all.map((d) => h('li', {}, h('a', { href: `/d/${d.id}`, class: 'row-main', onclick: (e) => { if (e.metaKey || e.ctrlKey) return; e.preventDefault(); state.go(`/d/${d.id}`) } }, h('strong', {}, d.title),
      h('span', { class: 'faint' }, `${d.tiles} ${d.tiles === 1 ? 'tile' : 'tiles'}, saved ${when(d.touched)}${d.mine ? '' : ` by ${d.by}`}`)), d.shared && h('span', { class: 'tag' }, 'Shared'))))
      : empty('No dashboards yet', 'Ask a question, then press Dashboard under the answer. It is saved here with its queries.'))
}

export async function dashboard(main, id) {
  const d = await get(`/api/dashboards/${encodeURIComponent(id)}`)
  const asOf = h('span', { class: 'faint' }), tiles = h('div', { class: `tiles${d.tiles.length === 1 ? ' one' : ''}` })
  const refresh = h('button', { class: 'plain', onclick: () => load() }, icon('refresh', 14), 'Refresh')
  const page = frame(main, d.title, null, tiles)
  const acts = h('div', { class: 'page-acts' }, asOf, refresh)
  page.querySelector('.page-head').append(acts)
  if (d.mine) {
    const share = h('input', { type: 'checkbox', role: 'switch', checked: d.shared, onchange: async () => {
      try { await patch(`/api/dashboards/${d.id}`, { shared: share.checked }); toast(share.checked ? 'Everyone who can sign in can open it. They see only what their role allows.' : 'Only you can open it now.') } catch (error) { share.checked = !share.checked; tell(error) }
    } })
    acts.append(h('label', { class: 'switch' }, share, 'Shared'), h('button', { class: 'plain', onclick: () => copy(location.href, 'Link copied') }, icon('link', 14), 'Copy link'), h('button', { class: 'plain', onclick: edit }, icon('pencil', 14), 'Edit'))
  } else acts.prepend(h('span', { class: 'faint' }, `By ${d.by}.`))
  let loaded = 0
  const places = d.tiles.map((t) => { const el = h('section', { class: 'tile', 'aria-busy': 'true' }, h('div', { class: 'tile-wait' }, h('span', { class: 'chart-title' }, t.title), h('span', { class: 'shimmer' }))); tiles.append(el); return el })

  async function load() {
    refresh.disabled = true
    places.forEach((p) => p.classList.add('stale'))
    await Promise.all(d.tiles.map(async (t, i) => {
      let made
      try { made = await get(`/api/dashboards/${d.id}/tiles/${i}`) } catch (error) { made = { title: t.title, error: error.message } }
      const place = places[i]
      place.classList.remove('stale')
      place.removeAttribute('aria-busy')
      if (made.error) return fill(place, h('p', { class: 'chart-title' }, made.title), h('p', { class: 'note' }, icon('warn'), made.error))
      const one = { queries: [{ source: made.table.source, text: made.table.query, rows: made.table.count, seconds: made.table.seconds, table: made.table.id }], tables: [made.table], notes: [] }
      fill(place, made.chart ? chart(made.chart, { compact: true }) : [h('p', { class: 'chart-title' }, made.title), grid(made.table, { few: 8, name: made.title })],
        h('button', { class: 'plain small tile-proof', onclick: (e) => proof.open(one, null, e.currentTarget) }, `${made.table.source}, ${made.table.count.toLocaleString('en')} rows`))
    }))
    loaded = Date.now()
    asOf.textContent = `As of ${when(loaded / 1000)}`
    refresh.disabled = false
  }

  function edit() {
    const name = h('input', { value: d.title, maxlength: 200 }), order = d.tiles.map((t, i) => ({ ...t, i }))
    const list = h('ol', { class: 'sorting' })
    const draw = () => fill(list, order.map((t, k) => h('li', {}, h('span', {}, t.title),
      h('button', { type: 'button', class: 'square', 'aria-label': `Move ${t.title} up`, disabled: k === 0, onclick: () => { order.splice(k - 1, 0, order.splice(k, 1)[0]); draw() } }, icon('up')),
      h('button', { type: 'button', class: 'square', 'aria-label': `Move ${t.title} down`, disabled: k === order.length - 1, onclick: () => { order.splice(k + 1, 0, order.splice(k, 1)[0]); draw() } }, icon('down')),
      h('button', { type: 'button', class: 'square', 'aria-label': `Remove ${t.title}`, disabled: order.length === 1, onclick: () => { order.splice(k, 1); draw() } }, icon('bin')))))
    draw()
    const box = dialog('Edit the dashboard', h('form', { onsubmit: async (e) => { e.preventDefault(); try { await patch(`/api/dashboards/${d.id}`, { title: name.value, tiles: order.map((t) => t.i) }); box.close(); state.go(location.pathname) } catch (error) { tell(error) } } },
      h('label', {}, 'Name', name), h('p', { class: 'label' }, 'Tiles'), list,
      h('div', { class: 'dialog-acts' }, h('button', { type: 'button', class: 'button danger', onclick: async () => { box.close(); if (await sure('Delete this dashboard?', 'People who have its link can no longer open it.', 'Delete')) { try { await remove(`/api/dashboards/${d.id}`); state.go('/dashboards') } catch (error) { tell(error) } } } }, 'Delete'), h('button', { class: 'button gold' }, 'Save'))))
  }

  load()
  // A dashboard that was left open gets fresh numbers when somebody looks at it again.
  const look = () => { if (document.visibilityState === 'visible' && loaded && Date.now() - loaded > 5 * 60000) load() }
  document.addEventListener('visibilitychange', look)
  return () => document.removeEventListener('visibilitychange', look)
}

// Metrics

const DRAFTS = { metric: 'Metric', term: 'Word', approved: 'Right answer', join: 'Join', table: 'Table' }
const FIELDS = {
  about: 'What it means', means: 'What it means', unit: 'Unit', good: 'Direction', source: 'Source', time_column: 'Date column', times: 'Time zone of the dates', dimensions: 'Split by',
  synonyms: 'Also called', by: 'Marked by', chart: 'Chart', columns: 'Columns', join: 'Join',
}

export async function metrics(main) {
  const found = await part(main, 'Metrics', '/api/metrics')
  if (!found) return
  const manage = state.me.manage, open = found.metrics.filter((m) => !m.confirmed), sure_ = found.metrics.filter((m) => m.confirmed), drafts = found.drafts || []
  frame(main, 'Metrics', 'What your numbers mean. Querion uses these definitions first, so it always counts the same way.',
    found.metrics.length || drafts.length ? [
      drafts.length > 0 && h('section', {}, h('h2', {}, 'Waiting for your check'), h('p', { class: 'faint' }, 'This is exactly what would be saved. Once you confirm it, everyone\u2019s answers use it.'), h('ul', { class: 'rows' }, drafts.map(draft))),
      !manage && open.length > 0 && h('section', {}, h('h2', {}, 'Not checked yet'), h('ul', { class: 'rows' }, open.map(metric))),
      sure_.length > 0 && h('section', {}, h('h2', {}, 'Confirmed'), h('ul', { class: 'rows' }, sure_.map(metric))),
    ] : empty('No metrics yet', 'Run querion learn in the terminal. It reads your tables and drafts what they mean, for you to check here.'),
    found.terms?.length > 0 && h('section', {}, h('h2', {}, 'Words'), h('dl', { class: 'terms' }, found.terms.map((t) => h('div', {}, h('dt', {}, t.word), h('dd', {}, t.means))))),
    found.approved?.length > 0 && h('section', {}, h('h2', {}, 'Answers marked as right'), h('ul', { class: 'rows' }, found.approved.map((a) => h('li', {}, h('div', { class: 'row-main' }, h('strong', {}, a.question), h('span', { class: 'faint' }, [a.source, a.by && `marked by ${a.by}`].filter(Boolean).join(', '))))))))

  function draft(d) {
    const existing = d.kind === 'metric' && found.metrics.find((m) => !m.confirmed && m.name === d.name)
    return h('li', { class: 'draft' }, h('div', { class: 'row-main' }, h('strong', {}, d.name),
      h('span', { class: 'faint' }, [DRAFTS[d.kind], d.by && `suggested by ${d.by}`, d.day].filter(Boolean).join(' \u00b7 ')), d.said && h('span', {}, `\u201c${d.said}\u201d`)),
      whole(d.item), d.old && h('details', {}, h('summary', {}, 'It replaces what is in use now'), whole(d.old)),
      h('div', { class: 'line' }, h('button', { class: 'button gold', onclick: () => settle(d, true) }, 'Confirm'), existing && h('button', { class: 'button', onclick: () => edit(existing) }, 'Edit'),
        h('button', { class: 'button', onclick: () => settle(d, false) }, 'Remove')))
  }
  function whole({ sql, name, word, question, ...rest }) {
    const text = (v) => (Array.isArray(v) ? v.join(', ') : typeof v === 'object' ? Object.entries(v).map(([k, w]) => `${k}: ${w}`).join('\n') : v === 'up' ? 'More is better' : v === 'down' ? 'Less is better' : String(v))
    const told = Object.entries(rest).filter(([, v]) => v && (typeof v !== 'object' || Object.keys(v).length))
    return [told.length > 0 && h('dl', { class: 'terms' }, told.map(([k, v]) => h('div', {}, h('dt', {}, FIELDS[k] || k), h('dd', {}, text(v))))), sql && block(sql, 'sql')]
  }
  async function settle(d, keep) {
    if (!keep && !(await sure(`Remove ${d.name}?`, 'It was never in use, so no answer changes.', 'Remove'))) return
    try { await post(`/api/drafts/${encodeURIComponent(d.id)}`, { hash: d.hash, keep }); toast(keep ? 'Confirmed' : 'Removed') } catch (error) { tell(error) }
    metrics(main)
  }
  function metric(m) {
    return h('li', {}, h('div', { class: 'row-main' }, h('strong', {}, m.name), h('span', {}, m.about || 'No description yet'), h('span', { class: 'faint' }, [m.source, m.unit && `in ${m.unit}`, m.good && (m.good === 'up' ? 'more is better' : 'less is better'), m.synonyms?.length && `also called ${m.synonyms.join(', ')}`].filter(Boolean).join(' \u00b7 '))),
      manage && h('button', { class: 'button', onclick: () => edit(m) }, 'Edit'))
  }
  async function change(m, changes, words) {
    try { await patch(`/api/metrics/${encodeURIComponent(m.name)}`, { ...changes, hash: m.hash }); toast(words); metrics(main); return true } catch (error) { tell(error); return false }
  }
  function edit(m) {
    const about = h('textarea', { rows: 3, value: m.about || '' }), sql = h('textarea', { rows: 7, class: 'mono', value: m.sql || '', spellcheck: 'false' }), unit = h('input', { value: m.unit || '', placeholder: '₹, %, orders' })
    const good = h('select', {}, [['', 'Neither'], ['up', 'More is better'], ['down', 'Less is better']].map(([v, w]) => h('option', { value: v }, w))), also = h('input', { value: (m.synonyms || []).join(', '), placeholder: 'sales, turnover' })
    good.value = m.good || ''
    const box = dialog(m.name, h('form', { onsubmit: async (e) => {
      e.preventDefault()
      if (await change(m, { about: about.value.trim(), sql: sql.value.trim(), unit: unit.value.trim(), good: good.value, synonyms: also.value.split(',').map((s) => s.trim()).filter(Boolean), confirmed: true }, 'Saved and confirmed')) box.close()
    } }, h('label', {}, 'What it means', about), h('label', {}, 'How it is counted (SQL)', sql), h('div', { class: 'pair' }, h('label', {}, 'Unit', unit), h('label', {}, 'Direction', good)), h('label', {}, 'Other names, with commas between them', also),
      h('div', { class: 'dialog-acts' }, h('button', { type: 'button', class: 'button danger', onclick: async () => { box.close(); if (await sure(`Remove ${m.name}?`, 'Querion will no longer know this definition.', 'Remove')) { try { await remove(`/api/metrics/${encodeURIComponent(m.name)}`); metrics(main) } catch (error) { tell(error) } } } }, 'Remove'), h('button', { class: 'button gold' }, 'Save and confirm'))), { wide: true })
  }
}

// Schedules

export async function schedules(main) {
  const found = await part(main, 'Schedules', '/api/schedules')
  if (!found) return
  frame(main, 'Schedules', 'Reports that go out by themselves.',
    !found.running && found.schedules.length > 0 && h('p', { class: 'note' }, icon('warn'), 'Schedules are not running. Start everything with: querion gateway'),
    found.schedules.length ? h('ul', { class: 'rows' }, found.schedules.map(one)) : empty('Nothing is scheduled', 'Tell Querion in any chat, for example: Every Monday at 9, send me last week\u2019s revenue.'))

  function one(s) {
    const button = h('input', { type: 'checkbox', role: 'switch', checked: s.on, disabled: s.fixed, 'aria-label': `${s.what}: on or off`, onchange: async () => { try { await patch(`/api/schedules/${s.id}`, { on: button.checked }) } catch (error) { button.checked = !button.checked; tell(error) } } })
    return h('li', {}, h('div', { class: 'row-main' }, h('strong', {}, s.what), h('span', {}, [s.when, s.to && `to ${s.to}`].filter(Boolean).join(', ')),
      h('span', { class: 'faint' }, [s.next && `next ${when(s.next)}`, s.last && `last sent ${when(s.last)}`, s.fault, s.fixed && 'set in the settings file'].filter(Boolean).join(' · '))),
      h('label', { class: 'switch' }, button), !s.fixed && h('button', { class: 'square', 'aria-label': `Delete ${s.what}`, onclick: async () => { if (await sure('Delete this schedule?', `"${s.what}" will no longer be sent.`, 'Delete')) { try { await remove(`/api/schedules/${s.id}`); schedules(main) } catch (error) { tell(error) } } } }, icon('bin')))
  }
}

// Sources

export async function sources(main) {
  const { sources: all } = await get('/api/sources')
  const list = h('ul', { class: 'rows' })
  frame(main, 'Sources', 'Where Querion reads. It has no way to change anything there.',
    all.length ? list : empty('No sources yet', 'Run querion setup --source in the terminal to connect a database, a file or a business app.'))
  for (const s of all) {
    const state_ = h('span', { class: 'health' }), more = h('span', { class: 'faint' })
    const draw = (c) => {
      const bad = c ? !c.ok : Boolean(s.fault) || !s.open, write = c?.can_write === true
      state_.className = `health ${bad ? 'bad' : write ? 'warn' : 'good'}`
      fill(state_, icon(bad || write ? 'warn' : 'check', 14), bad ? 'Can\u2019t be reached' : write ? 'This login can write' : 'Reachable')
      more.textContent = [bad ? c?.detail || s.fault : write ? `Give Querion a login that can only read: querion setup --read-only ${s.name}` : c?.detail || '', c && `checked ${when(c.at)}`].filter(Boolean).join(' · ')
    }
    draw(s.check)
    list.append(h('li', {}, h('div', { class: 'row-main' }, h('strong', {}, s.name), h('span', {}, [KINDS[s.kind] || s.kind, s.tables && `${s.tables} ${s.tables === 1 ? 'table' : 'tables'}`].filter(Boolean).join(', ')), s.proven && h('span', { class: 'faint' }, s.proven), more), state_,
      state.me.manage && h('button', { class: 'button', onclick: async (e) => { const b = e.currentTarget; b.disabled = true; b.textContent = 'Checking'; try { draw(await post(`/api/sources/${encodeURIComponent(s.name)}/check`)) } catch (error) { tell(error) } b.disabled = false; b.textContent = 'Check' } }, 'Check')))
  }
}

// People

export async function people(main) {
  const [{ people: all }, chats] = await Promise.all([get('/api/people'), get('/api/waiting').then((w) => (w.off ? null : w))])
  const roles = state.me.roles
  const page = frame(main, 'People', 'Who may ask, and what their role lets them see.',
    chats?.waiting.length > 0 && h('section', {}, h('h2', {}, 'Waiting to come in'), h('ul', { class: 'rows' }, chats.waiting.map(waits))),
    h('section', {}, h('h2', {}, 'On this page'), h('ul', { class: 'rows' }, all.map((p) => h('li', {}, h('div', { class: 'row-main' }, h('strong', {}, p.name, p.you && h('span', { class: 'faint' }, ' (you)')), h('span', { class: 'faint' }, [p.id !== p.name && p.id !== p.role && p.id, p.role, !p.joined && 'invited, hasn\u2019t signed in yet', p.seen && `last here ${when(p.seen)}`].filter(Boolean).join(' · '))),
      p.id !== 'owner' && !p.you && [h('button', { class: 'button', onclick: () => invite(p) }, 'New link'), h('button', { class: 'square', 'aria-label': `Remove ${p.name}`, onclick: () => drop(p) }, icon('bin'))])))),
    chats && h('section', {}, h('h2', {}, 'In chat apps'), chats.people.length ? h('ul', { class: 'rows' }, chats.people.map((p) => h('li', {}, h('div', { class: 'row-main' }, h('strong', {}, p.name), h('span', { class: 'faint' }, `${APPS[p.channel] || p.channel} · ${p.role}`))))) : h('p', { class: 'faint' }, 'People in the settings file are not listed here. Others write to Querion, get a code, and appear at the top of this page.')))
  page.querySelector('.page-head').append(h('div', { class: 'page-acts' }, h('button', { class: 'button gold', disabled: state.me.here_only, onclick: () => invite() }, icon('plus'), 'Invite someone'),
    state.me.here_only && h('span', { class: 'faint' }, 'Querion is only open on this computer. To let others in, run querion setup --page in the terminal.')))

  function waits(w) {
    const role = h('select', { 'aria-label': `Role for ${w.name}` }, chats.roles.map((r) => h('option', { value: r }, r)))
    const decide = async (allow) => { try { const made = await post(`/api/waiting/${encodeURIComponent(w.id)}`, { allow, role: role.value }); toast(allow ? `${made.name} can ask now.` : `${made.name} was not let in.`); people(main) } catch (error) { tell(error) } }
    return h('li', { class: 'waiting' }, h('div', { class: 'row-main' }, h('strong', {}, w.name), h('span', { class: 'faint' }, `${APPS[w.channel] || w.channel} · code ${w.id} · until ${when(w.until)}`)), chats.roles.length > 1 && role, h('button', { class: 'button gold', onclick: () => decide(true) }, 'Let in'), h('button', { class: 'button', onclick: () => decide(false) }, 'Refuse'))
  }
  async function drop(p) {
    if (!(await sure(`Remove ${p.name}?`, 'They are signed out at once. Their conversations, keys and dashboards are deleted.', 'Remove'))) return
    try { await remove(`/api/people/${encodeURIComponent(p.id)}`); people(main) } catch (error) { tell(error) }
  }
  function invite(known = null) {
    const id = h('input', { required: true, autocapitalize: 'none', spellcheck: 'false', value: known?.id || '', disabled: Boolean(known), placeholder: 'priya@example.com' }), name = h('input', { value: known?.name || '', placeholder: 'Priya' })
    const role = h('select', {}, roles.map((r) => h('option', { value: r }, r)))
    if (known) role.value = known.role
    const body = h('div', {}, h('form', { onsubmit: async (e) => {
      e.preventDefault()
      try {
        const made = await post('/api/people', { id: id.value, name: name.value, role: role.value })
        fill(body, h('p', {}, `Send this link to ${name.value || made.id}. It works once, for seven days, and lets them choose a password.`), block(made.link), h('div', { class: 'dialog-acts' }, h('button', { class: 'button gold', onclick: () => box.close() }, 'Done')))
        people(main)
      } catch (error) { tell(error) }
    } }, h('label', {}, 'Sign-in name', id), h('label', {}, 'Name', name), h('label', {}, 'Role', role), h('div', { class: 'dialog-acts' }, h('button', { class: 'button gold' }, 'Make the link'))))
    const box = dialog(known ? `New link for ${known.name}` : 'Invite someone', body)
  }
}

// Settings

export async function settings(main) {
  const { keys } = await get('/api/keys'), me = state.me, theme = document.documentElement.dataset.theme || 'auto'
  frame(main, 'Settings', null,
    h('section', {}, h('h2', {}, 'You'), h('p', {}, h('strong', {}, me.person.name), `, ${me.person.role}`), me.left !== null && h('p', { class: 'faint' }, `You have ${me.left.toLocaleString('en')} questions left today.`),
      h('div', { class: 'line' }, me.person.id !== 'owner' && h('button', { class: 'button', onclick: password }, 'Change password'), h('button', { class: 'button', onclick: () => state.out() }, icon('out'), 'Sign out'))),
    h('section', {}, h('h2', {}, 'Look'), h('div', { class: 'choice', role: 'radiogroup', 'aria-label': 'Theme' }, [['auto', 'Like this device'], ['light', 'Light'], ['dark', 'Dark']].map(([v, w]) => h('label', {}, h('input', { type: 'radio', name: 'theme', value: v, checked: theme === v, onchange: () => state.theme(v) }), h('span', {}, w))))),
    h('section', {}, h('h2', {}, 'Keys for programs'), h('p', { class: 'faint' }, 'A key asks as you and sees what you see. It can\u2019t manage people or settings.'),
      keys.length > 0 && h('ul', { class: 'rows' }, keys.map((k) => h('li', {}, h('div', { class: 'row-main' }, h('strong', {}, k.name), h('span', { class: 'faint' }, `ends in ${k.ending} · made ${when(k.created)}${k.used ? ` · last used ${when(k.used)}` : ' · never used'}`)), h('button', { class: 'square', 'aria-label': `Remove the key ${k.name}`, onclick: async () => { if (await sure('Remove this key?', `Whatever uses "${k.name}" stops working at once.`, 'Remove')) { try { await remove(`/api/keys/${k.id}`); settings(main) } catch (error) { tell(error) } } } }, icon('bin'))))),
      h('button', { class: 'button', onclick: key }, icon('plus'), 'New key')),
    h('section', { class: 'on-keyboard' }, h('h2', {}, 'Keys on the keyboard'), h('dl', { class: 'keys' }, KEYS.map(([k, w]) => h('div', {}, h('dt', {}, h('kbd', {}, k)), h('dd', {}, w))))),
    h('p', { class: 'faint' }, `Querion ${me.version}. Open source, from Velofy.`))

  function key() {
    const name = h('input', { required: true, maxlength: 60, placeholder: 'Weekly report script' })
    const body = h('div', {}, h('form', { onsubmit: async (e) => {
      e.preventDefault()
      try {
        const made = await post('/api/keys', { name: name.value })
        fill(body, h('p', {}, 'Copy the key now. It is shown only this once.'), block(made.key), h('p', { class: 'faint' }, 'Send it as a header with each request:'), block(`curl ${location.origin}/api/ask \\\n  -H "Authorization: Bearer $QUERION_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d '{"question": "How was last week?", "wait": true}'`), h('div', { class: 'dialog-acts' }, h('button', { class: 'button gold', onclick: () => box.close() }, 'Done')))
        settings(main)
      } catch (error) { tell(error) }
    } }, h('label', {}, 'What will use it', name), h('div', { class: 'dialog-acts' }, h('button', { class: 'button gold' }, 'Make the key'))))
    const box = dialog('New key', body)
  }
  function password() {
    const old = h('input', { type: 'password', autocomplete: 'current-password', required: true }), fresh = h('input', { type: 'password', autocomplete: 'new-password', required: true, minlength: 10 })
    const box = dialog('Change password', h('form', { onsubmit: async (e) => { e.preventDefault(); try { await post('/api/password', { old: old.value, new: fresh.value }); box.close(); toast('Your password is changed. Other devices are signed out.') } catch (error) { tell(error) } } },
      h('label', {}, 'Present password', old), h('label', {}, 'New password', fresh, h('small', {}, 'At least 10 characters.')), h('div', { class: 'dialog-acts' }, h('button', { class: 'button gold' }, 'Change it'))))
  }
}
