import { useEffect, useRef, type ReactNode } from 'react'
import { X } from 'lucide-react'
import { StrategyRules, type Spec } from './StrategyEditor'

export type StrategyDraft = {
  digest: string; title: string; definition: Omit<Spec, 'id'> | null
  source: 'sample' | 'online' | 'unspecified'; symbol: string | null
  start: string | null; end: string | null; benchmark: string | null; mode: 'single' | 'portfolio'
  assumptions: string[]; gaps: string[]
  preflight_id?: string; run_sha256?: string; fills?: number
  summary: { return_pct: number; max_drawdown_pct: number } | null
}

const sources = { sample: '合成样本', online: '在线历史数据', unspecified: '数据源待定' }

export function strategyStatus(draft: StrategyDraft) {
  return sources[draft.source] + ' · ' + (draft.summary ? '回测预览' : '未回测')
}

export function StrategyPreview({ draft, close, busy, children }: {
  draft: StrategyDraft; close: () => void; busy: boolean; children: ReactNode
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const { definition, summary, mode, source } = draft
  useEffect(() => { dialog.current?.showModal() }, [])

  return <dialog ref={dialog} className="draft-dialog" aria-label="策略草稿预览"
    onCancel={e => { e.stopPropagation(); if (busy) e.preventDefault() }}
    onClose={e => { e.stopPropagation(); close() }} onKeyDown={e => e.stopPropagation()}>
    <header><h2>{draft.title}</h2><span>未保存</span>
      <button type="button" className="icon" disabled={busy} aria-label="关闭策略预览" onClick={() => dialog.current?.close()}><X /></button>
    </header>
    <div className="draft-body">
      <section className="strategy-preview">
        <h3>{strategyStatus(draft)}</h3>
        {summary && <p><span>区间收益 <b>{summary.return_pct.toFixed(4)}%</b></span>
          <span>最大回撤 <b>{summary.max_drawdown_pct.toFixed(4)}%</b></span>
          {draft.fills != null && <span>成交 <b>{draft.fills} 笔</b></span>}</p>}
        {draft.preflight_id && <p>只读预检 · 未锁定实验</p>}
        {source === 'sample' && <small>合成数据只用于检查规则和计算流程，不能作为历史业绩。</small>}
      </section>
      <section><h3>实验范围</h3>
        <dl className="draft-argument">
          <div><dt>验证方式</dt><dd>{mode === 'portfolio' ? '组合验证' : '单股回测'}</dd></div>
          <div><dt>标的</dt><dd>{draft.symbol ?? (draft.preflight_id ? '合成历史股票池'
            : mode === 'portfolio' ? '待核对历史股票池' : '待指定')}</dd></div>
          <div><dt>样本区间</dt><dd>{draft.start ?? '待指定'} 至 {draft.end ?? '待指定'}</dd></div>
          <div><dt>基准</dt><dd>{draft.benchmark ?? '未指定'}</dd></div>
          {definition && <div><dt>初始资金</dt><dd>¥{definition.initial_cash.toLocaleString('zh-CN')}</dd></div>}
        </dl>
      </section>
      {draft.gaps.length > 0 && <section className="draft-gaps"><h3>需补充或核对</h3>
        <ul>{draft.gaps.map((gap, i) => <li key={i}>{gap}</li>)}</ul></section>}
      {definition ? <section aria-label="策略规则"><h3>策略规则与成本</h3>
        <StrategyRules spec={definition} /></section>
        : <p className="draft-hint">尚未解析出完整规则。请明确买入、退出条件及参数。</p>}
      {draft.assumptions.length > 0 && <section><h3>实验假设</h3>
        <ul className="strategy-assumptions">{draft.assumptions.map((item, i) => <li key={i}>{item}</li>)}</ul>
      </section>}
      {definition && <details><summary>完整策略定义</summary>
        <pre>{JSON.stringify(definition, null, 2)}</pre>
        {draft.preflight_id && <small>预检编号　{draft.preflight_id}</small>}
        {draft.run_sha256 && <small>回测指纹　{draft.run_sha256}</small>}
      </details>}
      <section className="strategy-access">
        <p>组合实验需选择已保存的策略版本，预检历史股票池、基准和样本外区间，锁定后再单独确认执行。</p>
        <a href="#lab">前往策略实验室预检</a>
      </section>
      {children}
    </div>
  </dialog>
}
