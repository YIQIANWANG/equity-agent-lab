import { useEffect, useState } from 'react'
import { api, type SessionContext } from './api'
import type { Graph } from './ReportGraph'

export type Report = {
  id: string; series_id: string; version: number; previous_id: string | null
  session_id: string | null; turn: string | null; title: string; excerpt: string; source: string
  summary?: string; symbol?: string | null; deleted?: boolean; graph?: Graph | null
  evidence_date: string; updated: string; context: SessionContext | null; digest: string
}
export const detail = (id: string) => { location.hash = 'reports/' + encodeURIComponent(id) }
export const errorText = (e: unknown) => e instanceof Error && !(e instanceof TypeError)
  ? e.message : '连接中断，请检查报告记录后重试。'

export function useReports(token: string) {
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
  const latest = Array.from(series.values()).filter(r => !r.deleted).sort((a, b) => b.updated.localeCompare(a.updated))
  const status = loading ? <p>正在读取报告…</p> : error ?
    <p role="alert" className="problem">{error}<button onClick={() => retry(n => n + 1)}>重新读取</button></p> : null
  return { rows, latest, status, reload: () => retry(n => n + 1) }
}
