import { useEffect, useState, type ReactNode } from 'react'
import { Check, ChevronDown, ListChecks, RotateCw } from 'lucide-react'
import { api, sessionPath } from './api'
import type { CompanyDraft } from './CompanyDraft'
import type { StrategyDraft } from './StrategyDraft'
import type { useChat } from './useChat'
import { DraftActions, type ArchiveReceipt } from './ArchivePanel'
import './task.css'

type Participant = { id: string; label: string }

type Plan = {
  dispatch?: Participant[]
  kind: 'question' | 'quote' | 'company' | 'strategy' | 'tracking'
  label: string; scope: string[]; steps: string[]; model_limit: number; tool_limit: number
}

export type Task = Plan & {
  id: string; status: 'running' | 'done' | 'error' | 'cancelled' | 'interrupted'
  progress: string[]; step: number; model_calls: number; tool_calls: number; symbol: string | null
  draft?: CompanyDraft | null
  strategy?: StrategyDraft | null
  backtested?: boolean
  archive?: ArchiveReceipt | null
}

const states = { running: '进行中', done: '已完成', error: '执行失败', cancelled: '已取消', interrupted: '已中断' }
type View = { key: string; plan?: Plan; task?: Task; failed?: boolean }

function TaskCard({ plan, task, children }: { plan: Plan; task?: Task; children?: ReactNode }) {
  const [expanded, toggle] = useState<boolean>()
  const incomplete = task?.status === 'done' && task.step < plan.steps.length
  const needsAttention = incomplete || task?.status === 'interrupted' || task?.status === 'error'
  const open = expanded ?? (needsAttention || (plan.kind !== 'question' && (!task || task.status === 'running')))
  const heading = task ? '任务进度' : '计划预览'
  const [lead, ...others] = plan.dispatch ?? []
  return <section className="research-task" aria-label={heading} data-kind={plan.kind}
    data-status={incomplete ? 'partial' : task?.status}>
    <button type="button" className="task-heading" aria-expanded={open} onClick={() => toggle(!open)}>
      <ListChecks />
      <span className="task-title">
        <strong>{plan.label}{task?.symbol && ' · ' + task.symbol}</strong>
        {lead && <span className="task-dispatch">
          <span>{task ? '主答' : '预计主答'} · {lead.label}</span>
          {others.length > 0 && <span>{task ? '协作' : '预计协作'} · {others.map(item => item.label).join('、')}</span>}
        </span>}
      </span>
      <span className="task-status" role="status">{incomplete ? '资料待补' : task ? states[task.status] : heading}</span>
      {task && (task.status !== 'done' || incomplete) && <span>{task.step} / {plan.steps.length} 步</span>}
      <ChevronDown className="task-arrow" />
    </button>
    {open && <div className="task-detail">
      <div className="task-meta">
        <span>范围　{plan.scope.join('、')}</span>
        {task ? <span>模型 {task.model_calls}/{plan.model_limit} 次 · 工具 {task.tool_calls}/{plan.tool_limit} 次</span>
          : <span>调用上限　模型 {plan.model_limit} 次 · 工具 {plan.tool_limit} 次</span>}
      </div>
      <ol>{plan.steps.map((step, index) => {
        const complete = task && (task.step > index + 1 || (task.status === 'done' && !incomplete))
        return <li key={index} aria-current={!complete && task?.step === index + 1 ? 'step' : undefined}>
          {complete ? <Check aria-label="已完成" /> : <span>{index + 1}</span>}{step}
        </li>
      })}</ol>
      {task && !!task.progress.length && <p>{task.progress.join(' · ')}</p>}
      {incomplete && <p>本轮回复已结束，请核对尚未取得的资料后再继续。</p>}
      {task?.status === 'interrupted' && <p>请核对中断前的进度，系统不会自动重发请求。</p>}
    </div>}
    {children}
  </section>
}

export function ResearchTask({ chat, archiveRevision, onSaved }: {
  chat: ReturnType<typeof useChat>; archiveRevision?: number; onSaved?: () => void
}) {
  const { token, session, active, observing, connection, preferredAgent } = chat
  const message = active || observing ? '' : chat.draft.trim()
  const sessionId = session?.id
  const latest = chat.rows.at(-1)
  const key = message ? 'preview:' + (preferredAgent ?? '') + ':' + message : 'task:' + (active || latest?.turn || '')
  const [view, setView] = useState<View>()
  const [retry, refresh] = useState(0)
  const ready = connection === 'ready'

  useEffect(() => {
    if (!ready || !token || (!message && !sessionId)) return
    const controller = new AbortController()
    const { signal } = controller
    const timer = window.setTimeout(async () => {
      try {
        if (message) {
          const plan = await api<Plan>('tasks/preview', token, { message, preferred_agent: preferredAgent }, signal)
          if (!signal.aborted) setView({ key, plan })
        } else if (sessionId) {
          const { task } = await api<{task: Task | null}>(sessionPath(sessionId) + '/task', token, undefined, signal)
          if (!signal.aborted) setView({ key, task: task ?? undefined })
        }
      } catch {
        if (!signal.aborted) setView({ key, failed: true })
      }
    }, message ? 280 : 0)
    return () => { clearTimeout(timer); controller.abort() }
  }, [token, sessionId, message, preferredAgent, key, latest?.seq, active, ready, retry, archiveRevision])

  if (!ready) return null
  if (!message && latest?.progress_error) {
    return <p className="task-retry" role="alert">本轮进度未能保存，任务记录可能不完整。</p>
  }
  if (!view || view.key !== key) return null
  if (view.failed) return <button type="button" className="task-retry" onClick={() => refresh(n => n + 1)}>
    <RotateCw />{message ? '计划预览暂不可用' : '任务进度暂不可用'}，重试
  </button>
  const plan = view.plan ?? view.task
  if (!plan) return null
  // Historical tasks keep the original participant IDs across display-name changes.
  const dispatch = chat.autoDispatch
    ? plan.dispatch?.map(role => chat.agents?.items.find(item => item.id === role.id) ?? role)
    : chat.agent ? [chat.agent] : []
  return <TaskCard key={view.task?.id ?? key} plan={{ ...plan, dispatch }} task={view.task}>
    {session && view.task && <DraftActions task={view.task} token={token} session={session}
      readOnly={observing || !!active} onSaved={onSaved ?? (() => refresh(n => n + 1))} />}
  </TaskCard>
}
