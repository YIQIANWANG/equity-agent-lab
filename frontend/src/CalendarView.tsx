import { useEffect, useState } from 'react'
import { ArrowUpRight, ChevronLeft, ChevronRight } from 'lucide-react'
import { useResource } from './Results'
import './calendar-view.css'

const states = { late: '已逾期', today: '今日到期', future: '即将到期', done: '已完成' }
type Entry = { id: string; kind: string; title: string; detail: string; date: string; status: keyof typeof states; href: string }
type Scope = 'stock' | 'research' | 'all'

export function CalendarView({ token, scope }: { token: string; scope: Scope }) {
  const [revision, refresh] = useState(0)
  const [month, changeMonth] = useState('')
  const [day, select] = useState('')
  const [status, filter] = useState('')
  const {data, fallback} = useResource<{today: string; items: Entry[]}>('calendar?scope=' + scope, token, revision)
  useEffect(() => {
    const timer = setInterval(() => { if (!document.hidden) refresh(n => n + 1) }, 60000)
    return () => clearInterval(timer)
  }, [])
  if (fallback || !data) return fallback
  const active = month || data.today.slice(0,7)
  const [year, number] = active.split('-').map(Number)
  const offset = (new Date(year,number-1,1).getDay() + 6) % 7
  const days = new Date(year,number,0).getDate()
  const scoped = data.items.filter(item => !status || status === item.status)
  const shown = scoped.filter(item => !day || day === item.date)
  const counts = new Map<string,number>()
  for (const item of scoped) counts.set(item.date,(counts.get(item.date) ?? 0) + 1)
  function shift(delta: number) {
    changeMonth(new Date(Date.UTC(year, number-1+delta,1)).toISOString().slice(0,7))
    select('')
  }
  const Heading = scope === 'all' ? 'h2' : 'h1'
  return <section className="panel agenda" aria-label="事件日历">
    <div className="agenda-bar"><Heading>事件日历</Heading>
      {scope === 'research' && <a href="#events/all">历史事件与简报</a>}
      <button onClick={() => refresh(n => n + 1)}>刷新日历</button>
    </div>
    <div className="agenda-body">
      <div>
        <div className="agenda-bar">
          <button aria-label="上个月" onClick={() => shift(-1)}><ChevronLeft /></button>
          <strong>{year} 年 {number} 月</strong>
          <button onClick={() => { changeMonth(''); select(data.today); filter('') }}>今天</button>
          <button aria-label="下个月" onClick={() => shift(1)}><ChevronRight /></button>
        </div>
        <div className="agenda-grid">
          {[...'一二三四五六日'].map(x => <span key={x}>{x}</span>)}
          {Array.from({length:days}, (_,i) => {
            const date = active + '-' + String(i+1).padStart(2,'0')
            return <button key={date} aria-label={date + '，' + (counts.get(date) ?? 0) + ' 项'}
              style={i === 0 ? {gridColumn: offset + 1} : undefined}
              aria-pressed={day === date} aria-current={date === data.today ? 'date' : undefined}
              onClick={() => select(day === date ? '' : date)}>{i+1}{counts.has(date) && <i/>}</button>
          })}
        </div>
      </div>
      <div>
        <div className="agenda-filters">
          <button aria-pressed={!status && !day} onClick={() => { select(''); filter('') }}>全部</button>
          {Object.entries(states).map(([value,name]) =>
            <button key={value} aria-pressed={status === value}
              onClick={() => { filter(status === value ? '' : value); select('') }}>{name}</button>)}
          {day && <button onClick={() => select('')}>{day} ×</button>}
        </div>
        <div className="agenda-items">
          {!shown.length && <p>暂无符合条件的事件</p>}
          {shown.map(item => <a key={item.id} href={'#' + item.href}>
            <div className="agenda-bar"><time>{item.date}</time><span>{item.kind}</span>
              <span data-status={item.status}>{states[item.status]}</span><ArrowUpRight /></div>
            <strong>{item.title}</strong>{item.detail && <p>{item.detail}</p>}
          </a>)}
        </div>
      </div>
    </div>
  </section>
}
