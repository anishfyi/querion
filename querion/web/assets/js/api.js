// Talks to Querion's server. Errors arrive as plain words that can be shown as they are.

export class Trouble extends Error {
  constructor(words, status) { super(words); this.status = status }
}

let token = ''
export const setToken = (value) => { token = value }

export async function call(path, { method = 'GET', json, body, signal } = {}) {
  let answer
  try {
    answer = await fetch(path, {
      method, signal, credentials: 'same-origin', redirect: 'error',
      headers: { ...(json !== undefined && { 'content-type': 'application/json' }), ...(method !== 'GET' && { 'x-querion': token }) },
      body: json !== undefined ? JSON.stringify(json) : body,
    })
  } catch (error) {
    if (error.name === 'AbortError') throw error
    throw new Trouble('Querion can\u2019t be reached. Check that it runs, then try again.', 0)
  }
  if (answer.status === 401) {
    location.assign(`/login?next=${encodeURIComponent(location.pathname)}`)
    throw new Trouble('Sign in first.', 401)
  }
  const data = await answer.json().catch(() => ({}))
  if (!answer.ok) throw new Trouble(data.error || 'Something went wrong. Try again.', answer.status)
  return data
}

export const get = (path, more) => call(path, more)
export const post = (path, json = {}) => call(path, { method: 'POST', json })
export const patch = (path, json) => call(path, { method: 'PATCH', json })
export const remove = (path) => call(path, { method: 'DELETE' })

/** Follows one answer until it is done. The browser reconnects by itself and gets what it missed. */
export function follow(id, onEvent, onLost) {
  const stream = new EventSource(`/api/answers/${encodeURIComponent(id)}/events`)
  let misses = 0
  stream.onmessage = (message) => {
    misses = 0
    const event = JSON.parse(message.data)
    if (event.kind === 'answer') stream.close()
    onEvent(event)
  }
  stream.onerror = () => {
    misses += 1
    if (stream.readyState === EventSource.CLOSED || misses > 20) { stream.close(); onLost() }
  }
  return () => stream.close()
}
