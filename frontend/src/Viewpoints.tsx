import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api } from './api'
import './viewpoints.css'

type Report = { id: string; symbol?: string | null; deleted?: boolean }
type Viewpoint = {
  id: string; report_id: string; title: string; symbol: string; start: string
  status: 'running' | 'failed' | 'ready'; error?: string; opinions: Record<string, string>
  hypothesis?: string; support?: string[]; opposition?: string[]; invalid_if?: string; description?: string
  verdict?: { status: string; done: boolean; due_on: string; reason: string }
}

function message(e: unknown) {
  return e instanceof Error && !(e instanceof TypeError) ? e.message : '连接中断，请先刷新观点确认结果。'
}

export function Viewpoints({ token, report }: { token: string; report?: Report }) {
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
    if (window.confirm('授权研究模型重试未完成的步骤？保留已完成的评审，最多调用五次，可能产生费用。')) {
      void send('viewpoints/' + encodeURIComponent(row.id) + '/retry', { authorized: true })
    }
  }

  return <section className="panel viewpoints">
    <div className="viewpoint-bar">
      <h2>{report ? '五方评审与复盘' : '报告观点与复盘'}</h2>
      <button className="quiet" disabled={busy} onClick={() => { fail(''); refresh(n => n + 1) }}>刷新观点</button>
    </div>
    {report && !report.deleted && <form onSubmit={analyze}>
      <label>核验标的<input aria-label="核验标的" placeholder="沪深股票代码" required maxLength={9}
        value={symbol} disabled={!!report.symbol || busy || running}
        onChange={e => { setSymbol(e.target.value); authorize(false) }} /></label>
      <label><input type="checkbox" aria-label="授权五方评审" checked={consent} disabled={blocked || running}
        onChange={e => authorize(e.target.checked)} />授权五方评审</label>
      <button className="action primary" disabled={blocked || running || !consent || !symbol.trim()}>分析报告</button>
      <p>本次将把此版本的报告和标的交给研究模型，最多调用五次，可能产生费用。观点生成后自动加入事件日历并定期核验。</p>
    </form>}
    {(readError || error) && <p role="alert" className="problem">{readError || error}</p>}
    {!rows && !readError && <p role="status">正在读取观点…</p>}
    {!report && rows?.length === 0 && <p>暂无报告观点。<a href="#reports">前往研究文档</a>，选择报告后发起五方评审。</p>}
    {rows?.map(row => {
      const entries = Object.entries(row.opinions)
      const result = row.verdict
      return <article key={row.id} className={'viewpoint-' + row.status}>
        <div className="viewpoint-bar">
          {!report && <strong>{row.title}</strong>}
          <strong>{row.symbol}</strong><time>{row.start}</time>
          {!report && <a href={'#reports/' + encodeURIComponent(row.report_id)}>查看原报告</a>}
        </div>
        {row.status === 'running' && <p role="status">评审进行中 · 已完成 {entries.length}/5</p>}
        {row.status === 'failed' && <div className="viewpoint-bar">
          <p className="problem">{row.error || '评审失败'}</p>
          {!report?.deleted && <button className="quiet" disabled={blocked || rows.some(r => r.report_id === row.report_id && r.status === 'running')}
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
    })}
  </section>
}
