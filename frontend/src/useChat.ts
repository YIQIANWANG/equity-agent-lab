import { useEffect, useRef, useState } from 'react'
import { api, events, sessionPath, type AgentCatalog, type ChatEvent, type Session, type ModelCatalog, type ModelRole } from './api'

const terminal = new Set(['done', 'cancelled', 'error'])
type Connection = 'loading' | 'ready' | 'reconnecting' | 'offline'

function append(rows: ChatEvent[], event: ChatEvent) {
  const last = rows.at(-1)
  if (event.type === 'delta' && last?.type === 'delta' && last.turn === event.turn) {
    return [...rows.slice(0, -1), { ...last, text: last.text + event.text }]
  }
  return [...rows, event]
}

function title() {
  return '会话 ' + new Date().toLocaleString('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
  })
}

export function useChat() {
  const [token, setToken] = useState('')
  const [desktop, setDesktop] = useState(false)
  const [catalog, setCatalog] = useState<ModelCatalog>()
  const [agents, setAgents] = useState<AgentCatalog>()
  const [nextAgent, setNextAgent] = useState('')
  const [role, setRole] = useState<ModelRole>('chat')
  const [override, setOverride] = useState('')
  const [sessions, setSessions] = useState<Session[]>([])
  const [current, setCurrent] = useState('')
  const [rows, setRows] = useState<ChatEvent[]>([])
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const draft = drafts[current] ?? ''
  const newConversation = useRef(false)
  function setDraft(text: string) {
    if (!current) newConversation.current = true
    setDrafts(prev => ({ ...prev, [current]: text }))
  }
  const [connection, setConnection] = useState<Connection>('loading')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [revision, refresh] = useState(0)
  const controller = useRef<AbortController | null>(null)
  const cursor = useRef(0)
  const pending = useRef<{ id: string; message: string; request_id: string } | null>(null)
  const session = sessions.find(item => item.id === current)
  const agentId = session ? session.agent_id : nextAgent || agents?.default
  const agent = agents?.items.find(item => item.id === agentId)
  const legacyAgent = !!session && session.agent_id == null
  const selected = session ? session.model_id : override || catalog?.defaults[role]
  const model = catalog?.models.find(m => m.id === selected)
  const active = session?.active
  const observing = !!current && session?.owner !== 'web'

  function select(id: string) {
    controller.current?.abort()
    cursor.current = 0
    setRows([])
    setOverride('')
    setNextAgent('')
    setRole('chat')
    if (!id) newConversation.current = true
    setError('')
    setCurrent(id)
    refresh(n => n + 1)
  }

  async function refreshModels() {
    setCatalog(await api<ModelCatalog>('models', token))
  }

  function chooseAgent(id: string) {
    if (current || busy || !agents?.items.some(item => item.id === id)) return
    newConversation.current = true
    setNextAgent(id)
  }

  function switchModel(id: string, nextRole = session?.role ?? role) {
    if (busy || observing || active) return
    if (session) {
      if (!window.confirm('切换将新建会话，保留输入草稿，不发送原会话历史或关联资料。继续吗？')) return
      select('')
      if (agent) setNextAgent(agent.id)
      if (draft) setDrafts(prev => ({ ...prev, '': draft }))
    }
    setRole(nextRole === 'job' ? 'chat' : nextRole)
    setOverride(id)
  }

  async function connect() {
    setConnection('loading')
    setError('')
    try {
      const auth = await api<{token: string; desktop: boolean; model?: string}>('bootstrap', '')
      const [list, options, presets] = await Promise.all([
        api<Session[]>('sessions', auth.token), api<ModelCatalog>('models', auth.token),
        api<AgentCatalog>('agents', auth.token).catch(() => undefined),
      ])
      setToken(auth.token)
      setDesktop(auth.desktop)
      setCatalog(options)
      setAgents(presets)
      setSessions(list)
      if (auth.token !== token) {
        controller.current?.abort()
        setRows([])
        cursor.current = 0
      }
      let previous: string | null = null
      try { previous = sessionStorage.getItem('lab.session') } catch { /* storage may be disabled */ }
      setCurrent(id => list.some(s => s.id === id) || newConversation.current
        ? id : (list.find(s => s.id === previous) ?? list.find(s => s.active) ?? list[0])?.id ?? '')
      setConnection('ready')
      refresh(n => n + 1)
    } catch {
      setConnection('offline')
    }
  }

  useEffect(() => { void connect() }, [])
  useEffect(() => {
    // Only the selected session ID survives a tab refresh. Drafts and events stay in memory.
    try {
      if (current) sessionStorage.setItem('lab.session', current)
      else if (token) sessionStorage.removeItem('lab.session')
    } catch { /* The session list still works without browser storage. */ }
  }, [current, token])

  // Desktop clients may append events after the previous stream has ended.
  useEffect(() => {
    if (!token || busy) return
    let stopped = false
    let querying = false
    async function poll() {
      if (stopped || querying) return
      querying = true
      try {
        const list = await api<Session[]>('sessions', token)
        if (stopped) return
        const latest = list.find(s => s.id === current)
        // A live event may outrun the poll. Keep its turn state but still apply a new owner.
        const behind = latest && latest.seq < cursor.current
        setSessions(prev => {
          const prior = prev.find(s => s.id === current)
          if (!prior || !latest) return list
          if (latest.epoch < prior.epoch) return list.map(s => s.id === current ? prior : s)
          return behind ? list.map(s => s.id === current ? { ...s, active: prior.active } : s) : list
        })
        if (!current && !newConversation.current) {
          const started = list.find(s => s.active || s.seq)
          if (started) setCurrent(started.id)
        } else if (latest && latest.seq > cursor.current && !controller.current) {
          refresh(n => n + 1)
        }
        if (!controller.current) setConnection('ready')
      } catch {
        if (!stopped && !controller.current) setConnection('offline')
      } finally {
        querying = false
      }
    }
    const timer = window.setInterval(poll, 2000)
    return () => { stopped = true; clearInterval(timer) }
  }, [token, current, busy])

  useEffect(() => {
    if (!current || !token) return
    const abort = new AbortController()
    controller.current = abort
    const { signal } = abort
    async function read() {
      let attempts = 0
      while (!signal.aborted) {
        try {
          for await (const event of events(current, token, cursor.current, signal)) {
            if (signal.aborted) return
            if (event.seq <= cursor.current) continue
            if (event.seq !== cursor.current + 1) throw new Error('事件序号不连续')
            cursor.current = event.seq
            attempts = 0
            setConnection('ready')
            setRows(prev => append(prev, event))
            if (event.type === 'user' || terminal.has(event.type)) {
              const next = event.type === 'user' ? event.turn : null
              setSessions(prev => prev.map(s => s.id === current ? { ...s, active: next } : s))
            }
          }
          if (!signal.aborted) setConnection('ready')
          return
        } catch {
          if (signal.aborted) return
          if (++attempts > 3) {
            setConnection('offline')
            return
          }
          setConnection('reconnecting')
          await new Promise(resolve => setTimeout(resolve, 500 * attempts))
        }
      }
    }
    void read().finally(() => {
      if (controller.current === abort) controller.current = null
    })
    return () => abort.abort()
  }, [current, token, revision])

  async function act(task: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await task()
    } catch (problem) {
      setError(problem instanceof Error && !(problem instanceof TypeError)
        ? problem.message : '连接中断，请重试')
      refresh(n => n + 1)
    } finally {
      setBusy(false)
    }
  }

  function send() {
    const message = draft.trim()
    if (!model || !message || (!agent && !legacyAgent) || active || observing || connection !== 'ready') return
    return act(async () => {
      let id = current
      let epoch = session?.epoch
      if (!id) {
        const created = await api<Session>('sessions', token, {
          title: title(), model_id: model.id, role, agent_id: agentId,
        })
        id = created.id
        epoch = created.epoch
        setSessions(list => [created, ...list])
      }
      // Retrying an ambiguous POST must not submit the same turn twice.
      const prior = pending.current
      const request_id = prior?.id === id && prior.message === message
        ? prior.request_id : crypto.randomUUID()
      pending.current = { id, message, request_id }
      try {
        const turn = await api<{ id: string }>(sessionPath(id) + '/turns', token, { request_id, message, epoch })
        pending.current = null
        setDraft('')
        setSessions(list => list.map(s => s.id === id ? { ...s, active: turn.id } : s))
        refresh(n => n + 1)
      } catch (problem) {
        if (!current) setDrafts(prev => ({ ...prev, '': '', [id]: draft }))
        throw problem
      } finally {
        setCurrent(id)
      }
    })
  }

  function discuss(kind: string, id: string, rev?: number) {
    return act(async () => {
      const created = await api<Session>('sessions', token, { title: title(), context: { kind, id, rev } })
      setSessions(list => [created, ...list])
      select(created.id)
      location.hash = 'chat'
    })
  }

  function handoff() {
    if (!desktop || !session || connection !== 'ready') return
    return act(async () => {
      const next = await api<Session>(sessionPath(session.id) + '/handoff', token, {
        owner: observing ? 'web' : 'desktop', epoch: session.epoch,
      })
      // Keep the live stream and its cursor, including events received during handoff.
      setSessions(list => list.map(s => s.id === next.id && next.epoch >= s.epoch
        ? { ...s, owner: next.owner, epoch: next.epoch } : s))
    })
  }

  function control(approval?: { approval_id: string; allow: boolean }) {
    if (!active || !session || observing) return
    return act(async () => {
      await api(sessionPath(current) + (approval ? '/approval' : '/cancel'), token,
        { turn: active, epoch: session.epoch, ...approval })
    })
  }

  return { token, discuss, sessions, session, rows, draft, setDraft, select, send, control, connect,
    agents, agent, legacyAgent, chooseAgent, catalog, model, role: session?.role ?? role, switchModel, refreshModels,
    desktop, observing, handoff, active, busy, connection, error, dismissError: () => setError('') }
}
