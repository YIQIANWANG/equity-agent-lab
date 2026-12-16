export type SessionContext = { kind: 'strategy' | 'record' | 'watch' | 'report'; id: string; label: string; rev?: number }
export type Session = {
  id: string; title: string; seq: number; active: string | null; context?: SessionContext | null
  owner: 'web' | 'desktop'; epoch: number
}
export type ChatEvent = {
  seq: number
  turn: string
  type: 'user' | 'delta' | 'tool' | 'evidence' | 'approval' | 'decision' | 'done' | 'cancelled' | 'error'
  rows?: {label: string; state: 'ok' | 'partial' | 'unavailable'; text: string}[]
  links?: string[]
  text: string
  approval_id?: string
}

async function request(path: string, token: string, body?: object, signal?: AbortSignal) {
  const headers = new Headers()
  if (token) headers.set('X-Lab-Token', token)
  if (body) headers.set('Content-Type', 'application/json')
  const response = await fetch('/api/' + path, {
    method: body ? 'POST' : 'GET', headers, signal,
    body: body && JSON.stringify(body), cache: 'no-store', redirect: 'error',
  })
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    throw new Error(typeof error?.detail === 'string' ? error.detail : '请求失败，请稍后重试')
  }
  return response
}

export async function api<T>(path: string, token: string, body?: object): Promise<T> {
  return (await request(path, token, body)).json()
}

export const sessionPath = (id: string) => 'sessions/' + encodeURIComponent(id)

export async function* events(id: string, token: string, after: number, signal: AbortSignal) {
  const path = sessionPath(id) + '/events?after=' + after
  const response = await request(path, token, undefined, signal)
  if (!response.body) throw new Error('无法读取会话')
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let pending = ''
  try {
    while (true) {
      const { done, value } = await reader.read()
      const lines = (pending + (value ?? '')).split('\n')
      pending = done ? '' : lines.pop()!
      for (const line of lines) {
        if (line.trim()) yield JSON.parse(line) as ChatEvent
      }
      if (done) return
    }
  } finally {
    reader.cancel().catch(() => undefined)
  }
}
