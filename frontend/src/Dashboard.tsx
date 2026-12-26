import { useState } from 'react'
import { ArrowUpRight, RefreshCw } from 'lucide-react'
import type { Board } from './Watch'
import { CalendarView } from './CalendarView'
import { useResource } from './Results'
import './dashboard.css'

function ReturnValue({ value }: { value: number | null }) {
  if (value == null) return null
  return <strong className={value > 0 ? 'rise' : value < 0 ? 'fall' : ''}>{value > 0 ? '+' : ''}{value}%</strong>
}

function StockLeaders({token}: {token: string}) {
  const {data, fallback} = useResource<Board>('watch/board', token)
  return <section className="panel" aria-label="个股">
    <h2>个股<a href="#watch">自选股<ArrowUpRight /></a></h2>
    {fallback || (data && <>
      {data.leaders.length ? data.leaders.map((row, index) => row.quote &&
        <a className="leader" key={row.id} href={'#analysis/' + row.symbol}>
          <b>{index + 1}</b>
          <span>{row.name || row.symbol}<time>{row.quote.quote_time.slice(0,16).replace('T',' ')}</time></span>
          <span>{row.quote.price.toFixed(2)}</span>
          <ReturnValue value={row.quote.change_pct} />
        </a>) : <p>暂无可比较的行情</p>}
      {data.rows.some(r => !r.quote) && <p>有效行情 {data.rows.filter(r => r.quote).length} / {data.rows.length}，缺失项未参与排名。</p>}
      {data.warnings.map(w => <p key={w}>{w}</p>)}
    </>)}
  </section>
}

type Rankings = {
  today: string; pending: string[]
  items: {name:string; id:string; return_pct:number; profit:number; opening:number; accounts:number}[]
}
function StrategyLeaders({token}: {token: string}) {
  const {data, fallback} = useResource<Rankings>('minute-paper/leaders', token)
  return <section className="panel strategy-leaders" aria-label="策略">
    <h2>策略<a href="#paper">查看模拟收益<ArrowUpRight /></a></h2>
    {fallback || (data && <>
      {data.items.length ? data.items.map((row, index) =>
        <a className="leader" key={row.name} href={'#paper/' + row.id}>
          <b>{index + 1}</b>
          <span>{row.name}<time>{data.today} · {row.accounts} 个账户</time></span>
          <ReturnValue value={Number(row.return_pct.toFixed(4))} />
        </a>) : <p>暂无已结算的模拟收益</p>}
      {!!data.pending.length && <p>待结算 · {data.pending.join('、')}</p>}
      {!!data.items.length && <p>同名策略合并全部应结账户，按当日总盈亏除以期初总权益排名。</p>}
    </>)}
  </section>
}

export function Dashboard({ token }: { token: string }) {
  const [revision, refresh] = useState(0)
  return <div className="dashboard">
    <div className="page-heading"><h1>首页</h1>
      <button className="quiet" onClick={() => refresh(n => n + 1)}><RefreshCw />刷新</button>
    </div>
    <div className="dash-grid rankings" key={revision}>
      <StockLeaders token={token} />
      <StrategyLeaders token={token} />
    </div>
    <CalendarView token={token} scope="all" refreshKey={revision} />
  </div>
}
