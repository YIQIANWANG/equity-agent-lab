import { useEffect, useRef, type ReactNode } from 'react'
import { X } from 'lucide-react'
import { safeEvidenceUrl } from './api'

export type CompanyDraft = {
  digest: string; symbol: string; title: string; excerpt: string
  hypothesis: string; invalid_if: string; review_on: string; support: string; opposition: string
  gaps: string[]
  facts: {
    kind: string; text: string; date: string; source: string; url: string | null
    state: 'ok' | 'partial' | 'conflict'
  }[]
  event: null | { text: string; date: string; source: string }
  chain: null | { upstream: string; downstream: string; mechanism: string; uncertainty: string }
}

const states = { ok: '已取得', partial: '待核对', conflict: '来源冲突' }
const labels: Record<string, string> = {
  quote: '行情快照', financials: '财务摘要', history: '历史价格', valuation: '估值',
  announcements: '公告索引', originals: '公告原件', news: '新闻线索',
}

export function DraftDialog({ draft, close, busy, children }: {
  draft: CompanyDraft; close: () => void; busy: boolean; children: ReactNode
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const { event, chain } = draft
  useEffect(() => { dialog.current?.showModal() }, [])

  return <dialog ref={dialog} className="draft-dialog" aria-label="公司研究草稿"
    onCancel={e => { e.stopPropagation(); if (busy) e.preventDefault() }}
    onClose={e => { e.stopPropagation(); close() }} onKeyDown={e => e.stopPropagation()}>
    <header><h2>{draft.title}</h2><span>未归档</span>
      <button type="button" className="icon" disabled={busy} aria-label="关闭草稿" onClick={() => dialog.current?.close()}><X /></button>
    </header>
    <div className="draft-body">
      <p className="draft-hint">仅保留在当前服务内存中。服务重启后，未归档材料需重新生成。</p>
      <section>
        <h3>研究论点</h3>
        <p>{draft.hypothesis || '待补充'}</p>
        <dl className="draft-argument">
          <div><dt>支持依据</dt><dd>{draft.support || '待补充'}</dd></div>
          <div><dt>反方证据</dt><dd>{draft.opposition || '待补充'}</dd></div>
          <div><dt>失效条件</dt><dd>{draft.invalid_if || '待补充'}</dd></div>
          <div><dt>建议复核日</dt><dd>{draft.review_on || '待确认'}</dd></div>
        </dl>
      </section>
      {draft.gaps.length > 0 && <section className="draft-gaps"><h3>待补材料与风险</h3>
        <ul>{draft.gaps.map((gap, i) => <li key={i}>{gap}</li>)}</ul></section>}
      <section aria-label="研究依据">
        <h3>研究依据 · {draft.facts.length} 条</h3>
        {draft.facts.map((fact, i) => <article key={i} className="draft-fact">
          <div><time>{fact.date}</time><span>{labels[fact.kind] ?? '研究资料'}</span>
            <span data-state={fact.state}>{states[fact.state]}</span></div>
          <p>{fact.text}</p>
          {fact.url && safeEvidenceUrl(fact.url)
            ? <a href={fact.url} target="_blank" rel="noopener noreferrer">{fact.source}</a>
            : <small>{fact.source}</small>}
        </article>)}
      </section>
      {event && <section><h3>事件线索</h3><p>{event.text}</p>
        <small>{event.date} · {event.source}</small></section>}
      {chain && <section><h3>产业链关系</h3><p>{chain.upstream} → {chain.downstream}</p>
        <p>{chain.mechanism}</p><small>不确定性　{chain.uncertainty}</small></section>}
      <details><summary>报告摘录</summary><p>{draft.excerpt}</p></details>
      {children}
    </div>
  </dialog>
}
