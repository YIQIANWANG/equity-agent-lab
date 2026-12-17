import { useEffect, useRef, useState } from 'react'
import { X } from 'lucide-react'
import { api, sessionPath, type ModelCatalog } from './api'
import { useResource } from './Results'
import { Materials, type Material } from './Reviews'

type Preview = {
  approval: string; thesis_id: string; material: Material
  model: { id: string; provider: string; model: string }; roles: string[]; limit: number; existing: string | null
}
type Props = { token: string; sessionId: string; epoch: number; taskId: string; thesisId: string }

export function TaskReview(props: Props) {
  const [opened, show] = useState(false)
  return <>
    <button type="button" className="quiet" onClick={() => show(true)}>发起评审</button>
    {opened && <ReviewDialog {...props} close={() => show(false)} />}
  </>
}

function ReviewDialog({ token, sessionId, epoch, taskId, thesisId, close }: Props & {close: () => void}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const { data: catalog, fallback } = useResource<ModelCatalog>('models', token)
  const [override, choose] = useState('')
  const [preview, setPreview] = useState<Preview>()
  const [error, fail] = useState('')
  const [busy, pending] = useState(false)
  const [authorized, consent] = useState(false)
  const [request] = useState(() => crypto.randomUUID())
  const base = sessionPath(sessionId) + '/review/'
  const model = !catalog?.disabled && catalog?.models.find(m => m.id === (override || catalog.defaults.stock))

  useEffect(() => { dialog.current?.showModal() }, [])
  useEffect(() => {
    fail('')
    setPreview(undefined)
    consent(false)
    if (!model) return
    const controller = new AbortController()
    const { signal } = controller
    api<Preview>(base + 'preview', token, { task_id: taskId, epoch, model_id: model.id }, signal).then(data => {
      if (signal.aborted) return
      if (data.thesis_id !== thesisId || data.model.id !== model.id || data.limit !== 5 || data.roles.length !== 5) {
        fail('预览与当前论点、模型或评审预算不符，请重新核对。')
      } else setPreview(data)
    }).catch(e => {
      if (!signal.aborted) fail(e instanceof Error && !(e instanceof TypeError) ? e.message : '未能加载评审材料，请重新打开。')
    })
    return () => controller.abort()
  }, [base, token, taskId, epoch, thesisId, model])

  async function start() {
    if (!preview || !model || model.id !== preview.model.id || !authorized || busy || error || preview.existing) return
    pending(true)
    consent(false)
    const from = location.hash
    try {
      const review = await api<{id: string}>(base + 'start', token, {
        task_id: taskId, epoch, model_id: model.id, authorized: true, approval: preview.approval, request_id: request,
      })
      if (dialog.current?.isConnected && location.hash === from) location.hash = 'reviews/' + encodeURIComponent(review.id)
    } catch (e) {
      fail(e instanceof Error && !(e instanceof TypeError) ? e.message : '连接中断，请到评审列表核对是否已发起，系统不会自动重发。')
    } finally { pending(false) }
  }

  return <dialog ref={dialog} className="reviews draft-dialog" aria-label="核对投研评审"
    onClose={e => { e.stopPropagation(); close() }} onKeyDown={e => e.stopPropagation()}
    onCancel={e => { e.stopPropagation(); if (busy) e.preventDefault() }}>
    <header><h2>核对投研评审</h2>
      <button type="button" className="icon" disabled={busy} aria-label="关闭评审预览" onClick={() => dialog.current?.close()}><X /></button>
    </header>
    <div className="draft-body">
      {fallback || (catalog && <label>评审模型
        <select aria-label="评审模型" disabled={busy || !catalog.models.length || catalog.disabled || !!preview?.existing}
          value={model ? model.id : ''} onChange={e => { consent(false); setPreview(undefined); choose(e.target.value) }}>
          <option value="" disabled>请选择可用模型</option>
          {catalog.models.map(m => <option key={m.id} value={m.id}>{m.model} · {m.provider}</option>)}
        </select>
      </label>)}
      {catalog && !model && <p>请选择可用模型或检查<a href="#settings">模型与服务</a>。</p>}
      {model && !preview && !error && <p role="status">正在核对论点版本…</p>}
      {preview && <>
        <Materials item={preview.material} />
        <section className="archive-preview">
          <strong>{preview.model.provider} / {preview.model.model} · 最多调用 {preview.limit} 次</strong>
          <p>{preview.roles.join('、')}</p>
          <small>四个角色分别审阅以上材料，风险评审会收到独立意见及本地核对结果。可能产生费用。最终决定需另行确认。</small>
          {preview.existing ? <a href={'#reviews/' + encodeURIComponent(preview.existing)}>查看评审</a>
            : !preview.material.evidence.length ? <p>当前论点没有已核对的证据，请先补充资料。</p>
            : <div className="review-line">
              <label><input type="checkbox" checked={authorized} disabled={busy || !!error}
                onChange={e => consent(e.target.checked)} />已核对材料并授权模型调用</label>
              <button type="button" className="action primary" disabled={busy || !!error || !authorized} onClick={start}>
                {busy ? '正在发起…' : '开始评审'}</button>
            </div>}
        </section>
      </>}
      {error && <div className="problem" role="alert">{error}<a href="#reviews">查看评审列表</a></div>}
    </div>
  </dialog>
}
