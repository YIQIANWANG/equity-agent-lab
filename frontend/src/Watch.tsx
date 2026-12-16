import { useEffect, useState, type FormEvent } from 'react'
import { Eye, ListChecks, LoaderCircle, MessageCircle, Network, NotebookPen, Plus, RefreshCw, Star } from 'lucide-react'
import { api } from './api'
import './watch.css'

const indicators = {
  price: ['最新价', '元'], change_pct: ['涨跌幅', '%'], volume_lots: ['成交量', '手'],
  high: ['最高价', '元'], low: ['最低价', '元'],
} as const
type Metric = keyof typeof indicators
type Entry = {
  id: string; rev: number; symbol: string; reason: string; invalid_if: string; metrics: Metric[]
  events: { date: string; note: string; source: string }[]
}
type Snapshot = {
  source: string; quote_time: string; fetched_at: string; values: Record<Metric, number>
  freshness: string; warnings: string[]
}
type Mode = 'add' | 'edit' | 'event' | 'delete' | null
const url = (item: Entry) => 'watch/' + encodeURIComponent(item.id)
const failure = (e: unknown) => e instanceof Error && !(e instanceof TypeError) ? e.message : '请求失败，请检查连接并重试。'
const today = () => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' }).format(new Date())
const time = (stamp: string) => stamp.slice(0, 19).replace('T', ' ')

function Quote({ token, item }: { token: string; item: Entry }) {
  const [snapshot, setSnapshot] = useState<Snapshot>()
  const [error, fail] = useState('')
  const [busy, setBusy] = useState(false)

  async function query() {
    setBusy(true)
    setSnapshot(undefined)
    fail('')
    try {
      const data = await api<Snapshot>(url(item) + '/quote', token)
      if (!data.quote_time || !data.fetched_at || !data.source || !Array.isArray(data.warnings)
          || !item.metrics.every(k => Number.isFinite(data.values?.[k]))) {
        throw new Error('行情指标缺失或格式错误，请刷新列表后重试。')
      }
      setSnapshot(data)
    } catch (problem) {
      fail(failure(problem))
    } finally {
      setBusy(false)
    }
  }

  return <div className="panel watch-quote">
    <div className="watch-bar"><h2>关注指标</h2>
      <button className="quiet" disabled={busy} onClick={query}>
        <RefreshCw className={busy ? 'spin' : ''} />查询行情
      </button>
    </div>
    <div className="watch-values">{item.metrics.map(key => {
      const [name, unit] = indicators[key]
      const value = snapshot?.values[key]
      return <div key={key}>
        <span>{name}（{unit}）</span>
        <strong className={key === 'change_pct' && value ? (value > 0 ? 'rise' : 'fall') : ''}>
          {value == null ? '—' : value.toLocaleString('zh-CN', {
            minimumFractionDigits: key === 'volume_lots' ? 0 : 2, maximumFractionDigits: 4,
          })}
        </strong>
      </div>
    })}</div>
    {error ? <p role="alert" className="problem">{error}</p> : snapshot ? <>
      <div className="quote-times">
        <span>{snapshot.source === 'synthetic' ? '合成快照' : snapshot.source === 'tencent' ? '腾讯证券' : '新浪财经'}</span>
        <span>{snapshot.freshness === 'last_session' ? '最近可用快照' : '行情快照'}</span>
        <span>行情时间 {time(snapshot.quote_time)}</span>
        <span>查询时间 {time(snapshot.fetched_at)}</span>
      </div>
      {snapshot.warnings.map((warning, i) => <p key={i}>{warning}</p>)}
    </> : <p>{busy ? '正在读取行情…' : '点击查询后获取行情，报价不会写入追踪记录。'}</p>}
  </div>
}

function Fields({ item }: { item?: Entry }) {
  return <>
    {!item && <label>证券代码<input name="symbol" placeholder="例如 600036.SH" required /></label>}
    <label>关注理由<textarea name="reason" defaultValue={item?.reason} rows={3} required /></label>
    <fieldset><legend>关注指标</legend>
      {(Object.keys(indicators) as Metric[]).map(key => <label key={key}>
        <input type="checkbox" name="metrics" value={key}
          defaultChecked={item ? item.metrics.includes(key) : key === 'price' || key === 'change_pct'} />
        {indicators[key][0]}
      </label>)}
    </fieldset>
    <label>失效条件<textarea name="invalid_if" defaultValue={item?.invalid_if} rows={2} required /></label>
  </>
}

export function Watch({ token, id, revision, discuss }: {
  token: string; id?: string; revision?: number; discuss: (kind: string, id: string, rev: number) => void
}) {
  const [rows, setRows] = useState<Entry[]>([])
  const [mode, setMode] = useState<Mode>(null)
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [attempt, reload] = useState(0)
  const [error, fail] = useState('')
  const found = id ? rows.find(r => r.id === id) : rows[0]
  const expired = revision !== undefined && revision !== found?.rev
  const current = expired ? undefined : found

  useEffect(() => {
    let stale = false
    setLoading(true)
    setMode(null)
    fail('')
    api<Entry[]>('watch', token).then(list => {
      if (!stale) setRows(list)
    }).catch(e => { if (!stale) fail(failure(e)) })
      .finally(() => { if (!stale) setLoading(false) })
    return () => { stale = true }
  }, [token, attempt])

  function edit(next: Mode) {
    fail('')
    setMode(next)
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !mode) return
    const data = new FormData(event.currentTarget)
    const value = (key: string) => String(data.get(key) ?? '').trim()
    const metrics = data.getAll('metrics')
    if ((mode === 'edit' || mode === 'add') && !metrics.length) return fail('请至少选择一个关注指标。')
    const spec = { reason: value('reason'), invalid_if: value('invalid_if'), metrics }
    const action = mode === 'event' ? 'events' : mode === 'edit' ? 'update' : 'delete'
    const payload = mode === 'event'
      ? { date: value('date'), note: value('note'), source: value('source') } : mode === 'edit' ? spec : {}
    setBusy(true)
    fail('')
    try {
      let row: Entry
      if (mode === 'add') {
        row = await api<Entry>('watch', token, { symbol: value('symbol'), ...spec })
      } else {
        if (!current) throw new Error('自选项已不存在，请刷新列表。')
        row = await api<Entry>(url(current) + '/' + action, token, { rev: current.rev, ...payload })
      }
      if (mode === 'delete') {
        setRows(prev => prev.filter(item => item.id !== row.id))
        location.hash = 'watch'
      } else {
        setRows(prev => [row, ...prev.filter(item => item.id !== row.id)])
        location.hash = url(row)
      }
      setMode(null)
    } catch (problem) {
      fail(failure(problem))
    } finally {
      setBusy(false)
    }
  }

  return <div className="watch">
    <div className="page-heading">
      <h1>股票追踪</h1>
      <button className="action primary" disabled={busy || loading} onClick={() => edit('add')}>
        <Plus />添加自选
      </button>
    </div>
    <div className="watch-grid">
      <div className="panel watch-list">
        <div className="watch-bar"><h2>自选股 · {rows.length}</h2>
          <button className="icon" aria-label="刷新列表" disabled={loading || busy}
            onClick={() => reload(n => n + 1)}><RefreshCw className={loading ? 'spin' : ''} /></button>
        </div>
        {rows.map(row => <button key={row.id} disabled={busy}
          aria-pressed={row.id === current?.id && mode !== 'add'} onClick={() => {
            edit(null)
            location.hash = url(row)
          }}>
          <strong>{row.symbol}</strong><small>{expired && id === row.id ? '版本已更新' : row.reason}</small>
        </button>)}
      </div>
      <div className="watch-content">
        {error && <p role="alert" className="problem">{error}</p>}
        {loading ? <p>正在读取自选股…</p> : mode ?
          <form className="panel watch-form" key={mode} onSubmit={save}>
            <h2>{mode === 'add' ? '添加自选' : mode === 'edit' ? '编辑追踪' :
              mode === 'event' ? '记录事件' : '删除自选'}{mode !== 'add' && current && ' · ' + current.symbol}</h2>
            {mode === 'delete' ? <p>删除后，关注理由、失效条件和事件记录将从自选列表移除。</p>
              : mode === 'event' ? <>
                <label>发生日期<input type="date" name="date" required max={today()} defaultValue={today()} /></label>
                <label>事件内容<textarea name="note" rows={4} required /></label>
                <label>来源定位<input name="source" required placeholder="公告编号、报告页码或原文链接" /></label>
              </> : <Fields item={mode === 'edit' ? current : undefined} />}
            <div className="watch-actions">
              <button type="button" className="quiet" disabled={busy} onClick={() => edit(null)}>取消</button>
              <button className={'action primary' + (mode === 'delete' ? ' destructive' : '')} disabled={busy}>
                {busy && <LoaderCircle className="spin" />}
                {mode === 'delete' ? '确认删除' : mode === 'event' ? '保存事件' : '保存自选'}
              </button>
            </div>
          </form> : current ? <>
            <div className="panel">
              <div className="watch-bar">
                <h2>{current.symbol}<small>v{current.rev}</small></h2>
                <button onClick={() => edit('edit')}>编辑</button>
                <button className="danger" onClick={() => edit('delete')}>删除</button>
                <button className="quiet" onClick={() => { location.hash = 'pools/new/' + current.symbol }}>
                  <ListChecks />加入候选池</button>
                <button className="quiet" onClick={() => { location.hash = 'chains/company/' + current.symbol }}>
                  <Network />反查产业链
                </button>
                <button className="quiet" onClick={() => { location.hash = 'theses/new/watch/' + current.id + '/' + current.rev }}>
                  <NotebookPen />提炼论点
                </button>
                <button className="action primary" onClick={() => discuss('watch', current.id, current.rev)}>
                  <MessageCircle />讨论此股
                </button>
              </div>
              <h3>关注理由</h3><p>{current.reason}</p>
              <h3>失效条件</h3><p>{current.invalid_if}</p>
            </div>
            <Quote key={current.id + ':' + current.rev} token={token} item={current} />
            <div className="panel">
              <div className="watch-bar">
                <h2>事件时间线</h2>
                <button className="quiet" onClick={() => edit('event')}><Plus />记录事件</button>
              </div>
              {current.events.length ? <ol>
                {[...current.events].sort((a, b) => b.date.localeCompare(a.date)).map((entry, i) =>
                  <li key={i}><time>{entry.date}</time><p>{entry.note}</p><small>{entry.source}</small></li>)}
              </ol> : <p className="no-events">暂无研究事件。</p>}
            </div>
          </> : !error && <div className="panel empty-block">
            {id ? <><Eye /><strong>{expired ? '追踪版本已失效' : '这条追踪记录已不存在'}</strong>
                {found ? <button className="quiet" onClick={() => { location.hash = url(found) }}>查看最新版本</button>
                  : <p>请从当前自选列表中重新选择。</p>}</>
              : <><Star /><strong>从一只股票开始</strong><p>添加自选股，记录关注理由和判断失效的条件。</p></>}
          </div>}
      </div>
    </div>
  </div>
}
