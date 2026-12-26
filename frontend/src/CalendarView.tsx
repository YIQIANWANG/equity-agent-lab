import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { ArrowUpRight, ChevronDown, ChevronLeft, ChevronRight, RefreshCw, X } from 'lucide-react'
import { useResource } from './useResource'
import { DeleteResearch } from './DeleteResearch'
import './calendar-view.css'

const states = { late: '已逾期', today: '今日到期', future: '即将到期', done: '已完成' }
type Entry = { id: string; updated: string; source: 'event' | 'review' | 'deadline'; kind: string; title: string; detail: string; date: string; status: keyof typeof states; href: string }
export type CalendarData = { today: string; items: Entry[] }
type Scope = 'stock' | 'research' | 'all'
const weekdays = [...'一二三四五六日']
const pad = (n: number) => String(n).padStart(2, '0')
const monthOf = (year: number, month: number) => String(year).padStart(4, '0') + '-' + pad(month)

type Picker = 'year' | 'month'

function MonthHeading({ year, month, select }: { year: number; month: number; select: (period: string) => void }) {
  const [open, setOpen] = useState<Picker>()
  const [decade, setDecade] = useState(0)
  const [input, setInput] = useState('')
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const id = useId()
  const years = open === 'year'
  const columns = years ? 5 : 4
  const start = years ? decade : 1
  const selected = years ? year : month

  useEffect(() => {
    if (!open) return
    function dismiss(event: Event) {
      if (!root.current?.contains(event.target as Node)) setOpen(undefined)
    }
    document.addEventListener('pointerdown', dismiss)
    document.addEventListener('focusin', dismiss)
    return () => {
      document.removeEventListener('pointerdown', dismiss)
      document.removeEventListener('focusin', dismiss)
    }
  }, [open])

  function close() {
    setOpen(undefined)
    trigger.current?.focus()
  }

  function choose(value: number) {
    select(years ? monthOf(value, month) : monthOf(year, value))
    close()
  }

  function heading(kind: Picker, label: string, value: string) {
    return <button type="button" aria-label={'切换' + label + '，当前 ' + value}
      aria-haspopup="dialog" aria-expanded={open === kind} aria-controls={open === kind ? id : undefined}
      onClick={event => {
        trigger.current = event.currentTarget
        setDecade(year - year % 10)
        setInput('')
        setOpen(open === kind ? undefined : kind)
      }}>{value}<ChevronDown /></button>
  }

  return <div className="agenda-switch" ref={root} onKeyDown={event => {
    if (open && event.key === 'Escape') {
      event.stopPropagation()
      close()
    }
  }}>
    {heading('year', '年份', year + ' 年')}
    {heading('month', '月份', month + ' 月')}
    {open && <div className="agenda-popup" role="dialog" id={id} key={open} aria-label={years ? '选择年份' : '选择月份'}>
      {years && <div className="agenda-decade">
        <button type="button" aria-label="前十年" disabled={decade === 0} onClick={() => setDecade(decade - 10)}><ChevronLeft /></button>
        <strong aria-live="polite">{decade || 1} – {decade + 9}</strong>
        <button type="button" aria-label="后十年" disabled={decade === 9990} onClick={() => setDecade(decade + 10)}><ChevronRight /></button>
      </div>}
      <div className="agenda-options" data-unit={open}>
        {Array.from({ length: years ? 10 : 12 }, (_, i) => {
          const value = start + i
          if (!value) return <span key={i} />
          const active = value === selected
          return <button type="button" key={i} aria-pressed={active} autoFocus={active}
            onClick={() => choose(value)} onKeyDown={event => {
              const step = { ArrowUp: -columns, ArrowDown: columns, ArrowLeft: -1, ArrowRight: 1 }[event.key]
              if (!step) return
              event.preventDefault()
              const next = event.currentTarget.parentElement?.children[i + step]
              if (next instanceof HTMLButtonElement) next.focus()
            }}>{years ? value : value + ' 月'}</button>
        })}
      </div>
      {years && <form className="agenda-jump" onSubmit={event => {
        event.preventDefault()
        if (Number(input)) choose(Number(input))
      }}>
        <input aria-label="跳转至年份" placeholder="输入年份" inputMode="numeric" maxLength={4} autoComplete="off"
          value={input} onChange={event => setInput(event.target.value.replace(/[^0-9]/g, ''))} />
        <button type="submit" disabled={!Number(input)}>跳转</button>
      </form>}
    </div>}
  </div>
}

type CalendarProps<T> = {
  header?: ReactNode
  reference: string
  initialMonth?: string
  readOnly?: boolean
  groups: { key: string; name: string; rows: T[] }[]
  showCounts?: boolean
  isDue: (row: T) => boolean
  renderItems: (items: T[], day: string) => ReactNode
}

export function CalendarPanel<T extends { date: string }>({
  header, reference, initialMonth, readOnly, groups, showCounts, isDue, renderItems,
}: CalendarProps<T>) {
  const [selection, select] = useState(initialMonth ?? '')
  const [filter, setFilter] = useState('')
  // A target or user selection pins a month or day. Otherwise follow the server date.
  const period = selection || reference.slice(0, 7)
  const month = period.slice(0, 7)
  const day = period.length === 10 ? period : ''
  const [year, number] = month.split('-').map(Number)
  const start = new Date(month + '-01T00:00:00Z')
  const offset = (start.getUTCDay() + 6) % 7
  const end = new Date(start)
  end.setUTCMonth(number, 0)
  const days = end.getUTCDate()
  const cells = Math.ceil((offset + days) / 7) * 7
  const all = groups[0].rows
  const scoped = groups.find(group => group.key === filter)?.rows ?? all
  const inMonth = (row: T) => row.date.startsWith(month)
  const monthly = scoped.filter(inMonth)
  const shown = day ? monthly.filter(row => row.date === day) : monthly
  const counts = new Map<string, number>()
  const due = new Set<string>()
  for (const row of monthly) {
    counts.set(row.date, (counts.get(row.date) ?? 0) + 1)
    if (isDue(row)) due.add(row.date)
  }

  function shift(step: number) {
    const shifted = new Date(start)
    shifted.setUTCMonth(number - 1 + step)
    select(shifted.toISOString().slice(0, 7))
  }

  return <section className="panel agenda" aria-label="事件日历">
    {header}
    <div className="agenda-month" role="group" aria-label="选择年月">
      <MonthHeading year={year} month={number} select={select} />
      <button aria-label="上个月" disabled={month === '0001-01'} onClick={() => shift(-1)}><ChevronLeft /></button>
      <button onClick={() => { select(reference); setFilter('') }}>{readOnly ? '回看日' : '今天'}</button>
      <button aria-label="下个月" disabled={month === '9999-12'} onClick={() => shift(1)}><ChevronRight /></button>
    </div>
    <div className="agenda-grid">
      {weekdays.map(name => <span key={name}>{name}</span>)}
      {Array.from({ length: cells }, (_, cell) => {
        const dayNumber = cell - offset + 1
        if (dayNumber < 1 || dayNumber > days) {
          const outside = new Date(start)
          outside.setUTCDate(dayNumber)
          return <span key={cell} aria-hidden="true" className="agenda-outside">{outside.getUTCDate()}</span>
        }
        const date = month + '-' + pad(dayNumber)
        const count = counts.get(date) ?? 0
        return <button key={date} aria-label={date + '，' + count + ' 项'}
          aria-pressed={day === date} aria-current={date === reference ? 'date' : undefined}
          onClick={() => select(day === date ? month : date)}>
          <span>{dayNumber}</span>
          {count > 0 && <b data-due={due.has(date)}>{count > 99 ? '99+' : count}</b>}
        </button>
      })}
    </div>
    <div className="agenda-range">
      <div aria-live="polite">
        <strong>{number} 月{day ? ' ' + Number(day.slice(8)) + ' 日' : ''}事件</strong>
        <span>{shown.length}</span>
        {day && <button aria-label="清除日期筛选" title="显示整月" onClick={() => select(month)}><X /></button>}
      </div>
      <div className="agenda-filters" role="group" aria-label="筛选事件">
        {groups.map(({key, name, rows}) => <button key={key} aria-pressed={filter === key}
          onClick={() => { setFilter(filter === key ? '' : key); if (!key) select(month) }}>
          {name}{showCounts && ' ' + rows.filter(inMonth).length}
        </button>)}
      </div>
    </div>
    {shown.length ? renderItems(shown, day) : <p className="agenda-empty">
      {filter ? '暂无符合条件的事件' : day ? '当天暂无事件' : '该月暂无事件'}
    </p>}
  </section>
}

export function useCalendar(token: string, scope: Scope, refreshKey = 0) {
  const [revision, refresh] = useState(0)
  const result = useResource<CalendarData>('calendar?scope=' + scope, token, revision + refreshKey)
  useEffect(() => {
    const timer = setInterval(() => { if (!document.hidden) refresh(n => n + 1) }, 60000)
    return () => clearInterval(timer)
  }, [])
  return { ...result, token, scope, reload: () => refresh(n => n + 1) }
}

export function CalendarView({ token, scope }: { token: string; scope: Scope }) {
  const calendar = useCalendar(token, scope)
  return <CalendarAgenda {...calendar} />
}

export function CalendarAgenda({ token, scope, data, fallback, reload }: ReturnType<typeof useCalendar>) {
  if (fallback || !data) return fallback
  const Heading = scope === 'all' ? 'h2' : 'h1'
  const groups = [{ key: '', name: '全部', rows: data.items }, ...Object.entries(states).map(([key, name]) =>
    ({ key, name, rows: data.items.filter(item => item.status === key) }))]
  return <CalendarPanel reference={data.today} groups={groups} isDue={row => row.status === 'late'}
    header={<div className="agenda-bar">
      <Heading>事件日历</Heading>
      {scope === 'research' && <a href="#events/all">历史事件与简报<ArrowUpRight /></a>}
      <button aria-label="刷新日历" title="刷新日历" onClick={reload}><RefreshCw /></button>
    </div>}
    renderItems={shown => <div className="agenda-items">
      {shown.map(item => <div className="agenda-row" key={item.source + '-' + item.id}>
        <a href={'#' + item.href}>
          <time dateTime={item.date}>{item.date}</time>
          <div><strong>{item.title}</strong>
            <p>{item.kind}{item.detail && ' · ' + item.detail}</p>
          </div>
          <span data-status={item.status}>{states[item.status]}</span><ArrowUpRight />
        </a>
        <DeleteResearch token={token} kind={item.source} id={item.id} stamp={item.updated}
          title={item.date + ' · ' + item.kind + ' · ' + item.title} onDeleted={reload} />
      </div>)}
    </div>} />
}
