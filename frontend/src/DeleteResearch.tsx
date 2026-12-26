import { useState } from 'react'
import { Trash2 } from 'lucide-react'
import { api } from './api'
import './delete-research.css'

const descriptions = {
  thesis: '将从论点列表和日历移除这条论点的全部版本、复核提醒和关联事件。原始文档、历史版本和已保存的简报与复盘保留。',
  viewpoint: '将删除这条论点及其五方意见和复核记录，停止后续核验并移除关联提醒。原始文档和其他论点保留。',
  event: '将从各处日历删除这条事件。原论点、其他事件和已保存的简报保留。',
  review: '将从各处日历删除本版的复核提醒。原论点和复盘保留。',
  deadline: '将从各处日历删除这条提醒。原始文档和论点保留，已有的自动核验继续运行。',
}

type Props = {
  token: string; kind: keyof typeof descriptions; id: string; stamp: string
  title: string; disabled?: boolean; onDeleted: () => void
}

export function DeleteResearch({ token, kind, id, stamp, title, disabled, onDeleted }: Props) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const label = kind === 'thesis' || kind === 'viewpoint' ? '删除论点' : '删除事件'
  async function remove() {
    if (busy || disabled || !window.confirm(`${label}「${title}」？\n\n${descriptions[kind]}`)) return
    setBusy(true)
    setError('')
    try {
      await api('research/' + kind + '/' + encodeURIComponent(id) + '/delete', token, { confirmed: true, updated: stamp })
      onDeleted()
    } catch (e) {
      setError(e instanceof Error && !(e instanceof TypeError) ? e.message : '删除结果未知，请刷新确认。')
    } finally {
      setBusy(false)
    }
  }
  return <>
    <button type="button" className="delete-research" aria-label={label} title={label}
      disabled={busy || disabled} onClick={remove}><Trash2 aria-hidden="true" /></button>
    {error && <span className="delete-error" role="alert">{error}</span>}
  </>
}
