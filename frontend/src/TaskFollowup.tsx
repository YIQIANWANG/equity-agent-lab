import { useEffect, useMemo, useRef, useState } from 'react'
import { X } from 'lucide-react'
import { api, sessionPath } from './api'
import { useResource } from './Results'
import type { Spec } from './StrategyEditor'

const actions = {
  watch: { name: '股票追踪', path: 'watch', confirm: '添加追踪' },
  paper: { name: '前向模拟', path: 'paper', confirm: '创建模拟账户' },
  job: { name: '收盘选股', path: 'jobs', confirm: '创建停用任务' },
}
type Action = keyof typeof actions
type Access = { token: string; sessionId: string; taskId: string; epoch: number; symbol: string | null }
type Preview = {
  approval: string; action: Action; symbol: string; review_on: string; due: boolean
  summary: string[]; existing: string | null
}

export function TaskFollowup(props: Access) {
  const [opened, show] = useState(false)
  return <>
    <button type="button" className="quiet" onClick={() => show(true)}>跟踪方案</button>
    {opened && <FollowupDialog {...props} close={() => show(false)} />}
  </>
}

function FollowupDialog({ token, sessionId, taskId, epoch, symbol, close }: Access & { close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const strategies = useResource<Spec[]>('strategies', token)
  const [action, select] = useState<Action>('watch')
  const [strategy, choose] = useState('')
  const [at, schedule] = useState('16:00')
  const [preview, show] = useState<Preview>()
  const [approved, consent] = useState(false)
  const [created, saved] = useState('')
  const [busy, pending] = useState(false)
  const [error, fail] = useState('')
  const [retry, refresh] = useState(0)
  const base = sessionPath(sessionId) + '/followup/'
  const item = actions[action]
  const target = created || preview?.existing
  const body = useMemo(() => ({
    task_id: taskId, epoch, action,
    ...(action === 'paper' ? { strategy_id: strategy } : action === 'job' ? { at } : {}),
  }), [action, taskId, epoch, strategy, at])
  const needsStrategy = action === 'paper' && !strategy
  const invalidTime = action === 'job' && (!at || at < '15:30')

  function reset() {
    show(undefined)
    consent(false)
    saved('')
    fail('')
  }
  useEffect(() => { dialog.current?.showModal() }, [])
  useEffect(() => {
    if (needsStrategy || invalidTime) return
    const controller = new AbortController()
    const { signal } = controller
    api<Preview>(base + 'preview', token, body, signal).then(data => {
      if (signal.aborted) return
      if (data.action !== body.action || (symbol && data.symbol !== symbol)) {
        fail('预览与当前操作或证券不一致，请刷新后核对。')
      } else show(data)
    }).catch(problem => {
      if (!signal.aborted) fail(problem instanceof Error && !(problem instanceof TypeError)
        ? problem.message : '跟踪方案读取失败，请重试。')
    })
    return () => controller.abort()
  }, [base, token, body, symbol, needsStrategy, invalidTime, retry])

  async function confirm() {
    if (!preview || target || busy || error || !approved || preview.action !== action) return
    pending(true)
    consent(false)
    try {
      const result = await api<{id: string; action: Action}>(base + 'confirm', token,
        { ...body, approval: preview.approval, authorized: true })
      if (!result.id || result.action !== action) throw new Error('回执与当前操作不符，请重新预览。')
      saved(result.id)
    } catch (problem) {
      fail(problem instanceof Error && !(problem instanceof TypeError)
        ? problem.message : '连接中断，请重新预览并检查现有记录。系统不会自动重发。')
    } finally { pending(false) }
  }

  return <dialog ref={dialog} className="draft-dialog" aria-label="跟踪方案"
    onCancel={e => { e.stopPropagation(); if (busy) e.preventDefault() }}
    onClose={e => { e.stopPropagation(); close() }} onKeyDown={e => e.stopPropagation()}>
    <header><h2>跟踪方案</h2>
      <button type="button" className="icon" disabled={busy} aria-label="关闭跟踪方案" onClick={() => dialog.current?.close()}><X /></button>
    </header>
    <div className="draft-body archive-panel followup-panel">
      <p className="draft-hint">每项操作分别授权。历史验证与前向模拟分开记录，模拟不会下单。</p>
      <div className="followup-actions" role="group" aria-label="选择跟踪方式">
        {(Object.keys(actions) as Action[]).map(key => <button key={key} type="button"
          disabled={busy} aria-pressed={action === key}
          onClick={() => { if (action !== key) { reset(); select(key) } }}>{actions[key].name}</button>)}
      </div>
      {action === 'paper' && (strategies.fallback || <>
        <label className="archive-field">模拟策略版本
          <select aria-label="模拟策略版本" disabled={busy} value={strategy} onChange={e => { reset(); choose(e.target.value) }}>
            <option value="" disabled>请选择已保存的策略</option>
            {strategies.data?.map(s => <option key={s.id} value={s.id}>{s.name} · v{s.version}</option>)}
          </select>
        </label>
        {!strategies.data?.length && <a href="#strategies">前往策略管理</a>}
      </>)}
      {action === 'job' && <>
        <label className="archive-field">收盘选股时间（上海）
          <input type="time" aria-label="收盘选股时间（上海）" min="15:30" required disabled={busy} value={at}
            onChange={e => { reset(); schedule(e.target.value) }} />
        </label>
        <p className="draft-hint">新建后默认停用。需要定时执行时，请前往任务页单独开启。</p>
        {invalidTime && <p role="alert">请选择 15:30 至 23:59 的时间。</p>}
      </>}
      {error ? <div className="problem" role="alert">{error}
        <button type="button" onClick={() => { reset(); refresh(n => n + 1) }}>重新预览</button>
      </div> : preview ? <section className="archive-preview" aria-label="跟踪预览">
        <strong>{preview.symbol} · 复核日 {preview.review_on} · {preview.due ? '已到期' : '未到期'}</strong>
        <ul>{preview.summary.map((line, i) => <li key={i}>{line}</li>)}</ul>
        {target ? <div role="status">{created ? '已创建' : '已有记录'}　<a
          href={'#' + item.path + '/' + encodeURIComponent(target)}>查看{item.name}</a></div> : <>
          <label><input type="checkbox" aria-label={'仅授权本次' + item.name} disabled={busy} checked={approved}
            onChange={e => consent(e.target.checked)} />仅授权本次{item.name}</label>
          <button type="button" className="primary" disabled={busy || !approved} onClick={confirm}>
            {busy ? '提交中…' : item.confirm}</button>
        </>}
      </section> : !needsStrategy && !invalidTime && <p role="status">正在读取跟踪方案…</p>}
    </div>
  </dialog>
}
