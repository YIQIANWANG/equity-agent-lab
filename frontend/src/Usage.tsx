import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { X } from 'lucide-react'
import type { AgentCatalog, TokenUsage, Usage } from './api'
import './task.css'
import './usage.css'

const states = { done: '完成', failed: '失败', unknown: '未知', error: '失败', cancelled: '已取消' }
const phases = { plan: '分派', assist: '协作', answer: '主答' }
type Details = { row: Usage; agents?: AgentCatalog }

export function usageModels(row: Usage, providers = false) {
  const records = row.breakdown?.length ? row.breakdown : [row]
  const routes = new Set(records.map(item => item.model + ' · ' + item.provider))
  if (providers) return [...routes].join('、')
  const names = new Set(records.map(item => item.model))
  return routes.size > names.size ? [...routes].join('、') : [...names].join('、')
}
export const count = (value?: number | null) => value == null ? '—' : value.toLocaleString('zh-CN')
export const dollars = (value: number) => value > 0 && value < 0.000001 ? '<0.000001'
  : value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 6 })
export const rate = (value?: number | null) => value == null ? '—' : value.toFixed(2) + '%'

function source(value: number | null, inferred?: boolean) {
  return value == null ? '未知' : inferred ? '差额推算' : '直接上报'
}

export function cacheCount(value: number | null, inferred?: boolean) {
  return count(value) + (value != null && inferred ? '（差额推算）' : '')
}

export function UsageSummary({ row }: { row: Usage }) {
  const calls = row.attempts ?? []
  const peak = calls.length && calls.every(c => c.input_tokens != null)
    ? Math.max(...calls.map(c => c.input_tokens!)) : null
  return <>
    <span className="turn-input">
      <span>累计输入 {count(row.input_tokens)} Token</span>
      <span>输出 {count(row.output_tokens)}</span>
      {calls.length > 0 && <span>{calls.length} 次调用 · 单次输入峰值 {count(peak)}</span>}
      <span>缓存读取占比 {rate(row.cache_hit_pct)}</span>
      <span>未命中输入 {count(row.non_hit_input_tokens)}</span>
    </span>
    <span className="turn-input">
      <span>未缓存输入 {count(row.uncached_input_tokens)}</span>
      <span>缓存读取 {cacheCount(row.cache_read_tokens, row.cache_read_inferred)}</span>
      <span>缓存写入 {cacheCount(row.cache_write_tokens, row.cache_write_inferred)}</span>
    </span>
  </>
}

function Sources({ row }: { row: TokenUsage }) {
  return <>读取{source(row.cache_read_tokens, row.cache_read_inferred)} · 写入{source(row.cache_write_tokens, row.cache_write_inferred)}</>
}

function UsageDialog({ row, agents, close }: Details & { close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => { dialog.current?.showModal() }, [])
  return <dialog ref={dialog} className="draft-dialog usage-dialog" aria-label="逐次用量" onClose={close}>
    <header>
      <h2>逐次用量</h2>
      <button className="icon" type="button" aria-label="关闭逐次用量" onClick={() => dialog.current?.close()}><X /></button>
    </header>
    <div className="draft-body">
      <div className="usage-context">
        <strong>{usageModels(row)} · {new Date(row.at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' })}（上海时间）</strong>
        <UsageSummary row={row} />
        <span><Sources row={row} /></span>
      </div>
      {!!row.breakdown?.length && <div className="usage-calls" tabIndex={0}>
        <table aria-label="Agent 用量">
          <thead><tr>{['Agent', '环节', '模型 / 提供方', '输入', '缓存读取', '读取占比', '输出', '费用（美元）', '结果']
            .map(s => <th key={s}>{s}</th>)}</tr></thead>
          <tbody>{row.breakdown.map((step, i) => <tr key={i}>
            <td>{agents?.items.find(item => item.id === step.agent_id)?.label ?? step.agent_id}</td>
            <td>{phases[step.phase]}</td><td>{step.model} · {step.provider}</td>
            <td>{count(step.input_tokens)}</td><td>{cacheCount(step.cache_read_tokens, step.cache_read_inferred)}</td>
            <td>{rate(step.cache_hit_pct)}</td><td>{count(step.output_tokens)}</td>
            <td>{step.cost_usd == null ? '—' : (step.estimated ? '估算 ' : '') + dollars(step.cost_usd)}</td>
            <td>{states[step.status]}</td>
          </tr>)}</tbody>
        </table>
      </div>}
      <p>每次调用都会计入所带的历史上下文，输入总量累加了这些重复内容。单次输入峰值取本轮最大的一次输入，单位为 Token。</p>
      {row.attempts?.length ? <div className="usage-calls" tabIndex={0}>
        <table aria-label="逐次用量">
          <thead><tr>{['序号', '结果', '输入', '读取占比', '未命中输入', '未缓存输入', '缓存读取', '缓存写入', '输出', '缓存来源']
            .map(s => <th key={s}>{s}</th>)}</tr></thead>
          <tbody>{row.attempts.map((call, i) => <tr key={i}>
            <td>{i + 1}{call.retry != null && call.retry > 0 && ' · 重试 ' + call.retry}</td>
            <td>{states[call.status]}</td><td>{count(call.input_tokens)}</td><td>{rate(call.cache_hit_pct)}</td>
            <td>{count(call.non_hit_input_tokens)}</td><td>{count(call.uncached_input_tokens)}</td>
            <td>{count(call.cache_read_tokens)}</td><td>{count(call.cache_write_tokens)}</td>
            <td>{count(call.output_tokens)}</td><td><Sources row={call} /></td>
          </tr>)}</tbody>
        </table>
      </div> : <p>本轮没有逐次记录，无法还原每次调用的输入规模。</p>}
      <p>缓存读取占比 = 缓存读取 ÷ 输入。未命中输入 = 输入 − 缓存读取，含未缓存输入与缓存写入。仅当分项可由总量唯一确定时使用差额推算，未知显示为 —。实际费用以服务商账单为准。</p>
    </div>
  </dialog>
}

export function UsageDetails({ row, agents }: Details) {
  const [open, show] = useState(false)
  return <>
    <button type="button" className="usage-details" aria-haspopup="dialog" onClick={() => show(true)}>逐次用量</button>
    {open && createPortal(<UsageDialog row={row} agents={agents} close={() => show(false)} />, document.body)}
  </>
}
