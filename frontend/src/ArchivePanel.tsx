import { useEffect, useRef, useState } from 'react'
import { api, sessionPath, type Session } from './api'
import { DraftDialog } from './CompanyDraft'
import { StrategyPreview, strategyStatus } from './StrategyDraft'
import { TaskReview } from './TaskReview'
import { TaskFollowup } from './TaskFollowup'
import type { Task } from './ResearchTask'
import './archive-panel.css'

export type ArchiveReceipt = { task_id: string; saved: Record<string, string>; review_id?: string | null }
type Preview = { approval: string; summary: string[] }
type Access = {
  token: string; task: Task; session: Pick<Session, 'id' | 'epoch' | 'owner'>
  readOnly?: boolean; onSaved?: (receipt: ArchiveReceipt) => void
}
const kinds = {
  report: ['研究报告', 'reports'], thesis: ['投资论点', 'theses'], event: ['复核计划', 'events/item'],
  chain: ['产业链关系', 'chains'], pool: ['研究候选池', 'pools'], strategy: ['策略版本', 'strategies'],
}
type Kind = keyof typeof kinds
const choices = Object.keys(kinds) as Kind[]

export function ArchiveLinks({ receipt }: { receipt: ArchiveReceipt }) {
  return <nav className="archive-links" aria-label="归档回执">
    <strong>已归档</strong>
    {choices.map(kind => receipt.saved[kind] && <a key={kind}
      href={'#' + kinds[kind][1] + '/' + encodeURIComponent(receipt.saved[kind])}>
      查看{kinds[kind][0]}</a>)}
  </nav>
}

export function DraftActions(props: Access) {
  const { task, token, session, readOnly, onSaved } = props
  const [saved, setSaved] = useState<ArchiveReceipt>()
  const [review, open] = useState(false)
  const [saving, setSaving] = useState(false)
  const receipt = task.archive ?? (saved?.task_id === task.id ? saved : undefined)
  if (receipt) return <div className="archive-actions">
    <ArchiveLinks receipt={receipt} />
    {receipt.saved.thesis && (receipt.review_id
      ? <a href={'#reviews/' + encodeURIComponent(receipt.review_id)}>查看评审</a>
      : token && session.owner === 'web' && !readOnly &&
        <TaskReview key={task.id + ':' + session.epoch} token={token} sessionId={session.id}
          taskId={task.id} thesisId={receipt.saved.thesis} epoch={session.epoch} />)}
    {receipt.saved.thesis && token && session.owner === 'web' && !readOnly &&
      <TaskFollowup key={'followup:' + task.id + ':' + session.epoch} token={token}
        sessionId={session.id} taskId={task.id} epoch={session.epoch} symbol={task.symbol} />}
  </div>
  if (task.status !== 'done' || !['company', 'strategy'].includes(task.kind)) return null
  const company = task.kind === 'company' && task.draft?.facts.length && task.draft.symbol === task.symbol
    ? task.draft : null
  const strategy = task.kind === 'strategy' ? task.strategy : null
  const draft = company ?? strategy
  if (!draft) return <div className="draft-actions">
    {task.kind === 'company' ? '草稿已过期或缺少有效证据，请核对标的并重新发起研究。'
      : '未回测。策略草稿已过期或不可用，请补充规则后重新发起。'}
  </div>

  function close() { if (!saving) open(false) }
  function complete(result: ArchiveReceipt) {
    setSaved(result)
    open(false)
    onSaved?.(result)
  }

  const panel = !token || readOnly || session.owner !== 'web'
    ? <p className="draft-hint">当前仅可审阅。请在工作台接手并等待任务结束后归档。</p>
    : strategy && !strategy.definition ? null
    : <ArchivePanel key={draft.digest + ':' + session.epoch} {...props} digest={draft.digest}
        saving={saving} setSaving={setSaving} close={close} onSaved={complete} />
  return <div className="draft-actions">
    {company && <>
      <span>未归档 · {company.facts.length} 条依据{company.gaps.length > 0 && ' · 有待补项'}</span>
      <button type="button" className="quiet" onClick={() => open(true)}>审阅草稿</button>
      {review && <DraftDialog draft={company} busy={saving} close={close}>{panel}</DraftDialog>}
    </>}
    {strategy && <>
      <span>策略草稿 · {strategyStatus(strategy)}</span>
      <button type="button" className="quiet" onClick={() => open(true)}>预览策略</button>
      {review && <StrategyPreview draft={strategy} busy={saving} close={close}>{panel}</StrategyPreview>}
    </>}
  </div>
}

type Editable = { key: string; label: string; value: string; mode?: 'long' | 'date' | 'side' }

function ArchivePanel({ token, task, session, digest, close, onSaved, saving, setSaving }: Access & {
  digest: string; close: () => void; onSaved: (result: ArchiveReceipt) => void
  saving: boolean; setSaving: (value: boolean) => void
}) {
  const [selected, select] = useState<Kind[]>([])
  const [changes, edit] = useState<Record<string, string>>({})
  const [preview, setPreview] = useState<Preview>()
  const [approved, approve] = useState(false)
  const [checking, setChecking] = useState(false)
  const [error, fail] = useState('')
  const confirmation = useRef<HTMLDivElement>(null)
  useEffect(() => { if (preview) confirmation.current?.scrollIntoView({ block: 'nearest' }) }, [preview])

  const draft = task.draft
  const strategy = task.strategy
  const has = (kind: Kind) => selected.includes(kind)
  const available = (kind: Kind) => draft
    ? kind !== 'strategy' && (kind !== 'chain' || !!draft.chain) && (kind !== 'event' || !!draft.event)
    : kind === 'strategy' && !!strategy?.definition
  const blocked = (kind: Kind) => (kind === 'thesis' && !has('report')) || (kind === 'event' && !has('thesis'))
  const fields: Editable[] = []
  if (draft && has('report')) fields.push(
    { key: 'title', label: '报告标题', value: draft.title },
    { key: 'excerpt', label: '报告摘录（只保留原文连续片段）', value: draft.excerpt, mode: 'long' },
  )
  if (draft && (has('thesis') || has('pool'))) fields.push(
    { key: 'hypothesis', label: '研究论点', value: draft.hypothesis, mode: 'long' },
    { key: 'invalid_if', label: '失效条件', value: draft.invalid_if, mode: 'long' },
  )
  if (draft && has('thesis')) fields.push(
    { key: 'support', label: '支持依据', value: draft.support, mode: 'long' },
    { key: 'opposition', label: '反方证据', value: draft.opposition, mode: 'long' },
    { key: 'review_on', label: '复核日期', value: draft.review_on, mode: 'date' },
  )
  if (draft?.event && has('event')) fields.push(
    { key: 'event_text', label: '复核计划内容', value: draft.event.text, mode: 'long' },
  )
  if (draft?.chain && has('chain')) fields.push(
    { key: 'chain_side', label: '本公司所在环节', value: '', mode: 'side' },
    { key: 'chain_mechanism', label: '传导机制', value: draft.chain.mechanism, mode: 'long' },
    { key: 'chain_uncertainty', label: '不确定性', value: draft.chain.uncertainty, mode: 'long' },
  )
  if (strategy?.definition && has('strategy')) fields.push(
    { key: 'strategy_name', label: '策略名称', value: strategy.definition.name },
  )

  const value = (field: Editable) => changes[field.key] ?? field.value
  const edits = Object.fromEntries(fields.filter(f => Object.hasOwn(changes, f.key)).map(f => [f.key, value(f).trim()]))
  const evidence = draft?.facts.filter(f => f.state === 'ok' &&
    draft.facts.filter(other => other.state === 'ok' && other.text === f.text).length === 1) ?? []
  const evidenceField = (key: string) => key === 'support' || key === 'opposition'
  const invalidExcerpt = !!(draft && has('report') && edits.excerpt && !draft.excerpt.includes(edits.excerpt))
  const valid = selected.length > 0 && !invalidExcerpt && fields.every(f => evidenceField(f.key) || value(f).trim())
  const busy = checking || saving
  const reviewDate = changes.review_on ?? draft?.review_on

  function invalidate() {
    setPreview(undefined)
    approve(false)
    fail('')
  }
  function toggle(kind: Kind) {
    invalidate()
    select(has(kind) ? selected.filter(x => x !== kind
      && !(kind === 'report' && (x === 'thesis' || x === 'event'))
      && !(kind === 'thesis' && x === 'event')) : [...selected, kind])
  }
  async function submit(save: boolean) {
    if (busy || !valid || (save && (!preview || !approved))) return
    const base = sessionPath(session.id) + '/archive/'
    const body = { task_id: task.id, digest, epoch: session.epoch, selected, edits }
    fail('')
    try {
      if (save && preview) {
        setSaving(true)
        const result = await api<ArchiveReceipt>(base + 'confirm', token, {
          ...body, authorized: true, approval: preview.approval,
        })
        if (result.task_id !== task.id) throw new Error('归档回执与当前任务不符，请刷新后核对。')
        onSaved(result)
      } else {
        invalidate()
        setChecking(true)
        setPreview(await api<Preview>(base + 'preview', token, body))
      }
    } catch (problem) {
      invalidate()
      fail(problem instanceof Error && !(problem instanceof TypeError) ? problem.message
        : save ? '连接中断，请先刷新并核对归档回执。' : '预览失败，请检查连接后重试。')
    } finally {
      setChecking(false)
      if (save) setSaving(false)
    }
  }

  return <section className="archive-panel" aria-label="归档审核">
    <h3>选择要归档的材料</h3>
    <p className="draft-hint">{draft
      ? '报告是论点的依据，复核计划须关联论点。取消上级选项会同时取消关联项。'
      : '只保存策略定义。不会锁定实验、运行验证或启用交易。'}</p>
    <fieldset disabled={busy}>
      <div className="archive-choices">
        {choices.filter(available).map(kind => <label key={kind}>
          <input type="checkbox" checked={has(kind)} disabled={blocked(kind)}
            onChange={() => toggle(kind)} />{kinds[kind][0]}
        </label>)}
      </div>
      {has('thesis') && <p>可选择与判断对应的资料。未明确匹配来源的支持或反方意见会记为待核缺口。</p>}
      {fields.map(f => {
        const control = { value: value(f), onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) => {
          invalidate()
          edit({ ...changes, [f.key]: e.target.value })
        } }
        return <div key={f.key}><label className="archive-field">{f.label}
          {f.mode === 'long' ? <textarea rows={f.key === 'excerpt' ? 4 : 2} {...control} />
            : f.mode === 'side' ? <select {...control}>
              <option value="">请选择所属环节</option>
              <option value="upstream">上游 · {draft?.chain?.upstream}</option>
              <option value="downstream">下游 · {draft?.chain?.downstream}</option>
            </select> : <input type={f.mode === 'date' ? 'date' : 'text'} {...control} />}
        </label>
          {evidenceField(f.key) && evidence.length > 0 && <select
            className="fact-choice" aria-label={'选择' + f.label + '来源'}
            value={evidence.some(item => item.text === edits[f.key]) ? edits[f.key] : ''}
            onChange={e => { invalidate(); edit({ ...changes, [f.key]: e.target.value }) }}>
            <option value="" disabled>未匹配来源，作为缺口记录</option>
            {evidence.map((item, i) => <option key={i} value={item.text}>{item.date} · {item.source} · {item.text}</option>)}
          </select>}
        </div>
      })}
      {invalidExcerpt && <p role="alert">摘录必须是原报告中的连续片段。</p>}
      {has('event') && <p>复核计划日期采用论点复核日 {reviewDate}，与原公告披露日期分开记录。</p>}
      <button type="button" className="quiet" disabled={!valid} onClick={() => submit(false)}>
        {checking ? '预览中…' : '预览归档'}</button>
      {preview && <div className="archive-preview" ref={confirmation}>
        <h3>核对本次归档</h3>
        <ul>{preview.summary.map((line, i) => <li key={i}>{line}</li>)}</ul>
        {has('chain') && <p>本公司选择为{edits.chain_side === 'upstream' ? '上游' : '下游'}</p>}
        <label><input type="checkbox" checked={approved} onChange={e => approve(e.target.checked)} />
          已核对预览，仅保存勾选材料</label>
        <button type="button" className="primary" disabled={!approved || !valid} onClick={() => submit(true)}>
          {saving ? '正在保存…' : '确认保存材料'}</button>
      </div>}
    </fieldset>
    {error && <p className="problem" role="alert">{error}</p>}
    <button type="button" className="quiet" disabled={saving} onClick={close}>退回，不保存</button>
  </section>
}
