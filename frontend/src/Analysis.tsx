import { useState, type FormEvent } from 'react'
import { agentModel, api, type ModelCatalog } from './api'
import { useResource } from './useResource'
import './analysis.css'

type Note = { id: string; symbol: string; title: string; summary: string; source: string; deleted?: boolean }

export function Analysis({token, symbol, catalog}: {token: string; symbol?: string; catalog?: ModelCatalog}) {
  const {data} = useResource<{symbol: string}[]>('watch', token)
  const [code, select] = useState(symbol ?? '')
  const [kind, setKind] = useState('both')
  const [note, show] = useState<Note>()
  const selected = catalog && agentModel(catalog, 'equity-research')
  const model = catalog?.models.find(item => item.id === selected)
  const [grant, authorize] = useState<{ model_id: string; model_rev: number }>()
  const authorized = !!grant && grant.model_id === model?.id && grant.model_rev === catalog?.rev
  const [busy, lock] = useState(false)
  const [created, mark] = useState(false)
  const [error, fail] = useState('')
  const [request, renew] = useState(() => crypto.randomUUID())
  function reset() {
    show(undefined)
    mark(false)
    fail('')
    authorize(undefined)
    renew(crypto.randomUUID())
  }
  async function submit(e: FormEvent<HTMLFormElement>, observe = false) {
    e.preventDefault()
    if (busy) return
    lock(true)
    fail('')
    const fields = new FormData(e.currentTarget)
    try {
      if (observe && note) {
        await api('analysis/observe', token, {report_id: note.id, condition: fields.get('condition'), due_on: fields.get('due')})
        mark(true)
      } else {
        mark(false)
        show(undefined)
        show(await api<Note>('analysis', token, {
          symbol: code.trim(), kind, request_id: request + (authorized ? "_ai" : "_local"),
          authorized, ...(authorized && grant),
        }))
        renew(crypto.randomUUID())
      }
    } catch (problem) {
      fail(problem instanceof Error && !(problem instanceof TypeError)
        ? problem.message : '连接中断，请核对已有文档。相同输入和授权方式可安全重试。')
    } finally {
      lock(false)
      authorize(undefined)
    }
  }
  return <div className="stock-analysis">
    <h1>个股分析</h1>
    <form className="panel" onSubmit={e => submit(e)}>
      <fieldset disabled={busy}>
        <label>股票代码<input list="tracked" value={code} required placeholder="例如 600519" onChange={e => {reset(); select(e.target.value)}} /></label>
        <datalist id="tracked">{data?.map(x => <option key={x.symbol}>{x.symbol}</option>)}</datalist>
        <label>分析范围<select value={kind} onChange={e => {reset(); setKind(e.target.value)}}>
          <option value="both">综合分析</option><option value="fundamental">基本面</option><option value="technical">技术面</option>
        </select></label>
        <label className="permit"><input type="checkbox" checked={authorized} disabled={!model}
          onChange={e => authorize(e.target.checked && model && catalog
            ? { model_id: model.id, model_rev: catalog.rev } : undefined)} />
          {model ? <span>授权使用个股分析的模型解读一次，可能计费<br />
            {model.model} · {model.provider} · {model.mode === 'desktop' ? '桌面 GPT' : '独立 DSH'}</span>
            : '个股分析模型不可用，仍可生成本地分析'}
        </label>
        <button className="action primary" disabled={!code.trim()}>{busy ? '处理中…' : '分析并保存文档'}</button>
      </fieldset>
    </form>
    {error && <p role="alert" className="problem">{error}</p>}
    {note && <section className="panel">
      <h2>{note.title}</h2>
      <p>{note.summary}</p>
      <p>{note.source}</p>
      <a href={'#reports/'+note.id}>预览完整文档</a>
      {created ? <p><a href="#tracking-calendar">已加入个股事件日历</a></p> :
        <form onSubmit={e => submit(e,true)}><fieldset disabled={busy}>
          <label>观察条件<input name="condition" required maxLength={500} placeholder="例如 收盘价上穿20日均线" /></label>
          <label>观察截止日<input name="due" type="date" required /></label>
          <button className="action primary">加入事件日历</button>
        </fieldset></form>}
    </section>}
  </div>
}
