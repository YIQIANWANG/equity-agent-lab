import { useEffect, useState, type FormEvent } from 'react'
import { ArrowDown, ArrowUp, ArrowUpRight, MessageCircle, Plus, RefreshCw, Star } from 'lucide-react'
import { api } from './api'
import './watch.css'

type Quote = {
  price: number; change_pct: number; volume_lots: number; high: number; low: number
  quote_time: string; source: string
}
type Entry = {
  id: string; rev: number; symbol: string; name: string; groups: string[]; quote: Quote | null; error?: string
}
export type Board = { rows: Entry[]; leaders: Entry[]; as_of: string; warnings: string[] }
type Snapshot = { as_of: string; updated: string; source: string; values: { label: string; value: string }[]; warnings: string[] }
type Mode = 'add' | 'edit' | 'delete' | null
const url = (item: Entry) => 'watch/' + encodeURIComponent(item.id)
const failure = (e: unknown) => e instanceof Error && !(e instanceof TypeError) ? e.message : '请求失败，请检查连接并重试。'
const source = (name: string) => ({ tencent: '腾讯证券', sina: '新浪财经', eastmoney: '东方财富' } as Record<string, string>)[name] ?? name
const groupsOf = (text: string) => [...new Set(text.split(/[,，]/).map(x => x.trim()).filter(Boolean))]
// Only in-flight writes are shared when switching stocks. SQLite owns the saved values.
const updating = new Map<string, Promise<Snapshot>>()

function SnapshotCard({ kind, token, item }: { kind: 'fundamental' | 'technical'; token: string; item: Entry }) {
  const name = kind === 'fundamental' ? '基本面' : '技术面'
  const path = url(item) + '/snapshot?kind=' + kind
  const local = path + '&rev=' + item.rev
  const [data, show] = useState<Snapshot | null>()
  const [error, fail] = useState('')
  const [busy, loading] = useState(false)
  useEffect(() => {
    const pending = updating.get(local)
    if (pending) {
      void displayUpdate(pending)
      return
    }
    const controller = new AbortController()
    const { signal } = controller
    api<Snapshot | null>(local, token, undefined, signal)
      .then(result => { if (!signal.aborted) show(result) })
      .catch(problem => { if (!signal.aborted) fail(failure(problem)) })
    return () => controller.abort()
  }, [local, token])

  function refresh() {
    const request = api<Snapshot>(path, token, { rev: item.rev }).finally(() => updating.delete(local))
    updating.set(local, request)
    void displayUpdate(request)
  }

  async function displayUpdate(request: Promise<Snapshot>) {
    loading(true)
    fail('')
    try {
      show(await request)
    } catch (problem) {
      // A different tab may already have saved a newer snapshot.
      try { show(await api<Snapshot | null>(local, token)) } catch { /* Keep the displayed copy offline. */ }
      fail('更新失败，' + failure(problem))
    } finally {
      loading(false)
    }
  }

  return <section className="panel" aria-label={name + '快照'}>
    <div className="panel-title"><h2>{name}快照</h2>
      <button disabled={busy || (data === undefined && !error)} aria-label={'更新' + name} onClick={refresh}>
        <RefreshCw className={busy ? 'spin' : ''} />{busy ? '更新中' : '更新'}</button>
    </div>
    {data === null && <p className="snapshot-empty">{busy ? '正在获取最新指标…' : '尚无本地快照，点击更新获取指标。'}</p>}
    {error && <p role="alert" className="problem">{error}</p>}
    {data && <>
      <dl>{data.values.map(row => <div key={row.label}>
        <dt>{row.label}</dt><dd>{row.value}</dd>
      </div>)}</dl>
      <p>{data.source.split(' / ').map(source).join(' / ')} · 数据日期 {data.as_of}</p>
      <p>本地更新 <time dateTime={data.updated}>{new Date(data.updated).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' })}</time></p>
      {data.warnings.map((warning,i) => <p key={i}>{warning}</p>)}
    </>}
  </section>
}

export function Watch({ token, id, revision, discuss }: {
  token: string; id?: string; revision?: number; discuss: (kind: string, id: string, rev: number) => void
}) {
  const [board, setBoard] = useState<Board>()
  const [mode, edit] = useState<Mode>(null)
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [attempt, reload] = useState(0)
  const [error, fail] = useState('')
  const [group, choose] = useState('全部')
  const [labels, update] = useState('')
  const [selected, select] = useState(id)
  const [descending, sort] = useState(true)
  const rows = board?.rows ?? []
  const groups = [...new Set(rows.flatMap(row => row.groups))]
  const filtered = rows.filter(row => group === '全部' || (group === '未分组' ? !row.groups.length : row.groups.includes(group)))
    .sort((a,b) => {
      if (!a.quote || !b.quote) return Number(!!b.quote) - Number(!!a.quote)
      return (descending ? -1 : 1) * (a.quote.change_pct - b.quote.change_pct) || a.symbol.localeCompare(b.symbol)
    })
  const found = selected ? filtered.find(r => r.id === selected) : filtered[0]
  const expired = revision !== undefined && selected === id && revision !== found?.rev
  const current = expired ? undefined : found

  // Receiving quotes can reorder rows. Keep the stock already being inspected.
  useEffect(() => {
    if (!selected && current) select(current.id)
  }, [selected, current])

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    setLoading(true)
    fail('')
    // The local selection and its snapshots must be usable even if quotes are slow.
    api<Pick<Entry, 'id' | 'rev' | 'symbol' | 'groups'>[]>('watch', token, undefined, signal).then(items => {
      if (!signal.aborted) setBoard(previous => {
        const prior = new Map(previous?.rows.map(row => [row.id, row]))
        const rows = items.map(({ id, rev, symbol, groups }) => {
          const row = prior.get(id)
          return row?.rev === rev ? row : { id, rev, symbol, groups: groups ?? [], name: '', quote: null }
        })
        return { rows, warnings: [], leaders: [], as_of: '' }
      })
      return api<Board>('watch/board', token, undefined, signal)
    }).then(value => {
      if (!signal.aborted) setBoard(value)
    }).catch(problem => {
      if (!signal.aborted) fail(failure(problem))
    }).finally(() => { if (!signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [token, attempt])

  function start(next: Mode) {
    fail('')
    edit(next)
    update(next === 'edit' ? current?.groups.join('，') ?? '' : groups.includes(group) ? group : '')
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || loading || !mode) return
    const symbol = String(new FormData(event.currentTarget).get('symbol') ?? '').trim()
    const groups = groupsOf(labels)
    setBusy(true)
    fail('')
    try {
      let result: Entry
      if (mode === 'add') {
        result = await api<Entry>('watch/quick', token, { symbol, groups })
      } else {
        if (!current) throw new Error('自选项已更新，请刷新后重试。')
        result = await api<Entry>(url(current) + (mode === 'edit' ? '/groups' : '/delete'), token,
          { rev: current.rev, ...(mode === 'edit' ? { groups } : {}) })
      }
      const next = mode === 'delete' ? 'watch' : url(result)
      edit(null)
      if (location.hash === '#' + next) {
        choose('全部')
        select(mode === 'delete' ? undefined : result.id)
        reload(n => n + 1)
      } else location.hash = next
    } catch (problem) {
      fail(failure(problem))
    } finally {
      setBusy(false)
    }
  }

  return <div className="watch">
    <div className="page-heading">
      <h1>自选股</h1>
      <button className="quiet" disabled={loading || !!mode} onClick={() => reload(n => n+1)}>
        <RefreshCw className={loading ? 'spin' : ''}/>刷新行情</button>
      <button className="action primary" disabled={loading || !!mode} onClick={() => start('add')}>
        <Plus />添加自选</button>
    </div>
    {error && <p role="alert" className="problem">{error}</p>}
    {mode && <form className="panel watch-form" onSubmit={save}>
      <h2>{mode === 'add' ? '添加自选' : mode === 'edit' ? '编辑分组' : '删除自选'}</h2>
      {mode === 'delete' ? <p>从自选股及所属分组移除 {current?.symbol} 并清除本地快照？已保存的研究报告仍会保留。</p> : <>
        {mode === 'add' && <label>股票名称或代码<input required name="symbol" placeholder="例如 贵州茅台、600519" /></label>}
        <label>自选分组<input value={labels} onChange={e => update(e.target.value)} placeholder="可选，多个分组用逗号分隔" /></label>
        {groups.length > 0 && <div className="watch-tabs">{groups.map(g => {
          const selected = groupsOf(labels)
          return <button key={g} type="button" aria-pressed={selected.includes(g)} onClick={() =>
            update((selected.includes(g) ? selected.filter(v => v !== g) : [...selected,g]).join('，'))}>{g}</button>
        })}</div>}
      </>}
      <div className="watch-actions">
        <button type="button" className="quiet" disabled={busy} onClick={() => start(null)}>取消</button>
        <button className={'action primary' + (mode === 'delete' ? ' destructive' : '')} disabled={busy}>
          {mode === 'delete' ? '确认删除' : mode === 'edit' ? '保存分组' : '保存自选'}</button>
      </div>
    </form>}
    {!mode && board && <>
      <div className="watch-tabs">{['全部',...groups,'未分组'].map(g =>
        <button key={g} aria-pressed={group === g} onClick={() => { choose(g); select(undefined) }}>{g}</button>)}</div>
      {board.warnings.map((warning,i) => <p key={i}>{warning}</p>)}
      {!filtered.length ? <div className="panel empty-block">
        <Star/><strong>{expired ? '追踪版本已失效' : id && selected ? '这条追踪记录已不存在' : '暂无自选股'}</strong>
      </div> : <div className="panel watch-list">
        <table><thead><tr><th>股票</th><th>最新价</th>
          <th aria-sort={descending ? 'descending' : 'ascending'}>
            <button aria-label="涨跌幅" onClick={() => { select(current?.id ?? selected); sort(value => !value) }}>涨跌幅{descending ? <ArrowDown/> : <ArrowUp/>}</button>
          </th><th>成交量（手）</th><th>最高</th><th>最低</th><th>行情时间</th>
        </tr></thead>
        <tbody>{filtered.map(row => {
          const q = row.quote
          return <tr key={row.id} data-current={current?.id === row.id}>
            <th><button aria-pressed={current?.id === row.id} onClick={() => {
              if (expired && row.id === id) location.hash = url(row)
              else select(row.id)
            }}>{row.name && row.name !== row.symbol && <strong>{row.name}</strong>}{row.symbol}</button></th>
            {q ? <>
              <td>{q.price.toFixed(2)}</td>
              <td className={q.change_pct > 0 ? 'rise' : q.change_pct < 0 ? 'fall' : ''}>
                {q.change_pct > 0 ? '+' : ''}{q.change_pct.toFixed(2)}%</td>
              <td>{q.volume_lots.toLocaleString('zh-CN')}</td><td>{q.high.toFixed(2)}</td><td>{q.low.toFixed(2)}</td>
              <td>{q.quote_time.slice(0,19).replace('T',' ')}<span>{source(q.source)}</span></td>
            </> : <td colSpan={6}>{row.error || (loading ? '行情加载中…' : '行情暂不可用')}</td>}
          </tr>
        })}</tbody></table>
      </div>}
      {current ? <>
        <div className="watch-bar">
          <h2>{current.name || current.symbol}</h2>
          <button disabled={loading} onClick={() => start('edit')}>编辑分组</button>
          <button className="danger" disabled={loading} onClick={() => start('delete')}>删除</button>
          <button className="quiet" onClick={() => discuss('watch', current.id, current.rev)}>
            <MessageCircle />讨论此股</button>
          <a className="action primary" href={'#analysis/' + current.symbol}>个股分析<ArrowUpRight/></a>
        </div>
        <div className="watch-snapshots" key={current.id + '/' + current.rev}>
          <SnapshotCard token={token} item={current} kind="fundamental" />
          <SnapshotCard token={token} item={current} kind="technical" />
        </div>
        <details><summary>历史功能</summary>
          <button className="quiet" onClick={() => { location.hash = 'pools/new/' + current.symbol }}>加入候选池</button>
          <button className="quiet" onClick={() => { location.hash = 'theses/new/watch/' + current.id + '/' + current.rev }}>提炼论点</button>
        </details>
      </> : !!filtered.length && <div className="panel empty-block">
        <strong>{expired ? '追踪版本已失效' : '这条追踪记录已不存在'}</strong>
        {found && <button className="quiet" onClick={() => { location.hash = url(found) }}>查看最新版本</button>}
      </div>}
    </>}
    {loading && !board && <p>正在读取自选股…</p>}
  </div>
}
