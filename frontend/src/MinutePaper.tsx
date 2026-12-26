import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Play, RefreshCw, Square } from 'lucide-react'
import { api } from './api'
import { useResource } from './useResource'
import type { MinuteStrategy } from './MinuteStrategies'

type Stock = {symbol: string; groups?: string[]}
type Side = 'buy' | 'sell'
type Position = {shares: number; value: number; pending: Side | null; signal_time: string | null}
type Order = {
  time: string; symbol: string; signal_time: string; side: Side; shares: number
  status: 'filled' | 'deferred' | 'rejected'; reason: string | null; price: number | null; fees: number
}
type Account = {
  id: string; rev: number; group: string; symbols: string[]; strategy: MinuteStrategy
  started_at: string; stopped_at: string | null; running: boolean; error: string; cash: number
  state: {last_time: string | null; positions: Record<string, Position>; cash: number; equity: number; fees: number; fills: number}
  days: {date: string; opening: number; equity: number; profit: number; return_pct: number}[]
  orders: Order[]; warnings?: string[]
}
const label = (s: MinuteStrategy) => s.name + ' · v' + s.version + ' · ' + s.interval + ' 分钟'
const stamp = (time: string | null) => time ? time.slice(0,16).replace('T',' ') : '—'
const amount = (value: number) => value.toLocaleString('zh-CN', {minimumFractionDigits: 2, maximumFractionDigits: 2})
const percent = (value: number) => (value > 0 ? '+' : '') + value.toFixed(4) + '%'
const direction = {buy:'买入', sell:'卖出'}
const states = {filled:'成交', deferred:'顺延', rejected:'拒单'}
const reasons: Record<string, string> = {
  t_plus_one:'隔日可卖', insufficient_cash:'资金不足', limit_up:'涨停', limit_down:'跌停', suspended:'停牌或零成交',
}
const message = (e: unknown) => e instanceof Error && !(e instanceof TypeError)
  ? e.message : '连接中断，请刷新账户核对处理结果。'

function Positions({row}: {row: Account}) {
  const {state, days, orders} = row
  const gain = (state.equity / row.cash - 1) * 100
  return <>
    <div className="paper-meta">
      <span>启动 <b>{stamp(row.started_at)}</b></span>
      <span>初始资金 <b>¥{amount(row.cash)}</b></span>
      <span>已计算至 <b>{stamp(state.last_time)}</b></span>
      <span>日结至 <b>{days.at(-1)?.date ?? '尚未日结'}</b></span>
      {row.stopped_at && <span>已终止 <b>{stamp(row.stopped_at)}</b></span>}
    </div>
    {row.error && <p className="problem" role="alert">{row.error}</p>}
    <div className="trace-metrics">
      <div>累计收益<strong className={gain > 0 ? 'rise' : gain < 0 ? 'fall' : ''}>{percent(gain)}</strong></div>
      <div>总资产（元）<strong>{amount(state.equity)}</strong></div>
      <div>可用现金（元）<strong>{amount(state.cash)}</strong></div>
      <div>累计费用（元）<strong>{amount(state.fees)}</strong></div>
    </div>
    {row.warnings?.map(w => <p className="minute-note" key={w}>{w}</p>)}
    <div className="trade-scroll" tabIndex={0}>
      <table aria-label="分组持仓与待单">
        <thead><tr><th>冻结名单</th><th>持仓（股）</th><th>市值（元）</th><th>待执行信号</th><th>信号时间</th></tr></thead>
        <tbody>{row.symbols.map(code => {
          const p = state.positions[code]
          return <tr key={code}><td>{code}</td><td>{p.shares}</td><td>{amount(p.value)}</td>
            <td>{p.pending ? direction[p.pending] : '—'}</td><td>{stamp(p.signal_time)}</td></tr>
        })}</tbody>
      </table>
    </div>
    <details>
      <summary>每日收益（{days.length} 日）</summary>
      {!days.length ? <p className="minute-note">暂无日结结果，交易日 15:30 后核对当日收益。</p> :
        <div className="trade-scroll" tabIndex={0}>
          <table aria-label="每日收益">
            <thead><tr><th>交易日</th><th>期初（元）</th><th>期末（元）</th><th>净盈亏（元）</th><th>收益率</th></tr></thead>
            <tbody>{[...days].reverse().map(d => <tr key={d.date}>
              <td>{d.date}</td><td>{amount(d.opening)}</td><td>{amount(d.equity)}</td>
              <td>{amount(d.profit)}</td><td>{percent(d.return_pct)}</td>
            </tr>)}</tbody>
          </table>
        </div>}
    </details>
    <details>
      <summary>委托明细（成交 {state.fills} 笔）</summary>
      {!orders.length ? <p className="minute-note">暂无模拟委托。</p> :
        <div className="trade-scroll" tabIndex={0}>
          <table aria-label="分组委托明细">
            <thead><tr><th>周期结束</th><th>标的</th><th>信号时间</th><th>方向</th><th>执行结果</th>
              <th>股数</th><th>价格（元）</th><th>费用（元）</th></tr></thead>
            <tbody>{[...orders].reverse().map((o,i) => <tr key={orders.length-i}>
              <td>{stamp(o.time)}</td><td>{o.symbol}</td><td>{stamp(o.signal_time)}</td><td>{direction[o.side]}</td>
              <td>{states[o.status]}{o.reason && ' · ' + (reasons[o.reason] ?? o.reason)}</td>
              <td>{o.shares}</td><td>{o.price == null ? '—' : amount(o.price)}</td><td>{amount(o.fees)}</td>
            </tr>)}</tbody>
          </table>
        </div>}
    </details>
  </>
}

function Activate({token, busy, submit}: {token: string; busy: boolean; submit: (path: string, body: object) => Promise<boolean>}) {
  const strategies = useResource<MinuteStrategy[]>('minute-strategies', token)
  const watch = useResource<Stock[]>('watch', token)
  const [group, choose] = useState('全部')
  const [consent, authorize] = useState(false)
  const request = useRef('')
  const rows = watch.data ?? []
  const groups = [...new Set(['全部', ...rows.flatMap(r => r.groups?.length ? r.groups : ['未分组'])])]
  const members = rows.filter(r => group === '全部' || (group === '未分组' ? !r.groups?.length : r.groups?.includes(group)))

  async function activate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !consent || !members.length) return
    const fields = new FormData(event.currentTarget)
    request.current ||= crypto.randomUUID()
    authorize(false)
    if (await submit('minute-paper', {group, confirmed_symbols: members.map(s => s.symbol),
      strategy_id: fields.get('version'), cash: Number(fields.get('cash')),
      request_id: request.current, authorized: true})) request.current = ''
  }
  return <>{strategies.fallback || watch.fallback || (!rows.length
    ? <p className="minute-note">请先<a href="#watch">添加自选股</a>，再选择分组和盘中策略。</p>
    : <form onSubmit={activate}>
      <fieldset disabled={busy} onChange={e => {
        if (e.target instanceof HTMLInputElement && e.target.name === 'consent') return
        request.current = ''
        authorize(false)
      }}>
        <label>自选组<select aria-label="模拟自选组" value={group} onChange={e => choose(e.target.value)}>
          {groups.map(g => <option key={g}>{g}</option>)}
        </select></label>
        <label>盘中策略<select aria-label="盘中模拟策略" required name="version">
          {strategies.data?.map(s => <option key={s.id} value={s.id}>{label(s)}</option>)}
        </select></label>
        <label>初始资金（元）<input name="cash" type="number" min="0.01" step="0.01" max={1e12}
          required aria-label="分组模拟本金" defaultValue={1000000} /></label>
        <p className="minute-note">启用时固定 {members.length} 只股票，共用一份本金。{members.map(s=>s.symbol).join('、')}
          {members.length > 30 && '。单个账户最多 30 只，请缩小分组。'}</p>
        <div className="paper-run">
          <label className="minute-grant"><input type="checkbox" name="consent" aria-label="授权分组模拟"
            checked={consent} onChange={e => authorize(e.target.checked)} />授权工作台按策略周期自动查询行情并计算模拟收益，不提交真实订单</label>
          <button className="action primary" disabled={!consent || !members.length || members.length > 30}>
            <Play />启用分组模拟</button>
        </div>
      </fieldset>
    </form>)}</>
}

export function MinutePaper({token, id, revision, active}: {
  token: string; id?: string; revision: number; active: boolean
}) {
  const [rows, list] = useState<Account[]>()
  const [selected, choose] = useState('')
  const [rosterVersion, refreshRoster] = useState(0)
  const [busy, lock] = useState(false)
  const [error, fail] = useState('')
  const [notice, notify] = useState('')
  const [loadError, readFail] = useState('')
  const account = id ? rows?.find(r => r.id === id) : rows?.find(r => r.id === selected) ?? rows?.[0]
  useEffect(() => {
    if (busy || !active) return
    const controller = new AbortController()
    let timer = 0
    async function read() {
      let delay = 15000
      try {
        const data = await api<{items: Account[]}>('minute-paper', token, undefined, controller.signal)
        if (controller.signal.aborted) return
        readFail('')
        list(data.items)
        if (!id) choose(key => key || data.items[0]?.id || '')
        if (data.items.some(r => r.running)) delay = 1800
      } catch(e) {
        if (!controller.signal.aborted) readFail(message(e))
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(read, delay)
      }
    }
    void read()
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [token, id, revision, busy, active])

  function select(key: string) {
    choose(key)
    notify('')
    fail('')
    if (id && location.hash === '#paper/' + id) location.hash = 'paper/' + key
  }
  async function submit(path: string, body: object) {
    if (busy) return false
    lock(true)
    fail('')
    notify('')
    try {
      const row = await api<Account>(path, token, body)
      list(old => [row, ...(old ?? []).filter(r => r.id !== row.id)])
      select(row.id)
      if (!row.error && !row.running) notify(path.endsWith('/stop') ? '已终止分组模拟'
        : path === 'minute-paper' ? '已启用分组模拟' : '已检查最新完整周期')
      return true
    } catch(e) { fail(message(e)); return false }
    finally { lock(false) }
  }
  return <section className="minute-paper">
    {!id && <div className="panel">
      <h2>分组模拟</h2>
      <Activate key={rosterVersion} token={token} busy={busy} submit={submit} />
    </div>}
    {loadError && <p className="problem" role="alert">{loadError}</p>}
    {error && <p className="problem" role="alert">{error}
      {error.startsWith('自选名单已变化') && <button type="button" className="quiet" disabled={busy}
        onClick={() => { fail(''); refreshRoster(n => n + 1) }}>刷新名单</button>}
    </p>}
    {notice && <p className="paper-status" role="status">{notice}</p>}
    {id && rows && !account && !loadError && <p className="problem" role="alert">找不到指定的模拟账户。</p>}
    {id && <a href="#paper">全部账户</a>}
    {account && <div className="panel minute-ledger">
      <div className="paper-toolbar">
        <h2>分组账户</h2>
        <select aria-label="分组模拟账户" value={account.id} disabled={busy} onChange={e => select(e.target.value)}>
          {rows?.map(r => <option key={r.id} value={r.id}>{r.group} · {label(r.strategy)} · {stamp(r.started_at)} · {r.id.slice(0,6)}</option>)}
        </select>
        <button className="action primary" disabled={busy || account.running}
            onClick={() => submit('minute-paper/'+account.id+'/advance', {})}>
            <RefreshCw className={account.running ? 'spin' : ''} />{account.running ? '计算中…' : '更新分组账户'}</button>
        {!account.stopped_at && <button className="quiet" disabled={busy || account.running} onClick={() => {
            if (window.confirm('确认终止该分组的模拟？保留历史结果并补算终止前的完整周期，终止后无法恢复。'))
              void submit('minute-paper/'+account.id+'/stop', {rev:account.rev})
          }}><Square />终止分组模拟</button>}
      </div>
      <Positions key={account.id} row={account} />
    </div>}
  </section>
}
