import { useEffect, useRef, useState, type FormEvent } from 'react'
import { agentModel, api, type ModelCatalog } from './api'
import './source-import.css'

type Kind = 'web' | 'pdf' | 'image'
type Extracted = { source: string; text: string; warnings: string[] }
const choices: [Kind, string][] = [['web','网页'], ['pdf','PDF'], ['image','截图']]

function encode(file?: File): Promise<string> {
  if (!file?.size || file.size > 8 * 1024 * 1024) throw new Error('请选择非空且不超过 8 MiB 的文件。')
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(new Error('读取文件失败，请重新选择。'))
    reader.onload = () => resolve(String(reader.result).split(',')[1])
    reader.readAsDataURL(file)
  })
}

export function SourceImport({token, close, open}: {
  token: string; close: () => void; open: (id: string) => void
}) {
  const [kind, choose] = useState<Kind>('web')
  const [preview, show] = useState<Extracted>()
  const [title, setTitle] = useState('')
  const [catalog, setCatalog] = useState<ModelCatalog>()
  const model = catalog?.models.find(item => item.id === agentModel(catalog))
  const [authorized, authorize] = useState(false)
  const [analyze, review] = useState(false)
  const [symbol, setSymbol] = useState('')
  const [busy, lock] = useState(false)
  const [error, fail] = useState('')
  const field = useRef<HTMLInputElement>(null)
  const request = useRef('')
  const active = useRef(true)
  useEffect(() => {
    active.current = true
    return () => { active.current = false }
  }, [])

  function changed() {
    authorize(false)
    review(false)
    fail('')
    request.current = ''
  }

  async function refreshModel() {
    authorize(false)
    review(false)
    setCatalog(undefined)
    fail('')
    lock(true)
    try {
      setCatalog(await api<ModelCatalog>('models', token))
    } catch {
      fail('无法读取投研助手的模型，请刷新型号。')
    } finally {
      lock(false)
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (busy) return
    lock(true)
    fail('')
    try {
      if (!preview) {
        const value = kind === 'web' ? field.current!.value.trim() : await encode(field.current?.files?.[0])
        if (!active.current) return
        const result = await api<Extracted>('sources/extract', token, {kind, value})
        if (active.current) {
          show(result)
          await refreshModel()
        }
      } else if (authorized && model && catalog && preview.text.trim() && title.trim()) {
        // Reuse the authorization ID after an ambiguous response if the reviewed input is unchanged.
        request.current ||= crypto.randomUUID()
        const result = await api<{id:string}>('sources/organize', token, {
          request_id: request.current, authorized, title: title.trim(), text: preview.text.trim(), source: preview.source,
          model_id: model.id, model_rev: catalog.rev,
          review: analyze ? { authorized: true, symbol: symbol.trim() } : undefined,
        })
        if (active.current) open(result.id)
      }
    } catch (e) {
      fail(e instanceof Error && !(e instanceof TypeError) ? e.message : '连接中断，请先检查研究文档和用量。')
    } finally {
      lock(false)
      authorize(false)
      review(false)
    }
  }

  return <div className="reports">
    <div className="page-heading"><h1>新建研究</h1>
      <button className="quiet" disabled={busy} onClick={close}>返回文档</button>
    </div>
    <form className="panel source-import" onSubmit={submit}>
      <fieldset disabled={busy}>
        {!preview ? <>
          <div className="segments" role="group" aria-label="来源类型">
            {choices.map(([key, name]) => <button type="button" key={key} aria-pressed={kind === key}
              onClick={() => {choose(key); changed()}}>{name}</button>)}
          </div>
          {kind === 'web' ? <label>网页链接<input key="web" ref={field} type="url" required
            autoComplete="off" onChange={changed} placeholder="输入无需登录的公开网页地址" /></label> :
            <label>选择文件<input key={kind} ref={field} type="file" required onChange={changed}
              accept={kind === 'pdf' ? 'application/pdf' : 'image/png,image/jpeg'} /></label>}
          <p>{kind === 'web' ? '请勿提供带登录凭据或访问令牌的链接。' :
            '支持 PDF、PNG 和 JPEG，单个文件上限 8 MiB。'} 提取文字不会调用模型。</p>
          <button className="primary action">{busy ? '提取中…' : '提取文字'}</button>
        </> : <>
          <div className="report-bar"><strong>{preview.source}</strong>
            <button type="button" className="quiet" onClick={() => {show(undefined); changed()}}>重新选取</button>
          </div>
          {preview.warnings.map((message,i) => <p key={i} className="problem">{message}</p>)}
          <label>文档标题<input required maxLength={160} value={title}
            onChange={e => {setTitle(e.target.value); changed()}} /></label>
          <label>提取内容<textarea aria-label="提取内容" required rows={14} maxLength={16000} value={preview.text}
            onChange={e => {show({...preview, text:e.target.value}); changed()}} /></label>
          <div className="archive-consent">
            <div className="report-bar">
              <strong>{model ? model.model + ' · ' + model.provider + (model.mode === 'desktop' ? ' · 桌面 GPT' : ' · 独立 DSH')
                : catalog ? '投研助手模型不可用，请先配置模型' : busy ? '正在核对投研助手的模型…' : '暂时无法读取型号'}</strong>
              <button type="button" className="quiet" onClick={() => void refreshModel()}>刷新型号</button>
            </div>
            <label><input type="checkbox" disabled={!model} checked={authorized} onChange={e => { authorize(e.target.checked); review(false) }} />
              授权使用投研助手的模型整理一次</label>
            <p>请先校对上方文字并清除敏感内容。生成时会将标题与核对后的文字发送到模型，可能产生费用。来源和整理结果将保存到研究文档。</p>
            <label><input type="checkbox" disabled={!authorized} checked={analyze} onChange={e => review(e.target.checked)} />
              另授权对生成的文档进行五方评审，最多再调用五次投研助手的模型</label>
            {analyze && <p>评审会使用上方同一型号。提交后离开本页不会取消任务，可在研究文档中查看进度。</p>}
            {analyze && <label>评审标的<input value={symbol} required maxLength={9} placeholder="沪深股票代码"
              onChange={e => setSymbol(e.target.value)} /></label>}
          </div>
          <button className="primary action" disabled={(analyze && !symbol.trim()) || !authorized || !title.trim() || !preview.text.trim()}>
            {busy ? '整理中…' : analyze ? '整理并分析' : '生成研究文档'}</button>
        </>}
      </fieldset>
      {error && <p role="alert" className="problem">{error}</p>}
    </form>
  </div>
}
