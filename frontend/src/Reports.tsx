import { useEffect, useRef, useState, type FormEvent } from 'react'
import { BookOpen, GitCompareArrows, MessageCircle, NotebookPen, X } from 'lucide-react'
import { api, type SessionContext } from './api'
import './reports.css'

type Report = {
  id: string; series_id: string; version: number; previous_id: string | null
  session_id: string; turn: string; title: string; excerpt: string; source: string
  evidence_date: string; updated: string; context: SessionContext | null; digest: string
}
type Comparison = {
  before_id: string; after_id: string
  lines: { kind: 'same' | 'added' | 'removed'; text: string }[]
}
const detail = (id: string) => { location.hash = 'reports/' + encodeURIComponent(id) }
const errorText = (e: unknown) => e instanceof Error && !(e instanceof TypeError)
  ? e.message : '连接中断，请检查报告记录后重试。'

function useReports(token: string) {
  const [rows, setRows] = useState<Report[]>([])
  const [attempt, retry] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, fail] = useState('')
  useEffect(() => {
    let stale = false
    setLoading(true)
    fail('')
    api<Report[]>('reports', token).then(data => {
      if (!stale) setRows(data)
    }).catch(e => { if (!stale) fail(errorText(e)) })
      .finally(() => { if (!stale) setLoading(false) })
    return () => { stale = true }
  }, [token, attempt])
  const series = new Map<string, Report>()
  for (const r of rows) {
    if (r.version > (series.get(r.series_id)?.version ?? 0)) series.set(r.series_id, r)
  }
  const latest = Array.from(series.values()).sort((a, b) => b.updated.localeCompare(a.updated))
  const status = loading ? <p>正在读取报告…</p> : error ?
    <p role="alert" className="problem">{error}<button onClick={() => retry(n => n + 1)}>重新读取</button></p> : null
  return { rows, latest, status }
}

function unsafe(text: string) {
  const normalized = text.normalize('NFKC')
  return /-----BEGIN .*PRIVATE KEY|\b(?:sk-|gh[pousr]_|github_pat_|AKIA)[\w-]{6,}|\bBearer\s+\S+/i.test(normalized)
    || /(?:api[_ -]?key|token|secret|password|密钥|令牌|密码)["'\s]*(?:[:=]|为|是)\s*\S+/i.test(normalized)
    || /[{}\t]|(?:日期|交易日|代码|date|symbol)\s*[,|;]\s*(?:开盘|收盘|价格|open|close|price)/i.test(normalized)
}

export function ArchiveDialog({ token, sessionId, turn, answer, close }: {
  token: string; sessionId: string; turn: string; answer: string; close: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const { latest, status } = useReports(token)
  const [target, choose] = useState('')
  const [title, setTitle] = useState('')
  const [excerpt, edit] = useState(answer.trim())
  const [authorized, authorize] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')
  const previous = latest.find(row => row.id === target)
  const count = Array.from(excerpt.trim()).length
  const valid = count > 0 && count <= 4000 && answer.includes(excerpt.trim())

  useEffect(() => { dialog.current?.showModal() }, [])

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!valid || !authorized || busy || status) return
    const fields = new FormData(event.currentTarget)
    const text = excerpt.trim()
    const source = String(fields.get('source') ?? '').trim()
    const name = previous?.title ?? title.trim()
    if (!name || !source) return fail('请填写报告标题和来源定位。')
    if (Array.from(name).length > 160 || Array.from(source).length > 500) {
      return fail('报告标题限 160 字，来源定位限 500 字。')
    }
    if ([name, text, source].some(unsafe)) {
      authorize(false)
      return fail('请去除原始资料、密钥或凭据，只保留最终结论及其证据定位。')
    }
    setBusy(true)
    fail('')
    try {
      const saved = await api<Report>('reports', token, {
        session_id: sessionId, turn, title: name, excerpt: text, source,
        evidence_date: fields.get('date'), authorized, previous_id: previous?.id,
      })
      detail(saved.id)
    } catch (e) {
      fail(errorText(e))
      authorize(false)
    } finally {
      setBusy(false)
    }
  }

  return <dialog ref={dialog} aria-label="归档回答" className="archive-dialog"
    onCancel={event => { if (busy) event.preventDefault() }} onClose={close}
    onKeyDown={e => e.stopPropagation()}>
    <div className="panel-title"><h2>归档回答</h2>
      <button className="icon" aria-label="关闭归档" disabled={busy} onClick={close}><X /></button>
    </div>
    {status || <form onSubmit={save} onChange={e => {
      if (!(e.target instanceof HTMLInputElement && e.target.name === 'authorized')) {
        authorize(false)
        fail('')
      }
    }}>
      <fieldset disabled={busy}>
        <label>归档到<select aria-label="归档到" value={target} onChange={e => choose(e.target.value)}>
          <option value="">新建报告</option>
          {latest.map(r => <option key={r.id} value={r.id}>{r.title} · v{r.version} → v{r.version + 1}</option>)}
        </select></label>
        <label>报告标题<input required readOnly={!!previous} value={previous?.title ?? title}
          onChange={e => setTitle(e.target.value)} /></label>
        <label>最终摘录<textarea aria-label="最终摘录" required rows={5} value={excerpt} onChange={e => edit(e.target.value)} /></label>
        <div className={'archive-hint' + (valid ? '' : ' invalid')}>
          <span>{valid ? '请仅截取回答中的连续原文。' : '摘录须为原答中的连续片段，限 1 至 4000 字。'}</span>
          <span>{count} / 4000</span>
        </div>
        <label>证据日期<input required name="date" type="date"
          max={new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' }).format(new Date())} /></label>
        <label>来源定位<input required name="source" placeholder="例如公告编号及页码" /></label>
        <div className="archive-consent">
          <label><input required name="authorized" type="checkbox" checked={authorized}
            onChange={e => authorize(e.target.checked)} />仅归档最终研究结论</label>
          <p>请确认不含原始行情、公告全文、工具输出或密钥。归档后将生成不可修改的版本。</p>
        </div>
        {error && <p className="problem" role="alert">{error}</p>}
        <div className="archive-actions">
          <button className="quiet" type="button" onClick={close}>取消</button>
          <button className="action primary" disabled={!valid || !authorized}>确认归档</button>
        </div>
      </fieldset>
    </form>}
  </dialog>
}

function Compare({ versions, current, token }: { versions: Report[]; current: Report; token: string }) {
  const others = versions.filter(r => r.id !== current.id)
  const [id, setId] = useState(current.previous_id ?? others[0]?.id)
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

export function Reports({ token, id, discuss }: {
  token: string; id?: string; discuss: (kind: string, id: string) => void
}) {
  const { latest, rows, status } = useReports(token)
  const current = id ? rows.find(r => r.id === id) : latest[0]
  const versions = rows.filter(r => r.series_id === current?.series_id).sort((a, b) => b.version - a.version)
  return <div className="reports">
    <div className="page-heading"><h1>研究报告</h1>
      <button className="quiet" onClick={() => { location.hash = 'chat' }}><MessageCircle />返回对话</button>
    </div>
    {status || (!latest.length ? <div className="panel empty-block">
      <BookOpen /><strong>还没有归档的报告</strong><p>在研究对话中点击“归档回答”，选择最终结论并填写证据来源。</p>
    </div> : <div className="report-grid">
      <div className="panel report-index">
        <h2>全部报告 · {latest.length}</h2>
        {latest.map(r => <button key={r.id} aria-pressed={current?.series_id === r.series_id} onClick={() => detail(r.id)}>
          <strong>{r.title}</strong><small>v{r.version}　{r.updated.slice(0, 10)}</small>
        </button>)}
      </div>
      {current ? <div className="report-body">
        <article className="panel">
          <div className="report-bar">
            <h2>{current.title}</h2>
            <select aria-label="报告版本" value={current.id} onChange={e => detail(e.target.value)}>
              {versions.map(r => <option key={r.id} value={r.id}>v{r.version}</option>)}
            </select>
            <button className="quiet" onClick={() => { location.hash = 'theses/new/report/' + current.id + '/' + current.version }}>
              <NotebookPen />提炼论点
            </button>
            <button className="action primary" onClick={() => discuss('report', current.id)}>
              <MessageCircle />讨论此报告
            </button>
          </div>
          <div className="report-excerpt">{current.excerpt}</div>
          <div className="report-evidence">
            <h3>证据来源</h3><time>{current.evidence_date}</time><p>{current.source}</p>
          </div>
          <details><summary>版本与来源会话</summary>
            <dl>
              <dt>归档时间</dt><dd>{new Date(current.updated).toLocaleString('zh-CN')}</dd>
              {current.context && <><dt>研究对象</dt><dd>{current.context.label}</dd></>}
              <dt>会话编号</dt><dd>{current.session_id}</dd><dt>回答轮次</dt><dd>{current.turn}</dd>
              <dt>版本编号</dt><dd>{current.id}</dd>
              {current.previous_id && <><dt>前一版本</dt><dd>{current.previous_id}</dd></>}
              <dt>内容指纹</dt><dd>{current.digest}</dd>
            </dl>
          </details>
        </article>
        {versions.length > 1 && <Compare key={current.id} versions={versions} current={current} token={token} />}
      </div> : <p role="alert">找不到此报告版本，请核对编号。</p>}
    </div>)}
  </div>
}
