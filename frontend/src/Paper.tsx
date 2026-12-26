import { useEffect, useState, type FormEvent } from 'react'
import { CalendarClock, LoaderCircle, Play, RefreshCw } from 'lucide-react'
import { api } from './api'
import { NavChart, Orders, type NavPoint, type ValidationResult } from './Validation'
import { MinutePaper } from './MinutePaper'
import { StrategyTabs, type StrategyPeriod } from './StrategyTabs'
import './paper.css'

type Strategy = { id: string; name: string; version: number; initial_cash: number }
type Balances = { cash: number; shares: number; equity: number }
type Side = 'buy' | 'sell'
type PaperAccount = Balances & {
  id: string; rev: number; name: string; version: number; strategy_id: string; symbol: string
  start: string; as_of: string | null; initial_cash: number; return_pct: number
  source: 'eastmoney' | 'tencent' | null
  curve: (NavPoint & Balances & { signal: Side | null })[]
  orders: ValidationResult['traces'][number]['orders']
  pending: { side: Side; signal_date: string } | null
}
const money = (value: number) => value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const label = (row: Strategy | PaperAccount) => row.name + ' · v' + row.version
const signal = (side: Side | null) => side === 'buy' ? '买入' : side === 'sell' ? '卖出' : '—'
const failure = (e: unknown) => e instanceof Error && !(e instanceof TypeError)
  ? e.message : '连接中断，请刷新账户后核实更新状态。'

function Ledger({ account }: { account: PaperAccount }) {
  const { curve, pending, return_pct: gain } = account
  return <>
    <div className="paper-meta">
      <span>启用日 <b>{account.start}</b></span>
      <span>结算至 <b>{account.as_of ?? '尚未结算'}</b></span>
      <span>初始资金 <b>¥{money(account.initial_cash)}</b></span>
    </div>
    {account.source === 'eastmoney' && <p className="paper-status">备用行情未标记公司行为，请核实跨除息日的收益。</p>}
    <div className="trace-metrics">
      <div>累计收益<strong className={gain > 0 ? 'rise' : gain < 0 ? 'fall' : ''}>
        {gain > 0 ? '+' : ''}{gain.toFixed(4)}%</strong></div>
      <div>总资产（元）<strong>{money(account.equity)}</strong></div>
      <div>可用现金（元）<strong>{money(account.cash)}</strong></div>
      <div>持仓（股）<strong>{account.shares.toLocaleString('zh-CN')}</strong></div>
    </div>
    <p className="paper-pending">待执行信号
      <strong>{pending ? pending.signal_date + ' · ' + signal(pending.side) : '无'}</strong>
    </p>
    {curve.length > 0 ? <>
      <NavChart key={account.rev} points={curve} name="模拟" />
      <div className="trade-details">
        <h2>逐日资产</h2>
        <div className="trade-scroll" tabIndex={0}>
          <table aria-label="逐日资产">
            <thead><tr>{['交易日', '净值', '总资产（元）', '现金（元）', '持仓（股）', '收盘信号']
              .map(name => <th key={name}>{name}</th>)}</tr></thead>
            <tbody>{[...curve].reverse().map(point => <tr key={point.date}>
              <td>{point.date}</td><td>{point.nav.toFixed(6)}</td>
              <td>{money(point.equity)}</td><td>{money(point.cash)}</td>
              <td>{point.shares.toLocaleString('zh-CN')}</td><td>{signal(point.signal)}</td>
            </tr>)}</tbody>
          </table>
        </div>
      </div>
    </> : <div className="paper-empty"><CalendarClock />
      暂无已结算交易日。收盘数据可用后，请手动更新。
    </div>}
    <Orders orders={account.orders} />
  </>
}

export function Paper({ token, id }: { token: string; id?: string }) {
  const [strategies, setStrategies] = useState<Strategy[]>([])
  const [accounts, setAccounts] = useState<PaperAccount[]>()
  const [period, choose] = useState<StrategyPeriod>()
  const [chosen, setChosen] = useState('')
  const [selected, setSelected] = useState('')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState<'loading' | 'create' | 'advance' | null>('loading')
  const [attempt, refresh] = useState(0)
  // Both kinds of account share #paper/<id>. Resolve it before displaying the first panel.
  const linked = id ? accounts?.find(item => item.id === id) : undefined
  const account = linked ?? accounts?.find(item => item.id === selected) ?? accounts?.[0]
  const active = period ?? (linked ? 'daily' : 'minute')
  const strategy = strategies.find(item => item.id === chosen)
    ?? strategies.find(item => item.name === 'three-down' && item.version === 1) ?? strategies[0]

  useEffect(() => {
    let stale = false
    setBusy('loading')
    setError('')
    setMessage('')
    Promise.all([api<Strategy[]>('strategies', token), api<PaperAccount[]>('paper', token)])
      .then(([list, rows]) => {
        if (stale) return
        setStrategies(list)
        setAccounts(rows)
      })
      .catch(e => { if (!stale) setError(failure(e)) })
      .finally(() => { if (!stale) setBusy(null) })
    return () => { stale = true }
  }, [token, attempt])

  async function update(symbol?: string) {
    if (busy) return
    const creating = symbol !== undefined
    setBusy(creating ? 'create' : 'advance')
    setError('')
    setMessage('')
    try {
      // Activation and settlement boundaries are exclusively decided by the server.
      let row: PaperAccount
      if (creating) row = await api<PaperAccount>('paper', token, { strategy_id: strategy.id, symbol })
      else if (account) row = await api<PaperAccount>('paper/' + encodeURIComponent(account.id) + '/advance', token, {})
      else return
      setAccounts(prev => [row, ...(prev ?? []).filter(item => item.id !== row.id)])
      setSelected(row.id)
      if (id !== undefined && creating && location.hash === '#paper/' + id) location.hash = 'paper/' + row.id
      setMessage(creating ? '已启用模拟账户' : row.as_of === account?.as_of
        ? '暂无新交易日可结算' : '已更新至 ' + row.as_of)
    } catch (problem) {
      setError(failure(problem))
    } finally {
      setBusy(null)
    }
  }

  function activate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const symbol = String(new FormData(event.currentTarget).get('symbol')).trim()
    if (symbol) void update(symbol)
  }

  return <div className="paper">
    <div className="page-heading">
      <h1>模拟收益</h1>
      <button className="quiet" disabled={!!busy} onClick={() => refresh(n => n + 1)}>
        <RefreshCw className={busy === 'loading' ? 'spin' : ''} />刷新账户
      </button>
    </div>
    {id && !accounts && busy ? <p role="status">正在读取模拟账户…</p> : <>
      <StrategyTabs period={active} onChange={choose} />
      <div hidden={active !== 'minute'}>
        <MinutePaper token={token} id={linked ? undefined : id} revision={attempt} active={active === 'minute'} />
      </div>
      <div hidden={active !== 'daily'}>
        <form className="panel paper-form" onSubmit={activate}>
          <h2>单股模拟</h2>
          <label>策略版本
            <select aria-label="策略版本" disabled={!!busy} value={strategy?.id ?? ''}
              onChange={event => setChosen(event.target.value)}>
              {strategies.map(s => <option key={s.id} value={s.id}>{label(s)}</option>)}
            </select>
          </label>
          <label>证券代码
            <input name="symbol" required aria-label="证券代码" placeholder="例如 600036.SH"
              autoComplete="off" disabled={!!busy} pattern=".*\S.*" />
          </label>
          <button className="action primary" disabled={!!busy || !strategy}>
            {busy === 'create' ? <LoaderCircle className="spin" /> : <Play />}启用模拟
          </button>
          <p>上海时间 15:30 起启用的账户从次日开始。手动更新仅补齐已完成的交易日，不会提交真实委托。</p>
        </form>
        {error && <div role="alert" className="problem">{error}</div>}
        {message && <p className="paper-status" role="status">{message}</p>}
        {account ? <div className="panel">
          <div className="paper-toolbar">
            <h2>模拟账户</h2>
            <select aria-label="模拟账户" value={account.id} disabled={!!busy}
              onChange={e => {
                if (id !== undefined) location.hash = 'paper/' + e.target.value
                else { setSelected(e.target.value); setMessage(''); setError('') }
              }}>
              {accounts?.map(item => <option key={item.id} value={item.id}>
                {item.symbol}　{label(item)}　{item.start}
              </option>)}
            </select>
            <button className="action primary" disabled={!!busy} onClick={() => update()}>
              <RefreshCw className={busy === 'advance' ? 'spin' : ''} />手动更新
            </button>
          </div>
          <Ledger key={account.id} account={account} />
        </div> : !busy && !error && <div className="paper-empty">
          <CalendarClock />选择策略版本并填写证券代码，开始跟踪模拟收益。
        </div>}
      </div>
    </>}
  </div>
}
