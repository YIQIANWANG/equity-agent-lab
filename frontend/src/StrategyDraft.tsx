import { useEffect, useRef, type ReactNode } from 'react'
import { X } from 'lucide-react'
import { StrategyRules, type Spec } from './StrategyEditor'

export type StrategyDraft = {
  digest: string; title: string; definition: Omit<Spec, 'id'> | null
  source: 'online' | 'unspecified'; symbol: string | null
  start: string | null; end: string | null; benchmark: string | null; mode: 'single' | 'portfolio'
  assumptions: string[]; gaps: string[]
}

const sources = { online: '在线历史数据', unspecified: '数据源待定' }

export function strategyStatus(draft: StrategyDraft) {
  return sources[draft.source] + ' · 未回测'
}

export function StrategyPreview({ draft, close, busy, children }: {
  draft: StrategyDraft; close: () => void; busy: boolean; children: ReactNode
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const { definition, mode } = draft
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
      </section>
      <section><h3>实验范围</h3>
        <dl className="draft-argument">
          <div><dt>验证方式</dt><dd>{mode === 'portfolio' ? '组合验证' : '单股回测'}</dd></div>
          <div><dt>标的</dt><dd>{draft.symbol ?? (mode === 'portfolio' ? '待核对历史股票池' : '待指定')}</dd></div>
          <div><dt>验证区间</dt><dd>{draft.start ?? '待指定'} 至 {draft.end ?? '待指定'}</dd></div>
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
      </details>}
      <section className="strategy-access">
        {mode === 'single' && <p>保存策略后，前往<a href="#validation">历史验证</a>选择日线策略、证券代码和日期。</p>}
        <p>组合实验需选择已保存的策略版本，预检历史股票池、基准和样本外区间，锁定后再单独确认执行。</p>
        <a href="#lab">前往策略实验室预检</a>
      </section>
      {children}
    </div>
  </dialog>
}
