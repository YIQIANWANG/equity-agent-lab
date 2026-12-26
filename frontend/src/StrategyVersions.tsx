import { useState, type ReactNode } from 'react'
import { GitBranch, Layers3, Plus, Search } from 'lucide-react'

export type Version = { id: string; name: string; version: number; interval?: number }
export type EditMode = 'create' | 'version' | null
export const versionLabel = (row: Version) => row.name + ' · v' + row.version

export function StrategyVersions({ period, rows, current, select, mode, edit, children }: {
  period: '盘中' | '日线'; rows: Version[]; current: Version; select: (id: string) => void
  mode: EditMode; edit: (mode: EditMode) => void; children: ReactNode
}) {
  const [search, filter] = useState('')
  const matches = rows.filter(row => versionLabel(row).toLowerCase().includes(search.trim().toLowerCase()))
  function begin(action: EditMode) {
    filter('')
    edit(action)
  }
  return <>
    <div className="bar">
      <h2>策略版本 · {rows.length}</h2>
      {!mode && <button className="primary" onClick={() => begin('create')}><Plus />新建{period}策略</button>}
    </div>
    <div className="split">
      <div className="sheet versions">
        <label className="version-search">
          <Search />
          <input type="search" aria-label={'搜索' + period + '策略'} placeholder="搜索策略或版本"
            disabled={!!mode} value={search} onChange={e => filter(e.target.value)} />
        </label>
        <div className="version-list">
          {matches.map(row => <button key={row.id} disabled={!!mode} aria-pressed={current.id === row.id}
            onClick={() => select(row.id)}>
            <Layers3 /><span>{row.name}</span><small>v{row.version}</small>
          </button>)}
          {!matches.length && <p>没有匹配的版本</p>}
        </div>
      </div>
      <div className="sheet">
        {!mode && <div className="bar">
          <h2>{versionLabel(current)}</h2>
          <button className="line" onClick={() => begin('version')}><GitBranch />创建新版本</button>
        </div>}
        {children}
      </div>
    </div>
  </>
}
