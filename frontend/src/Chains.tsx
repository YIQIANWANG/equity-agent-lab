import { useEffect, useRef, useState, type FormEvent } from 'react'
import {
  ArrowRight, ArrowUpRight, Building2, ChevronDown, Layers, MessageCircle,
  Network, NotebookPen, Pencil, Plus, Search, Trash2,
} from 'lucide-react'
import { api } from './api'
import './chains.css'

const degrees = { supported: '有据可查', inferred: '研究推断', unverified: '待核实' }
const directions = { upstream: '上游', downstream: '下游' }
type Point = { kind: 'company' | 'stage'; name: string; symbol: string }
type Relation = {
  upstream: Point; downstream: Point; mechanism: string; source: string; date: string
  confidence: keyof typeof degrees; uncertainty: string; thesis_id: string | null
}
type Version = { id: string; title: string; version: number }
type Chain = Version & { series_id: string; updated: string; scope: string; relations: Relation[] }
type Collection = { today: string; items: Chain[]; theses: Version[] }
type Index = Collection & { titles: Map<string, string>; thesisLabels: Map<string, string> }
type Path = { chain_id: string; direction: keyof typeof directions; steps: number[] }
type Result = { company: string; paths: Path[]; truncated: boolean }
type Props = { token: string; route: string; discuss: (kind: string, id: string) => void }
const url = (id: string) => '#chains/' + id
const stamp = (time: string) => new Date(time).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
const errorText = (e: unknown) => e instanceof Error && !(e instanceof TypeError)
  ? e.message : '连接中断，请核对当前版本后重试。'

// Keep the original title untouched when a user revises a similarly named chain.
function titles(rows: Version[]) {
  const counts = new Map<string, number>()
  const key = (row: Version) => row.title + ' · v' + row.version
  for (const row of rows) counts.set(key(row), (counts.get(key(row)) ?? 0) + 1)
  return new Map(rows.map(row => [row.id, row.title + (counts.get(key(row)) === 1 ? '' : ' · ' + row.id.slice(0, 8))]))
}

function blank(upstream?: Point, thesis?: string): Relation {
  return {
    upstream: upstream ?? { kind: 'company', name: '', symbol: '' },
    downstream: { kind: upstream ? 'company' : 'stage', name: '', symbol: '' },
    mechanism: '', source: '', date: '', confidence: 'unverified', uncertainty: '', thesis_id: thesis ?? null,
  }
}

function Endpoint({ point, label, number, change }: {
  point: Point; label: string; number: number; change: (point: Point) => void
}) {
  const company = point.kind === 'company'
  return <div className="chain-end">
    <b>{label}</b>
    <select aria-label={label + '类型 ' + number} value={point.kind} onChange={e =>
      change({ ...point, kind: e.target.value as Point['kind'], symbol: '' })}>
      <option value="company">公司</option><option value="stage">关键环节</option>
    </select>
    <input required maxLength={60} placeholder={company ? '公司名称' : '环节名称'}
      aria-label={label + '名称 ' + number} value={point.name}
      onChange={e => change({ ...point, name: e.target.value })} />
    {company && <input maxLength={16} placeholder="沪深代码（选填）"
      aria-label={label + '代码 ' + number} value={point.symbol}
      onChange={e => change({ ...point, symbol: e.target.value })} />}
  </div>
}

function Editor({ token, index, thesis, previous, cancel }: {
  token: string; index: Index; thesis?: string; previous?: Chain; cancel: () => void
}) {
  const [rows, setRows] = useState(() => previous?.relations ?? [blank(undefined, thesis)])
  const [request] = useState(() => crypto.randomUUID())
  const [authorized, confirm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')
  function reset() { confirm(false); fail('') }
  function change(items: Relation[]) { reset(); setRows(items) }
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!authorized || busy) return
    const form = event.currentTarget
    const fields = new FormData(form)
    reset()
    setBusy(true)
    try {
      const saved = await api<Chain>('chains', token, {
        request_id: request, previous_id: previous?.id ?? null, authorized,
        title: fields.get('title'), scope: fields.get('scope'), relations: rows,
      })
      if (form.isConnected) location.hash = url(saved.id)
    } catch (e) { fail(errorText(e)) }
    finally { setBusy(false) }
  }
  return <form autoComplete="off" onSubmit={save}>
    <div className="page-heading">
      <h1>{previous ? '修订产业链' : '新建产业链'}</h1>
      <button type="button" className="quiet" disabled={busy} onClick={cancel}>取消</button>
    </div>
    <fieldset className="chain-form" disabled={busy}>
      <section className="panel chain-fields">
        <label>产业链名称<input required name="title" maxLength={80} defaultValue={previous?.title}
          onChange={reset} placeholder="例如，动力电池材料" /></label>
        <label>研究范围<input required name="scope" maxLength={300} defaultValue={previous?.scope}
          onChange={reset} placeholder="说明产品、区域、客户或使用场景" /></label>
      </section>
      <p className="chain-muted">按上游到下游的方向填写，至少包含一家公司。重复出现的公司或环节请沿用同一名称和代码。</p>
      {rows.map((row, i) => {
        const number = i + 1
        const patch = (fields: Partial<Relation>) =>
          change(rows.map((r, j) => i === j ? { ...r, ...fields } : r))
        return <section className="panel chain-edit" key={i}>
          <div className="chain-bar">
            <h2>关系 {number}</h2>
            <button type="button" className="icon" aria-label={'移除关系 ' + number} disabled={rows.length === 1}
              onClick={() => change(rows.filter((_, j) => j !== i))}><Trash2 /></button>
          </div>
          <div className="chain-pair">
            <Endpoint label="上游" point={row.upstream} number={number} change={upstream => patch({ upstream })} />
            <ArrowRight />
            <Endpoint label="下游" point={row.downstream} number={number} change={downstream => patch({ downstream })} />
          </div>
          <div className="chain-fields">
            <label>影响机制<textarea required rows={2} maxLength={400} aria-label={'影响机制 ' + number}
              placeholder="例如，原材料价格怎样传导到采购成本？" value={row.mechanism}
              onChange={e => patch({mechanism: e.target.value})} /></label>
            <label>不确定性<textarea required rows={2} maxLength={300} aria-label={'不确定性 ' + number}
              placeholder="哪些条件尚未核实，什么变化会让判断失效？" value={row.uncertainty}
              onChange={e => patch({uncertainty: e.target.value})} /></label>
            <label>来源定位<input required maxLength={300} aria-label={'来源定位 ' + number}
              value={row.source} placeholder="报告名称、页码或公告编号" onChange={e => patch({source: e.target.value})} /></label>
            <div className="chain-fields">
              <label>证据可得日<input type="date" required max={index.today} aria-label={'证据可得日 ' + number}
                value={row.date} onChange={e => patch({date: e.target.value})} /></label>
              <label>证据性质<select aria-label={'证据性质 ' + number} value={row.confidence}
                onChange={e => patch({confidence: e.target.value as Relation['confidence']})}>
                {Object.entries(degrees).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </select></label>
            </div>
          </div>
          <label>关联论点<select aria-label={'关联论点 ' + number} value={row.thesis_id ?? ''}
            onChange={e => patch({thesis_id: e.target.value || null})}>
            <option value="">不关联论点</option>
            {index.theses.map(t => <option key={t.id} value={t.id}>{index.thesisLabels.get(t.id)} · v{t.version}</option>)}
          </select></label>
        </section>
      })}
      <div className="chain-bar">
        <button type="button" className="quiet" disabled={rows.length >= 32}
          onClick={() => change([...rows, blank(rows[rows.length - 1].downstream)])}><Plus />添加关系</button>
        <span className="chain-muted">沿用上一条的下游，可改为其他节点。已填 {rows.length} / 32</span>
      </div>
      <section className="panel chain-bar">
        <div className="chain-grow">
          <label className="chain-consent"><input type="checkbox" required checked={authorized}
            onChange={e => confirm(e.target.checked)} />已核对全部关系及证据</label>
          <p className="chain-muted">仅保存研究摘要和出处。请勿填入凭据或原始数据。已保存的版本会保留。</p>
        </div>
        <button className="action primary" disabled={!authorized || busy}>
          {busy ? '保存中…' : previous ? '保存新版本' : '保存产业链'}
        </button>
      </section>
      {error && <p className="problem" role="alert">{error}</p>}
    </fieldset>
  </form>
}

function Flow({ edges, lookup }: { edges: Relation[]; lookup?: (point: Point) => void }) {
  const points = [edges[0].upstream, ...edges.map(r => r.downstream)]
  return <span className="chain-flow">{points.map((point, i) => {
    const company = point.kind === 'company'
    const content = <>{company ? <Building2 /> : <Layers />}
      <span>{point.name}{point.symbol && <small>{point.symbol}</small>}</span></>
    return <span className="chain-step" key={i}>
      {i > 0 && <ArrowRight aria-label="流向" />}
      {lookup && company ? <button className="chain-company" title="在此版本反查路径"
        onClick={() => lookup(point)}>{content}</button>
        : <span className={company ? 'chain-company' : 'chain-stage'}>{content}</span>}
    </span>
  })}</span>
}

function Evidence({ edge, index }: { edge: Relation; index: Index }) {
  const thesis = index.theses.find(t => t.id === edge.thesis_id)
  return <div className="chain-evidence">
    <span className={'chain-degree ' + edge.confidence}>{degrees[edge.confidence]}</span>
    <p>{edge.mechanism}</p>
    <small>可得日 {edge.date} · {edge.source}</small>
    <small>不确定性　{edge.uncertainty}</small>
    {thesis && <a href={'#theses/' + thesis.id}><NotebookPen />{index.thesisLabels.get(thesis.id)} · v{thesis.version}<ArrowUpRight /></a>}
  </div>
}

function Paths({ result, index, close }: { result: Result; index: Index; close: () => void }) {
  const byId = new Map(index.items.map(item => [item.id, item]))
  if (result.paths.some(p => !byId.has(p.chain_id))) {
    return <p className="problem" role="alert">产业链版本已变化，请刷新页面后重新查询。</p>
  }
  if (!result.paths.length) return <div className="panel empty-block">
    <Search /><strong>未找到「{result.company}」的影响路径</strong>
    <p>请核对公司全名、沪深代码与查询范围。</p>
  </div>
  return <>
    <p className="chain-muted">与「{result.company}」相关的路径按上游到下游排列。展开后逐段核实，关系本身不能证明利润影响。</p>
    {result.truncated && <p className="chain-warning" role="status">结果已截断，最多追溯 6 跳、展示 100 条。请缩小查询范围。</p>}
    {(['upstream', 'downstream'] as const).map(direction => {
      const paths = result.paths.filter(p => p.direction === direction)
      const label = directions[direction] + '路径'
      return <section className="panel chain-paths" key={direction}>
        <h2>{label} <small>{paths.length}</small></h2>
        {!paths.length && <p className="chain-muted">本次结果没有{label}。</p>}
        {paths.map(({chain_id, steps}, i) => {
          const chain = byId.get(chain_id)!
          const edges = steps.map(step => chain.relations[step])
          return <details key={i}>
            <summary aria-label={label + ' ' + (i + 1)}>
              <Flow edges={edges} />
              <small>{index.titles.get(chain.id)} · v{chain.version} · {steps.length} 跳</small><ChevronDown />
            </summary>
            {edges.map((edge, n) => <div className="chain-segment" key={n}>
              <b>{edge.upstream.name} → {edge.downstream.name}</b>
              <Evidence edge={edge} index={index} />
            </div>)}
            <a href={url(chain_id)} onClick={close}>查看产业链版本<ArrowUpRight /></a>
          </details>
        })}
      </section>
    })}
  </>
}

function Browse({ index, current, token, initial, discuss, revise }: {
  index: Index; current?: Chain; token: string; initial: string; discuss: Props['discuss']; revise: () => void
}) {
  const [input, type] = useState(initial)
  const [local, limit] = useState(false)
  const [query, search] = useState(initial ? { company: initial, id: '' } : null)
  const [result, show] = useState<Result>()
  const [error, fail] = useState('')
  const form = useRef<HTMLFormElement>(null)
  const latest = new Map<string, Chain>()
  for (const row of index.items) {
    if (row.version > (latest.get(row.series_id)?.version ?? 0)) latest.set(row.series_id, row)
  }
  const versions = index.items.filter(r => r.series_id === current?.series_id).sort((a, b) => b.version - a.version)

  useEffect(() => {
    if (!query) return
    let stale = false
    const path = 'chains/paths?company=' + encodeURIComponent(query.company)
      + (query.id ? '&version_id=' + query.id : '')
    api<Result>(path, token).then(data => { if (!stale) show(data) })
      .catch(e => { if (!stale) fail(errorText(e)) })
    return () => { stale = true }
  }, [query, token])

  function lookup(company: string, scoped: boolean) {
    show(undefined)
    fail('')
    search(company ? { company, id: scoped && current ? current.id : '' } : null)
  }
  function find(point: Point) {
    const term = point.symbol || point.name
    type(term)
    limit(true)
    lookup(term, true)
    form.current?.scrollIntoView({block: 'start'})
  }
  return <>
    <form className="panel chain-search" ref={form}
      onSubmit={e => { e.preventDefault(); lookup(input.trim(), local) }}>
      <label>公司名称或代码<input required maxLength={60} placeholder="公司全名或沪深股票代码"
        value={input} onChange={e => { type(e.target.value); lookup('', local) }} /></label>
      <label>查询范围<select value={local ? 'current' : 'all'} aria-label="查询范围"
        onChange={e => { limit(e.target.value === 'current'); lookup('', false) }}>
        <option value="all">各产业链最新版</option>
        {current && <option value="current">本版 · {index.titles.get(current.id)} v{current.version}</option>}
      </select></label>
      <button className="action primary" disabled={!input.trim()}><Search />反查路径</button>
      {query && <button type="button" className="quiet" onClick={() => lookup('', false)}>返回研究列表</button>}
    </form>
    {query ? error ? <p role="alert" className="problem">{error}</p> : result
      ? <Paths index={index} result={result} close={() => lookup('', false)} />
      : <p role="status">正在查询路径…</p>
      : !current ? <div className="panel empty-block"><Network /><strong>还没有产业链研究</strong>
        <p>新建产业链，记录公司与关键环节的关系，再按公司反查影响路径。</p></div>
      : <div className="chain-grid">
        <nav className="panel chain-list" aria-label="产业链列表">
          <h2>全部产业链 · {latest.size}</h2>
          {[...latest.values()].map(row => <button key={row.id} aria-pressed={row.series_id === current.series_id}
            onClick={() => { location.hash = url(row.id) }}>
            <strong>{index.titles.get(row.id)}</strong><small>v{row.version} · {row.relations.length} 条关系</small>
          </button>)}
        </nav>
        <article className="panel chain-detail">
          <div className="chain-bar">
            <h2>{index.titles.get(current.id)}</h2>
            <select aria-label="产业链版本" value={current.id} onChange={e => { location.hash = url(e.target.value) }}>
              {versions.map(r => <option key={r.id} value={r.id}>v{r.version} · {stamp(r.updated)}</option>)}
            </select>
          </div>
          <p className="chain-scope">{current.scope}</p>
          <div className="chain-bar">
            <small className="chain-grow">从上游到下游 · 点击公司反查本版路径</small>
            {versions[0].id === current.id && <button className="quiet" onClick={revise}><Pencil />修订产业链</button>}
            <button className="action primary" onClick={() => discuss('chain', current.id)}>
              <MessageCircle />讨论此版本</button>
          </div>
          {current.relations.map((edge, i) => <section className="chain-relation" key={i}>
            <Flow edges={[edge]} lookup={find} />
            <Evidence edge={edge} index={index} />
          </section>)}
        </article>
      </div>}
  </>
}

export function Chains({ token, route, discuss }: Props) {
  const target = route.match(/^chains\/([a-f0-9]{64})$/)?.[1]
  const company = route.match(/^chains\/company\/([a-zA-Z0-9.]{1,16})$/)?.[1]
  const thesis = route.match(/^chains\/new\/([a-f0-9]{64})$/)?.[1]
  const [attempt, retry] = useState(0)
  const [index, load] = useState<Index>()
  const [error, fail] = useState('')
  const [editor, edit] = useState<{ previous?: Chain }>()
  useEffect(() => {
    let stale = false
    fail('')
    api<Collection>('chains', token).then(data => {
      if (!stale) load({ ...data, titles: titles(data.items), thesisLabels: titles(data.theses) })
    })
      .catch(e => { if (!stale) fail(errorText(e)) })
    return () => { stale = true }
  }, [token, attempt])
  if (!target && !company && !thesis && route !== 'chains') return <p className="problem">产业链地址无效。</p>
  if (error) return <p className="problem" role="alert">{error}
    <button onClick={() => retry(n => n + 1)}>重新读取</button></p>
  if (!index) return <p role="status">正在读取产业链…</p>
  if (thesis && !index.theses.some(t => t.id === thesis)) return <p className="problem" role="alert">找不到关联的论点版本。</p>
  const current = target ? index.items.find(r => r.id === target) : index.items[0]
  if (target && !current) return <p className="problem" role="alert">找不到该产业链版本。</p>
  if (editor || thesis) return <div className="chains">
    <Editor token={token} index={index} previous={editor?.previous} thesis={thesis}
      cancel={() => { if (thesis) location.hash = '#theses/' + thesis; else edit(undefined) }} />
  </div>
  return <div className="chains">
    <div className="page-heading"><h1>产业链研究</h1>
      <button className="action primary" onClick={() => edit({})}><Plus />新建产业链</button>
    </div>
    <Browse token={token} index={index} current={current} initial={company ?? ''}
      discuss={discuss} revise={() => edit({previous: current})} />
  </div>
}
