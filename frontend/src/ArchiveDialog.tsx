import { useEffect, useRef, useState, type FormEvent } from 'react'
import { X } from 'lucide-react'
import { api } from './api'
import { detail, errorText, useReports, type Report } from './useReports'
import './archive-panel.css'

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
