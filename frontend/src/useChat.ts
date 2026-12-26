import { useEffect, useRef, useState } from 'react'
import { api, events, sessionPath, type AgentCatalog, type ChatEvent, type Session, type SessionContext, type ModelCatalog, type ModelRole } from './api'

const terminal = new Set(['done', 'cancelled', 'error'])
type Connection = 'loading' | 'ready' | 'reconnecting' | 'offline'

function visible(item: Session) {
  return item.sent || item.active || item.seq > 0 || item.owner === 'desktop'
}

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
  const [role, setRole] = useState<ModelRole>('chat')
  const [override, setOverride] = useState('')
  const [preferredAgent, prefer] = useState<string>()
  const [sessions, setSessions] = useState<Session[]>([])
  const [current, setCurrent] = useState('')
  const [source, setSource] = useState<SessionContext>()
  const [rows, setRows] = useState<ChatEvent[]>([])
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  // Keep editing the original draft on a model switch, without its session or linked materials.
  const [carriedDraft, setCarriedDraft] = useState('')
  const draftKey = current || carriedDraft || (source ? JSON.stringify([source.kind, source.id, source.rev]) : '')
  const draft = drafts[draftKey] ?? ''
  const newConversation = useRef(false)
  function setDraft(text: string, replaced = false) {
    if (!current) newConversation.current = true
    if (!text.trim() || replaced) prefer(undefined)
    setDrafts(prev => ({ ...prev, [draftKey]: text }))
  }
  const [connection, setConnection] = useState<Connection>('loading')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [revision, refresh] = useState(0)
  const controller = useRef<AbortController | null>(null)
  const cursor = useRef(0)
  const creating = useRef<{ spec: string; title: string; request_id: string } | null>(null)
  const pending = useRef<{ id: string; message: string; request_id: string; preferred_agent?: string } | null>(null)
  const session = sessions.find(item => item.id === current)
  // Model purpose chooses a model. Only a legacy fixed session binds a specialist.
  const autoDispatch = !session || !!session.auto_dispatch
  const agentId = autoDispatch ? agents?.default : session?.agent_id
  const agent = agents?.items.find(item => item.id === agentId)
  const legacyAgent = !autoDispatch && session?.agent_id == null
  const selected = session ? session.model_id : override || catalog?.defaults[role]
  const model = catalog?.models.find(m => m.id === selected)
  const active = session?.active
  const observing = !!current && session?.owner !== 'web'

  function select(id: string, purpose: ModelRole = 'chat') {
    if (id && sessions.find(s => s.id === id)?.archived) {
      setError('请先恢复已归档的会话。')
      return
    }
    controller.current?.abort()
    creating.current = null
    cursor.current = 0
    setRows([])
    setCarriedDraft('')
    setSource(undefined)
    setOverride('')
    prefer(undefined)
    setRole(purpose)
    newConversation.current = !id
    setError('')
    setCurrent(id)
    refresh(n => n + 1)
  }

  async function refreshModels() {
    setCatalog(await api<ModelCatalog>('models', token))
  }

  function switchModel(id: string, nextRole = session?.role ?? role) {
    if (busy || observing || active) return
    if (session) {
      if (!window.confirm('切换将新建会话，保留输入草稿，不发送原会话历史或关联资料。继续吗？')) return
      select('')
      setCarriedDraft(session.id)
    }
    newConversation.current = true
    if (nextRole !== role) prefer(undefined)
    setRole(nextRole === 'job' ? 'chat' : nextRole)
    setOverride(id)
  }

  function chooseStarter(id: string, purpose: ModelRole, text: string) {
    if (busy || current || source) return
    if (preferredAgent === id) {
      prefer(undefined)
      return
    }
    if (purpose !== role) switchModel('', purpose)
    prefer(id === agents?.default ? undefined : id)
    setDraft(text)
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
      const recent = list.filter(s => visible(s) && !s.archived)
      setCurrent(id => recent.some(s => s.id === id) || (!id && newConversation.current)
        ? id : (recent.find(s => s.id === previous) ?? recent.find(s => s.active) ?? recent[0])?.id ?? '')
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
        if (current && (!latest || latest.archived)) {
          select('')
        } else if (!current && !newConversation.current) {
          const started = list.find(s => !s.archived && (s.active || s.seq))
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
            // A lost POST response can still be acknowledged by the same turn's user event.
            const attempt = pending.current
            if (event.type === 'user' && attempt?.id === current && attempt.request_id === event.turn) {
              pending.current = null
              setDrafts(prev => prev[current]?.trim() === attempt.message ? { ...prev, [current]: '' } : prev)
              prefer(undefined)
              setError('')
            }
            if (event.type === 'user' || terminal.has(event.type)) {
              const next = event.type === 'user' ? event.turn : null
              setSessions(prev => prev.map(s => s.id === current ? { ...s, active: next, sent: true } : s))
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
        const context = source && { kind: source.kind, id: source.id, rev: source.rev }
        const binding = { model_id: model.id, role, agent_id: agentId, auto_dispatch: true, context }
        // A lost response to creation must not create another session on retry.
        const spec = JSON.stringify(binding)
        if (creating.current?.spec !== spec) {
          creating.current = { spec, title: title(), request_id: crypto.randomUUID() }
        }
        const created = await api<Session>('sessions', token, {
          ...binding, title: creating.current.title, request_id: creating.current.request_id,
        })
        creating.current = null
        id = created.id
        epoch = created.epoch
        setSessions(list => [created, ...list.filter(s => s.id !== id)])
      }
      // Retrying an ambiguous POST must not submit the same turn twice.
      const prior = pending.current
      const attempt = prior?.id === id && prior.message === message
        ? prior : { id, message, request_id: crypto.randomUUID(), preferred_agent: preferredAgent }
      pending.current = attempt
      try {
        const turn = await api<{ id: string }>(sessionPath(id) + '/turns', token,
          { request_id: attempt.request_id, message, epoch, preferred_agent: attempt.preferred_agent })
        pending.current = null
        setDraft('')
        setSessions(list => list.map(s => s.id === id ? { ...s, sent: true, active: turn.id } : s))
        refresh(n => n + 1)
      } catch (problem) {
        if (!current) setDrafts(prev => ({ ...prev, [draftKey]: '', [id]: draft }))
        throw problem
      } finally {
        setSource(undefined)
        setCarriedDraft('')
        newConversation.current = false
        setCurrent(id)
      }
    })
  }

  function discuss(kind: string, id: string, rev?: number) {
    return act(async () => {
      const preview = await api<Session>('sessions/preview', token, {
        title: title(), context: { kind, id, rev }, agent_id: agents?.default, auto_dispatch: true,
      })
      if (!preview.context) throw new Error('未能读取关联资料，请刷新后重试。')
      select('')
      setSource(preview.context)
      setRole(preview.role ?? 'chat')
      location.hash = 'chat'
    })
  }

  function changeStatus(id: string, action: 'archive' | 'restore' | 'delete') {
    const target = sessions.find(s => s.id === id)
    if (!target || target.active || target.owner !== 'web' || connection !== 'ready') return
    return act(async () => {
      const updated = await api<Session>(sessionPath(id) + '/status', token, { action, epoch: target.epoch })
      if (id === current) select('')
      if (action === 'delete') {
        setSessions(list => list.filter(s => s.id !== id))
        setDrafts(prev => ({ ...prev, [id]: '' }))
      } else setSessions(list => list.map(s => s.id === id ? updated : s))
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

  return { token, discuss, sessions: sessions.filter(visible), session, context: session?.context ?? source,
    rows, draft, setDraft, select, send, control, connect, changeStatus,
    agents, agent, legacyAgent, autoDispatch, preferredAgent, chooseStarter,
    catalog, model, role: session?.role ?? role, switchModel, refreshModels,
    desktop, observing, handoff, active, busy, connection, error, dismissError: () => setError('') }
}
