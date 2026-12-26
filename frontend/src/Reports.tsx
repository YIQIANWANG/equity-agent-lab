import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { BookOpen, Download, GitCompareArrows, MessageCircle, RotateCcw, Trash2 } from 'lucide-react'
import { api } from './api'
import { detail, errorText, useReports, type Report } from './useReports'
import { SourceImport } from './SourceImport'
import { ReportGraph, appendGraph } from './ReportGraph'
import { Viewpoints } from './Viewpoints'
import './archive-panel.css'
import './reports.css'

const ReportText = lazy(() => import('./ReportText'))

type Comparison = {
  before_id: string; after_id: string
  lines: { kind: 'same' | 'added' | 'removed'; text: string }[]
}

function Compare({ versions, current, token }: { versions: Report[]; current: Report; token: string }) {
  const others = versions.filter(r => r.id !== current.id)
  const [id, setId] = useState(others.find(r => r.id === current.previous_id)?.id ?? others[0]?.id)
  const before = others.find(row => row.id === id)
  const [diff, setDiff] = useState<Comparison>()
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')

  async function compare() {
    setBusy(true)
    fail('')
    setDiff(undefined)
    try {
      const result = await api<Comparison>('reports/' + encodeURIComponent(id) + '/compare/' + encodeURIComponent(current.id), token)
      if (result.before_id !== id || result.after_id !== current.id) throw new Error('对比版本不匹配，请重新打开报告。')
      setDiff(result)
    } catch (e) {
      fail(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  if (!before) return null
  return <div className="panel">
    <div className="report-bar">
      <h2>版本对比</h2>
      <select aria-label="对比版本" disabled={busy} value={id} onChange={e => {
        setId(e.target.value)
        setDiff(undefined)
        fail('')
      }}>
        {others.map(r => <option key={r.id} value={r.id}>v{r.version}</option>)}
      </select>
      <span>→ v{current.version}</span>
      <button disabled={busy} className="quiet" onClick={compare}><GitCompareArrows />对比正文</button>
    </div>
    {error && <p role="alert" className="problem">{error}</p>}
    {diff && <>
      <div className="version-sources">
        {[before, current].map(row => <div key={row.id}>
          <strong>v{row.version} · {row.evidence_date}</strong><p>{row.source}</p>
        </div>)}
      </div>
      <div className="version-diff">{diff.lines.map(({ kind, text }, i) =>
        <div key={i} className={kind}><span>{kind === 'added' ? '+' : kind === 'removed' ? '−' : ' '}</span>
          <span>{text}</span></div>)}</div>
    </>}
  </div>
}

function download(report: Report) {
  // Store only text nodes. Neither the report nor a pasted source is trusted HTML.
  const doc = document.implementation.createHTMLDocument(report.title)
  doc.documentElement.lang = 'zh-CN'
  const encoding = doc.createElement('meta')
  encoding.setAttribute('charset', 'utf-8')
  const policy = doc.createElement('meta')
  policy.httpEquiv = 'Content-Security-Policy'
  policy.content = "default-src 'none'; style-src 'unsafe-inline'"
  doc.head.prepend(encoding, policy)
  const style = doc.createElement('style')
  style.textContent = 'body{font:16px/1.85 system-ui,sans-serif;max-width:48rem;margin:auto;padding:2em;color:#182f34;overflow-wrap:anywhere}p{white-space:pre-wrap}h1{font-size:1.6em}h2{font-size:1.15em;color:#087b69}'
  doc.head.append(style)
  function add(tag: string, value: string) {
    const node = doc.createElement(tag)
    node.textContent = value
    doc.body.append(node)
  }
  add('h1', report.title)
  add('p', [report.symbol, 'v' + report.version, report.evidence_date].filter(Boolean).join(' · '))
  if (report.summary && !report.excerpt.startsWith(report.summary)) add('p', report.summary)
  add('p', report.excerpt)
  if (report.graph) appendGraph(doc, report.graph)
  add('h2', '证据来源')
  add('p', report.source)
  const blob = new Blob(['<!doctype html>', doc.documentElement.outerHTML], { type: 'text/html;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  const title = report.title.replace(/[\\/:*?"<>|]/g, '_').slice(0, 60)
  link.download = title + '-v' + report.version + '.html'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 10000)
}

type PurgePlan = { approval: string; blocked: Record<string, string> }

function PurgeDialog({ token, selection, close, complete }: {
  token: string; selection: Report[]; close: () => void; complete: (removed: number) => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [plan, preview] = useState<PurgePlan>()
  const [error, fail] = useState('')
  const [busy, setBusy] = useState(false)
  const count = plan ? selection.length - Object.keys(plan.blocked).length : 0
  useEffect(() => {
    dialog.current?.showModal()
    const controller = new AbortController()
    api<PurgePlan>('reports/trash/preview', token, { ids: selection.map(r => r.id) }, controller.signal)
      .then(value => { if (!controller.signal.aborted) preview(value) })
      .catch(e => { if (!controller.signal.aborted) fail(errorText(e)) })
    return () => controller.abort()
  }, [selection, token])

  async function purge() {
    if (!plan || !count || busy || error) return
    setBusy(true)
    try {
      const result = await api<{removed: number}>('reports/trash/purge', token, {
        ids: selection.map(r => r.id), approval: plan.approval, confirmed: true,
      })
      if (dialog.current?.isConnected) complete(result.removed)
    } catch (e) {
      fail(errorText(e))
      setBusy(false)
    }
  }

  return <dialog className="archive-dialog purge-dialog" ref={dialog} aria-label="核对永久删除"
    onCancel={e => { if (busy) e.preventDefault() }} onClose={close} onKeyDown={e => e.stopPropagation()}>
    <h2>核对永久删除</h2>
    {!plan && !error && <p role="status">正在检查关联记录…</p>}
    {plan && <>
      <p>{count ? '将彻底删除 ' + count + ' 个版本的正文、摘要与关系图，删除后无法恢复。'
        : '所选版本仍有关联，均保留在回收站。'}</p>
      <ul>{selection.map(r => <li key={r.id}>
        <strong>{r.title} · v{r.version}</strong>
        {plan.blocked[r.id] ? <span>保留 · {plan.blocked[r.id]}</span> : <span className="report-delete">将删除</span>}
      </li>)}</ul>
    </>}
    {error && <p className="problem" role="alert">{error}</p>}
    <div className="archive-actions">
      <button className="quiet" disabled={busy} onClick={() => dialog.current?.close()}>取消</button>
      <button className="action" disabled={!count || busy || !!error} onClick={() => void purge()}>
        {busy ? '正在删除…' : '确认彻底删除'}</button>
    </div>
  </dialog>
}

export function Reports({ token, id, discuss }: {
  token: string; id?: string; discuss: (kind: string, id: string) => void
}) {
  const { rows, status, reload } = useReports(token)
  const [creating, create] = useState(false)
  const [trash, setTrash] = useState(false)
  const [selection, select] = useState<Report[]>()
  const [notice, inform] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')
  const current = rows.find(r => r.id === id)
  const versions = rows.filter(r => r.series_id === current?.series_id && (!r.deleted || r.id === id))
    .sort((a, b) => b.version - a.version)
  const visible = rows.filter(r => !!r.deleted === trash).sort((a, b) => b.updated.localeCompare(a.updated))

  async function change(report: Report) {
    if (busy) return
    const deleted = !report.deleted
    if (deleted && !window.confirm('将「' + report.title + '」v' + report.version + ' 移入回收站？已有观点、复盘及其他版本会保留。')) return
    setBusy(true)
    inform('')
    fail('')
    try {
      await api('reports/' + encodeURIComponent(report.id) + '/status', token, { deleted })
      if (id && deleted) location.hash = 'reports'
      else reload()
    } catch (e) {
      fail(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  function actions(r: Report) {
    return <>
      <button className="quiet" onClick={() => download(r)}><Download />下载</button>
      <button className={r.deleted ? 'quiet' : 'quiet report-delete'} disabled={busy}
        onClick={() => void change(r)}>{r.deleted ? <><RotateCcw />恢复</> : <><Trash2 />删除</>}</button>
      {r.deleted && <button className="quiet report-delete" disabled={busy}
        onClick={() => select([r])}><Trash2 />彻底删除</button>}
    </>
  }

  if (creating && !id) return <SourceImport token={token} close={() => create(false)} open={detail} />
  return <div className="reports">
    <div className="page-heading"><h1>研究文档</h1>
      {id ? <button className="quiet" onClick={() => { location.hash = 'reports' }}>全部报告</button>
        : <div className="report-bar">
          <button className="action primary" onClick={() => create(true)}>新建研究</button>
          <div className="segments" role="group" aria-label="文档分类">
            <button aria-pressed={!trash} onClick={() => setTrash(false)}>全部报告</button>
            <button aria-pressed={trash} onClick={() => setTrash(true)}>回收站</button>
          </div>
        </div>}
    </div>
    {selection && <PurgeDialog token={token} selection={selection} close={() => select(undefined)}
      complete={removed => {
        select(undefined)
        fail('')
        inform('已彻底删除 ' + removed + ' 个版本，保留 ' + (selection.length - removed) + ' 个关联版本。')
        if (id) location.hash = 'reports'
        else reload()
      }} />}
    {error && <p className="problem" role="alert">{error}</p>}
    {status || (!id ? <div className="panel report-index">
      {trash && <div className="report-bar report-trash">
        <p>回收站长期保留，不会自动清理。有关联记录的版本受保护。</p>
        <button className="quiet report-delete" disabled={busy || !visible.length}
          onClick={() => select(visible)}><Trash2 />清空回收站</button>
      </div>}
      {trash && notice && <p className="report-meta" role="status">{notice}</p>}
      {!visible.length && <div className="empty-block"><BookOpen />
        <strong>{trash ? '回收站为空' : '还没有研究文档'}</strong>
        {!trash && <p>完成个股分析或在研究对话中归档回答，即可在这里查看。</p>}
      </div>}
      {visible.map(r => <article key={r.id} className="report-row">
        <div><strong>{r.title}</strong>
          <div className="report-meta">{[r.symbol, 'v' + r.version, r.summary ? '完整报告' : '归档摘录',
            new Date(r.updated).toLocaleDateString('zh-CN', {timeZone:'Asia/Shanghai'})].filter(Boolean).join(' · ')}</div>
        </div>
        <div className="report-bar">
          <button className="quiet" onClick={() => detail(r.id)}><BookOpen />预览</button>
          {actions(r)}
        </div>
      </article>)}
    </div> : current ? <div className="report-body">
      <article className="panel">
        <div className="report-bar">
          <h2>{current.title}</h2>
          <select aria-label="报告版本" value={current.id} onChange={e => detail(e.target.value)}>
            {versions.map(r => <option key={r.id} value={r.id}>v{r.version}</option>)}
          </select>
          {actions(current)}
          {!current.deleted && <button className="action primary" onClick={() => discuss('report', current.id)}>
            <MessageCircle />讨论此报告
          </button>}
        </div>
        {current.deleted && <p className="report-recycled" role="status">该版本已移入回收站。恢复后可以继续研究。</p>}
        <Suspense fallback={<p role="status">正在排版…</p>}>
          {current.summary && !current.excerpt.startsWith(current.summary) && <div className="report-summary">
            <ReportText text={current.summary} />
          </div>}
          <ReportText text={current.excerpt} />
        </Suspense>
        {current.graph && <ReportGraph graph={current.graph} />}
        <div className="report-evidence">
          <h3>证据来源</h3><time>{current.evidence_date}</time><p>{current.source}</p>
        </div>
        <details><summary>版本与来源</summary>
          <dl>
            <dt>归档时间</dt><dd>{new Date(current.updated).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai'})}</dd>
            {current.symbol && <><dt>股票</dt><dd>{current.symbol}</dd></>}
            {current.context && <><dt>研究对象</dt><dd>{current.context.label}</dd></>}
            {current.session_id && <><dt>会话编号</dt><dd>{current.session_id}</dd></>}
            {current.turn && <><dt>回答轮次</dt><dd>{current.turn}</dd></>}
            <dt>版本编号</dt><dd>{current.id}</dd>
            {current.previous_id && <><dt>前一版本</dt><dd>{current.previous_id}</dd></>}
            <dt>内容指纹</dt><dd>{current.digest}</dd>
          </dl>
        </details>
      </article>
      <Viewpoints key={'viewpoints/' + current.id} report={current} token={token} />
      {versions.length > 1 && <Compare key={current.id} versions={versions} current={current} token={token} />}
    </div> : <p role="alert">找不到此报告版本，请核对编号。</p>)}
  </div>
}
