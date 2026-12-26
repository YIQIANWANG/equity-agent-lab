import { useState } from 'react'
import { ArrowUpRight, ChevronDown, RefreshCw } from 'lucide-react'
import type { Board } from './Watch'
import { CalendarAgenda, useCalendar, type CalendarData } from './CalendarView'
import { useResource } from './useResource'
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

function DailyAgenda({ today, items }: CalendarData) {
  const [open, setOpen] = useState('')
  // Use the server's Shanghai calendar day, independent of the browser time zone.
  const date = new Date(today + 'T00:00:00Z')
  const weekday = '日一二三四五六'[date.getUTCDay()]
  const [year, month, day] = today.split('-')
  date.setUTCDate(date.getUTCDate() + 7)
  const end = date.toISOString().slice(0, 10)
  const groups = [
    { key: 'late', label: '已逾期', rows: items.filter(e => e.status === 'late') },
    { key: 'today', label: '今日到期', rows: items.filter(e => e.status === 'today') },
    { key: 'week', label: '未来 7 天', rows: items.filter(e => e.status === 'future' && e.date <= end) },
  ]
  const selected = groups.find(g => g.key === open)
  return <section className="daily-agenda" aria-label="投研待办">
    <div className="daily-summary">
      <time dateTime={today}>
        <strong>{day}</strong>
        <span>星期{weekday}<small>{year} 年 {Number(month)} 月</small></span>
      </time>
      <div className="daily-counts">
        {groups.map(({ key, rows, label }) => <button key={key} type="button" data-group={key} data-empty={rows.length ? undefined : true}
          aria-expanded={open === key} aria-controls="daily-items" aria-label={label + '，' + rows.length + ' 项'}
          onClick={() => setOpen(open === key ? '' : key)}>
          <span>{label}<ChevronDown /></span>
          <strong>{rows.length}</strong>
        </button>)}
      </div>
      <svg className="daily-hills" viewBox="0 0 300 104" preserveAspectRatio="xMaxYMax slice" aria-hidden="true">
        <circle cx="219" cy="35" r="16" fill="#edbf76" />
        <path d="M0 93Q45 88 88 58T161 47T226 45T300 20V104H0Z" fill="#c7e6dd" />
        <path d="M0 101Q65 99 91 74T153 59T216 68T300 39V104H0Z" fill="#a1d4c8" />
        <path d="M0 102Q90 95 151 74T225 82T300 58V104H0Z" fill="#70b8a9" />
        {Array.from({ length: 11 }, (_, i) =>
          <path key={i} d="M0 97C74 106 91 53 158 83S248 62 300 68" transform={'translate(0 ' + (i * 3) + ')'}
            stroke="#f7fffb" strokeWidth=".8" opacity=".6" fill="none" />)}
      </svg>
    </div>
    <div id="daily-items" hidden={!selected}>
      {selected && (selected.rows.length ? selected.rows.map(e =>
        <a key={e.source + e.id} href={'#' + e.href}>
          <time dateTime={e.date}>{e.date}</time><span>{e.title}</span><ArrowUpRight />
        </a>) : <p>{open === 'week' ? '未来 7 天暂无到期事项' : open === 'today' ? '今天没有到期事项' : '没有逾期事项'}</p>)}
    </div>
  </section>
}

export function Dashboard({ token }: { token: string }) {
  const [revision, refresh] = useState(0)
  const calendar = useCalendar(token, 'all', revision)
  return <div className="dashboard">
    <div className="page-heading"><h1>首页</h1>
      <button className="quiet" onClick={() => refresh(n => n + 1)}><RefreshCw />刷新</button>
    </div>
    {!calendar.fallback && calendar.data && <DailyAgenda {...calendar.data} />}
    <div className="dash-grid rankings" key={revision}>
      <StockLeaders token={token} />
      <StrategyLeaders token={token} />
    </div>
    <CalendarAgenda {...calendar} />
  </div>
}
