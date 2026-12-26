export type SessionContext = { kind: 'strategy' | 'record' | 'watch' | 'report' | 'thesis' | 'chain' | 'brief' | 'lab' | 'pool' | 'review' | 'retrospective'; id: string; label: string; rev?: number }
export type ModelRole = 'chat' | 'stock' | 'strategy' | 'job'
export type AgentCatalog = {
  default: string
  items: { id: string; label: string; tools: string[]; children: string[] }[]
}
export type ModelOption = {
  id: string; model: string; provider: string; mode: 'desktop' | 'dsh'
  source: 'builtin' | 'file' | 'user'; input_rate: number | null; output_rate: number | null
}
export type ModelCatalog = {
  models: ModelOption[]; defaults: Record<string, string | null>; rev: number
  desktop: boolean; disabled: boolean
}
export function agentModel(catalog: ModelCatalog, id = 'investment-assistant') {
  return catalog.defaults[id] ?? catalog.defaults['investment-assistant']
}

export function modelLabel(option: ModelOption, models: ModelOption[]) {
  const others = models.filter(m => m.model === option.model && m.id !== option.id)
  if (!others.length) return option.model
  const provider = option.model + ' · ' + option.provider
  if (!others.some(m => m.provider === option.provider)) return provider
  return provider + (option.mode === 'desktop' ? ' · 桌面 GPT' : ' · 独立 DSH')
}

export type TokenUsage = {
  input_tokens: number | null; output_tokens: number | null; uncached_input_tokens: number | null
  cache_read_tokens: number | null; cache_write_tokens: number | null
  cache_read_inferred?: boolean; cache_write_inferred?: boolean
  cache_hit_pct?: number | null; non_hit_input_tokens?: number | null
}
export type Usage = TokenUsage & {
  model: string; provider: string; role: ModelRole | 'test' | 'review' | 'dashboard'
  status: 'done' | 'error' | 'cancelled'; at: string; duration_ms: number
  first_text_ms: number | null; cost_usd: number | null; estimated: boolean
  breakdown?: (TokenUsage & {
    agent_id: string; phase: 'plan' | 'assist' | 'answer'; model: string; provider: string
    status: Usage['status']; cost_usd: number | null; estimated: boolean
  })[]
  attempts?: (TokenUsage & { step: number | null; retry: number | null; status: 'done' | 'failed' | 'unknown' })[]
}
export type Session = {
  id: string; title: string; seq: number; active: string | null; context?: SessionContext | null
  agent_models?: Record<string, string>
  model_id?: string | null; role?: ModelRole; agent_id: string | null; auto_dispatch?: boolean
  owner: 'web' | 'desktop'; epoch: number; sent: boolean; archived: boolean
}
export type Original = {
  title: string; date: string; url: string; pages: number[]
  state: 'verified' | 'index_only' | 'conflict'; sha256: string | null; correction: boolean
}
export type ChatEvent = {
  seq: number
  turn: string
  type: 'user' | 'delta' | 'tool' | 'evidence' | 'approval' | 'decision' | 'done' | 'cancelled' | 'error'
  rows?: {label: string; state: 'ok' | 'partial' | 'unavailable'; text: string}[]
  links?: string[]
  originals?: Original[]
  text: string
  approval_id?: string
  usage?: Usage
  usage_error?: boolean
  progress_error?: boolean
}

const evidenceHosts = new Set([
  'static.cninfo.com.cn', 'www.cninfo.com.cn',
  'finance.eastmoney.com', 'stock.eastmoney.com', 'data.eastmoney.com',
  'fund.eastmoney.com', 'bank.eastmoney.com', 'money.eastmoney.com', 'insurance.eastmoney.com',
])

export function safeEvidenceUrl(raw: string) {
  if (!/^https:\/\//i.test(raw) || /[\s\\]/.test(raw)) return false
  try {
    const url = new URL(raw)
    return url.protocol === 'https:' && !url.username && !url.password && !url.port && evidenceHosts.has(url.hostname)
  } catch {
    return false
  }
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

export async function api<T>(path: string, token: string, body?: object, signal?: AbortSignal): Promise<T> {
  return (await request(path, token, body, signal)).json()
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
