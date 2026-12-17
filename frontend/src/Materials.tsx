import { useRef, useState } from 'react'
import { api, sessionPath, type Session } from './api'
import { DraftActions } from './ArchivePanel'
import type { Task } from './ResearchTask'
import './materials.css'

export function Materials({ token, session, refresh }: { token: string; session: Session; refresh: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [rows, setRows] = useState<Task[]>()
  const [error, setError] = useState(false)
  async function open() {
    setError(false)
    setRows(undefined)
    dialog.current?.showModal()
    try { setRows(await api<Task[]>(sessionPath(session.id) + '/materials', token)) }
    catch { setError(true) }
  }
  return <div className="materials">
    <button type="button" className="quiet" onClick={open}>本会话材料</button>
    <dialog ref={dialog} className="draft-dialog" aria-label="本会话材料" onClose={() => setRows(undefined)}>
      <header><h2>本会话材料</h2>
        <button type="button" className="quiet" onClick={() => dialog.current?.close()}>关闭列表</button>
      </header>
      <div className="draft-body">
        {error ? <p role="alert">加载失败，请重新打开。</p> : !rows ? <p>正在读取…</p>
          : !rows.length && <p>公司研究或策略预览完成后，可在这里找回本会话的各轮材料。</p>}
        {rows?.map((task, index) => <section key={task.id} className="material-item">
          <h3>{task.label} · {task.symbol || task.strategy?.title || task.id.slice(0, 8)}</h3>
          <DraftActions task={task} token={token} session={session}
            readOnly={session.owner !== 'web' || !!session.active}
            onSaved={archive => { setRows(prev => prev?.map((t, i) => i === index ? { ...t, archive } : t)); refresh() }} />
        </section>)}
      </div>
    </dialog>
  </div>
}
