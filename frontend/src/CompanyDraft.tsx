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

export type Direction = 'support' | 'opposition' | 'context'
export type FactSelection = { index: number; side: Direction }
const limit = 12

export function defaultEvidence(facts: CompanyDraft['facts']): FactSelection[] {
  return facts.flatMap((fact, index) => fact.state === 'ok' ? [{ index, side: 'context' as const }] : []).slice(0, limit)
}

export function EvidenceChoices({ facts, selected, change }: {
  facts: CompanyDraft['facts']; selected: FactSelection[]; change: (next: FactSelection[]) => void
}) {
  const eligible = facts.filter(fact => fact.state === 'ok').length
  function choose(index: number, side: Direction | '') {
    const next = selected.filter(row => row.index !== index)
    if (side) next.push({ index, side })
    change(next.sort((a, b) => a.index - b.index))
  }
  return <section className="archive-evidence" aria-label="评审证据">
    <div className="evidence-tools">
      <h3 aria-live="polite">评审证据 · 已选 {selected.length} / {eligible} 条</h3>
      <button className="quiet" type="button" disabled={!selected.length} onClick={() => change([])}>清空证据</button>
      <button className="quiet" type="button" disabled={!eligible} onClick={() => change(defaultEvidence(facts))}>恢复默认背景</button>
    </div>
    <p className="draft-hint">仅列出已取得的材料。默认将前 {limit} 条列为背景，每次最多选 {limit} 条。背景仅供核对，不代表支持或反对。保存论点后可再授权评审。</p>
    {!selected.length && <p className="draft-gaps">未选证据仍可保存论点。发起评审前需补充证据并保存新版本。</p>}
    {facts.map((fact, index) => {
      if (fact.state !== 'ok') return null
      const side = selected.find(item => item.index === index)?.side ?? ''
      return <article key={index} className="fact-choice">
        <div>
          <small>#{index + 1} · {labels[fact.kind] ?? '研究资料'} · {fact.date}</small>
          <p>{fact.text}</p>
          <small>{fact.source}</small>
        </div>
        <select aria-label={'证据方向 ' + (index + 1)} value={side} disabled={!side && selected.length >= limit}
          onChange={e => choose(index, e.target.value as Direction | '')}>
          <option value="">未选</option>
          <option value="support">支持</option>
          <option value="opposition">反方</option>
          <option value="context">背景</option>
        </select>
      </article>
    })}
  </section>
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
          <div><span>#{i + 1}</span><time>{fact.date}</time><span>{labels[fact.kind] ?? '研究资料'}</span>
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
