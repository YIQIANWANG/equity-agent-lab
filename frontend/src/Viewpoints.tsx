import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { ArrowUpRight, ChevronDown, RefreshCw } from 'lucide-react'
import { api } from './api'
import { DeleteResearch } from './DeleteResearch'
import type { Thesis } from './Theses'
import './viewpoints.css'

type Report = { id: string; symbol?: string | null; deleted?: boolean }
export type ReportSource = Report & { title: string; version: number; updated: string }
type ThesisIndex = { sources: ReportSource[]; theses: (Thesis & { status: string })[]; refresh: () => void }
type Viewpoint = {
  id: string; report_id: string; title: string; symbol: string; start: string; updated: string; rev: number
  status: 'running' | 'failed' | 'ready'; error?: string; opinions: Record<string, string>
  hypothesis?: string; support?: string[]; opposition?: string[]; invalid_if?: string; description?: string
  verdict?: { status: string; done: boolean; due_on: string; reason: string }
}

function message(e: unknown) {
  return e instanceof Error && !(e instanceof TypeError) ? e.message : '连接中断，请先刷新观点确认结果。'
}

const shanghai = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium',
})
const emptyFilters = { query: '', source: '', status: '', from: '', to: '' }

function ThesisRecords({ index, rows, detail, deletion }: {
  deletion: (row: Thesis | Viewpoint) => ReactNode
  index: ThesisIndex; rows: Viewpoint[]; detail: (row: Viewpoint, deleted: boolean) => ReactNode
}) {
  const [filters, setFilters] = useState(emptyFilters)
  const [open, setOpen] = useState('')
  const sources = new Map(index.sources.map(r => [r.id, r]))
  const records = [...rows, ...index.theses].map(row => {
    const watch = 'origin' in row && row.origin.kind === 'watch' ? row.origin : null
    const source = watch ? undefined : sources.get('origin' in row ? row.origin.id : row.report_id)
    const status = 'origin' in row ? row.status : row.verdict?.status ??
      (row.status === 'running' ? '评审中' : '评审失败')
    const symbol = 'origin' in row ? watch?.label ?? source?.symbol : row.symbol
    const date = source ? shanghai.format(new Date(source.updated)) : ''
    return { row, source, date, watch, symbol, status, due: 'origin' in row ? row.review_on : row.verdict?.due_on }
  }).sort((a, b) =>
    (b.source?.updated ?? '').localeCompare(a.source?.updated ?? '') ||
    b.row.updated.localeCompare(a.row.updated) || a.row.id.localeCompare(b.row.id))
  const documents = new Map(records.flatMap(({ source }) => source ? [[source.id, source] as const] : []))
  const statuses = new Set(records.map(r => r.status))
  const hasWatch = records.some(r => r.watch)
  const invalidSource = filters.source === 'watch' ? !hasWatch : !!filters.source && !documents.has(filters.source)
  const invalidStatus = !!filters.status && !statuses.has(filters.status)
  useEffect(() => {
    if (invalidSource || invalidStatus) setFilters(old => ({
      ...old, source: invalidSource ? '' : old.source, status: invalidStatus ? '' : old.status,
    }))
  }, [invalidSource, invalidStatus])
  const query = filters.query.trim().toLowerCase()
  const invalid = !!filters.to && filters.from > filters.to
  const visible = records.filter(({ row, source, status, date, symbol, watch }) => {
    if (filters.status && status !== filters.status) return false
    if (filters.source && filters.source !== (watch ? 'watch' : source?.id)) return false
    const day = date.slice(0, 10)
    if ((filters.from || filters.to) && (!day || day < filters.from || (filters.to && day > filters.to))) return false
    return !query || [symbol, row.title, row.hypothesis, row.invalid_if, source?.title,
      'description' in row ? row.description : ''].join(' ').toLowerCase().includes(query)
  })
  return <>
    <div className="thesis-filters">
      <label>关键词或股票<input type="search" aria-label="关键词或股票" value={filters.query}
        placeholder="论点、文档或代码" onChange={e => setFilters({ ...filters, query: e.target.value })} /></label>
      <label>研究文档<select aria-label="研究文档" value={filters.source}
        onChange={e => setFilters({ ...filters, source: e.target.value })}>
        <option value="">全部来源</option>
        {[...documents.values()].map(doc => <option key={doc.id} value={doc.id}>
          {doc.title} · v{doc.version} · {shanghai.format(new Date(doc.updated))}{doc.deleted && '（回收站）'}
        </option>)}
        {hasWatch && <option value="watch">自选股记录</option>}
      </select></label>
      <label>论点状态<select aria-label="论点状态" value={filters.status}
        onChange={e => setFilters({ ...filters, status: e.target.value })}>
        <option value="">全部状态</option>
        {[...statuses].map(status => <option key={status}>{status}</option>)}
      </select></label>
      <label>文档起始日期<input type="date" aria-label="文档起始日期" value={filters.from} max={filters.to}
        onChange={e => setFilters({ ...filters, from: e.target.value })} /></label>
      <label>文档结束日期<input type="date" aria-label="文档结束日期" value={filters.to} min={filters.from}
        onChange={e => setFilters({ ...filters, to: e.target.value })} /></label>
      <button className="quiet" onClick={() => setFilters(emptyFilters)}>重置筛选</button>
    </div>
    {invalid ? <p role="alert" className="problem">起始日期不能晚于结束日期。</p>
      : !records.length ? <p>暂无论点。<a href="#reports">前往研究文档</a>，选择报告后发起五方评审。</p>
      : !visible.length ? <p role="status">没有符合筛选条件的论点。</p>
      : <div role="list" aria-label="论点列表">
        <div className="thesis-columns thesis-column-head" aria-hidden="true">
          <span>论点 · {visible.length}</span><span>研究文档</span>
          <span title="上海时间，同一文档按论点更新时间倒序">文档创建时间 ↓</span>
          <span>状态 / 复核日期</span><span>操作</span>
        </div>
        {visible.map(({ row, source, date, watch, symbol, status, due }) =>
          <div key={row.id} className="thesis-record" role="listitem">
            <div className="thesis-columns">
              <div>
                <strong>{'origin' in row ? row.title : row.hypothesis || row.title}</strong>
                {'origin' in row && <span>{row.hypothesis}</span>}
                {symbol && <small>{symbol}</small>}
              </div>
              {watch ? <a href={'#watch/' + watch.id + '/' + watch.version}>自选股记录<ArrowUpRight /></a>
                : source ? <a href={'#reports/' + source.id}>{source.title} · v{source.version}
                  {source.deleted && '（回收站）'}<ArrowUpRight /></a> : <span>文档不可用</span>}
              {source ? <time dateTime={source.updated}>{date}</time> : <span>—</span>}
              <div><span className="thesis-state" data-status={status}>{status}</span>{due && <small>{due}</small>}</div>
              <div className="thesis-actions">
                {'origin' in row ? <a href={'#theses/' + row.id}>查看详情</a>
                  : <button aria-expanded={open === row.id} onClick={() => setOpen(open === row.id ? '' : row.id)}>
                    {open === row.id ? '收起详情' : '查看详情'}<ChevronDown />
                  </button>}
                {deletion(row)}
              </div>
            </div>
            {open === row.id && !('origin' in row) &&
              <div className="viewpoints">{detail(row, !source || !!source.deleted)}</div>}
          </div>)}
      </div>}
  </>
}

export function Viewpoints({ token, report, index }: { token: string; report?: Report; index?: ThesisIndex }) {
  const [rows, setRows] = useState<Viewpoint[]>()
  const [revision, refresh] = useState(0)
  const [readError, readFail] = useState('')
  const [error, fail] = useState('')
  const [busy, setBusy] = useState(false)
  const [symbol, setSymbol] = useState(report?.symbol ?? '')
  const [consent, authorize] = useState(false)
  const request = useRef<{ symbol: string; id: string } | null>(null)
  const path = report ? 'viewpoints?report_id=' + encodeURIComponent(report.id) : 'viewpoints'
  useEffect(() => {
    if (busy) return
    const controller = new AbortController()
    let timer = 0
    const load = async () => {
      try {
        const data = await api<Viewpoint[]>(path, token, undefined, controller.signal)
        if (controller.signal.aborted) return
        readFail('')
        setRows(data)
        if (data.some(r => r.status === 'running')) timer = window.setTimeout(load, 1500)
      } catch (e) {
        if (!controller.signal.aborted) readFail(message(e))
      }
    }
    void load()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [path, token, revision, busy])

  const blocked = busy || !rows || !!readError
  const running = rows?.some(r => r.status === 'running')
  async function send(endpoint: string, body: object) {
    if (blocked) return
    fail('')
    setBusy(true)
    try {
      const row = await api<Viewpoint>(endpoint, token, body)
      if (endpoint === 'viewpoints') request.current = null
      setRows(old => [row, ...(old ?? []).filter(r => r.id !== row.id)])
    } catch (e) {
      fail(message(e))
    } finally {
      setBusy(false)
    }
  }
  function analyze(event: FormEvent) {
    event.preventDefault()
    const code = symbol.trim().toUpperCase()
    if (!report || report.deleted || blocked || running || !code || !consent) return
    // A lost response must not turn another click into a second paid request.
    if (request.current?.symbol !== code) request.current = { symbol: code, id: crypto.randomUUID() }
    authorize(false)
    void send('viewpoints', { report_id: report.id, symbol: code, request_id: request.current.id, authorized: true })
  }
  function retry(row: Viewpoint) {
    if (window.confirm('授权沿用本次评审原先绑定的模型，重试未完成的步骤？保留已完成的评审，最多调用五次，可能产生费用。')) {
      void send('viewpoints/' + encodeURIComponent(row.id) + '/retry', {
        authorized: true, rev: row.rev, request_id: crypto.randomUUID(),
      })
    }
  }

  function deletion(row: Thesis | Viewpoint) {
    return <DeleteResearch token={token} kind={'origin' in row ? 'thesis' : 'viewpoint'}
      id={row.id} title={row.title} stamp={row.updated}
      disabled={blocked || (!('origin' in row) && row.status === 'running')} onDeleted={() => {
        fail('')
        if ('origin' in row) index?.refresh()
        else {
          setRows(old => old?.filter(item => item.id !== row.id))
          refresh(n => n + 1)
        }
      }} />
  }

  function detail(row: Viewpoint, deleted: boolean) {
    const entries = Object.entries(row.opinions)
    const result = row.verdict
    return <article key={row.id} className={'viewpoint-' + row.status}>
      <div className="viewpoint-bar">
        <strong>{row.symbol}</strong><time>{row.start}</time>
        {!index && deletion(row)}
      </div>
      {row.status === 'running' && <p role="status">评审进行中 · 已完成 {entries.length}/5</p>}
      {row.status === 'failed' && <div className="viewpoint-bar">
        <p className="problem">{row.error || '评审失败'}</p>
        {!deleted && <button className="quiet" disabled={blocked || rows?.some(r => r.report_id === row.report_id && r.status === 'running')}
          onClick={() => retry(row)}>重试失败步骤</button>}
      </div>}
      {result && <>
        <div className="viewpoint-rule">
          <strong>{row.description}</strong>
          <p>核心假设　{row.hypothesis}</p>
          <p>失效条件　{row.invalid_if}</p>
        </div>
        <div className="viewpoint-evidence">
          <div><strong>支持论据</strong>{row.support?.map((text, i) => <p key={i}>{text}</p>)}</div>
          <div><strong>反方证据</strong>{row.opposition?.map((text, i) => <p key={i}>{text}</p>)}</div>
        </div>
        <div className="viewpoint-bar">
          <strong>判断复盘 · {result.status}</strong>
          <span>复核日期 {result.due_on}</span>
          <a href="#events">事件日历</a>
          {!result.done && <button className="quiet" disabled={blocked}
            onClick={() => send('viewpoints/' + encodeURIComponent(row.id) + '/check', {})}>核验观点</button>}
        </div>
        <p>{result.reason}</p>
      </>}
      {!!entries.length && <details>
        <summary>五方意见 · {entries.length}/5</summary>
        {entries.map(([role, opinion]) => <p key={role}><strong>{role}</strong>　{opinion}</p>)}
      </details>}
    </article>
  }

  return <section className={index ? 'panel thesis-records' : 'panel viewpoints'}>
    <div className="viewpoint-bar">
      <h2>{index ? '全部论点' : '五方评审与复盘'}</h2>
      <button className="quiet" disabled={busy} onClick={() => {
        fail('')
        refresh(n => n + 1)
        index?.refresh()
      }}><RefreshCw />{index ? '刷新论点' : '刷新观点'}</button>
    </div>
    {report && !report.deleted && <form onSubmit={analyze}>
      <label>核验标的<input aria-label="核验标的" placeholder="沪深股票代码" required maxLength={9}
        value={symbol} disabled={!!report.symbol || busy || running}
        onChange={e => { setSymbol(e.target.value); authorize(false) }} /></label>
      <label><input type="checkbox" aria-label="授权五方评审" checked={consent} disabled={blocked || running}
        onChange={e => authorize(e.target.checked)} />授权五方评审</label>
      <button className="action primary" disabled={blocked || running || !consent || !symbol.trim()}>分析报告</button>
      <p>本次将把此版本的报告和标的交给投研助手的模型，最多调用五次，可能产生费用。观点生成后自动加入事件日历并定期核验。</p>
    </form>}
    {(readError || error) && <p role="alert" className="problem">{readError || error}</p>}
    {!rows && !readError && <p role="status">正在读取观点…</p>}
    {rows && (index ? <ThesisRecords index={index} rows={rows} detail={detail} deletion={deletion} />
      : rows.map(row => detail(row, !!report?.deleted)))}
  </section>
}
