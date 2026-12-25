import { useState } from 'react'
import {
  ArrowUpRight, Blocks, CalendarCheck, ChevronDown, ChevronRight, CircleAlert,
  Clock3, Files, FlaskConical, MessageCircle, RefreshCw, ShieldAlert, WalletCards,
} from 'lucide-react'
import type { Board } from './Watch'
import { CalendarView } from './CalendarView'
import { useResource } from './Results'
import './dashboard.css'

const targets = {
  thesis: 'theses', event: 'events/item', brief: 'events/brief', review: 'reviews',
  retrospective: 'retrospectives', pool: 'pools', lab: 'lab', record: 'record', paper: 'paper',
  report: 'reports', chain: 'chains',
}
type Card = {
  kind: keyof typeof targets; id: string; updated: string; label: string; title: string; detail: string
  thesis_id?: string; due_on?: string; synthetic?: boolean; return_pct?: number | null
}
type Snapshot = Record<keyof typeof sections, Card[]> & {
  as_of: string; since: string; warnings: string[];
  strategies: { id: string; name: string; version: number }[]; version_count: number
}
type Props = {
  token: string; sessions: number; connected: boolean;
  discuss: (kind: string, id: string) => void
}
const sections = {
  due: { title: '待复核论点', icon: CalendarCheck, empty: '没有待复盘的到期论点。', path: 'theses', link: '投资论点' },
  risks: { title: '风险线索', icon: ShieldAlert, empty: '当前记录中暂无风险线索。', path: 'reviews', link: '投研评审' },
  changes: { title: '近 7 日变化', icon: Clock3, empty: '最近七天没有新记录。', path: 'events', link: '事件日历' },
  history: { title: '历史验证', icon: FlaskConical, empty: '还没有已保存的回测或策略实验。', path: 'validation', link: '运行验证' },
  paper: { title: '前向模拟', icon: WalletCards, empty: '尚未启用模拟账户。', path: 'paper', link: '模拟收益' },
  other: { title: '其他成果', icon: Files, empty: '暂无区间统计、选股、联合研究或失败记录。', path: 'jobs', link: '定时任务' },
}
const href = (item: Pick<Card, 'kind' | 'id'>) => '#' + targets[item.kind] + '/' + encodeURIComponent(item.id)
const label = (item: Pick<Card, 'label' | 'synthetic'>) => (item.synthetic ? '合成样本 · ' : '') + item.label

function ReturnValue({ item }: { item: Pick<Card,'return_pct'> }) {
  const value = item.return_pct
  if (value == null) return null
  return <strong className={value > 0 ? 'rise' : value < 0 ? 'fall' : ''}>{value > 0 ? '+' : ''}{value}%</strong>
}

function Item({ item, due }: { item: Card; due: boolean }) {
  const prefix = item.due_on && '复核日 ' + item.due_on + ' · '
  return <article className="dash-item">
    <a className="dash-target" href={href(item)}>
      <div className="dash-line">
        <span className={'dash-tag' + (item.synthetic ? ' sample' : '')}>{label(item)}</span>
        {item.due_on ? <small>复核日 {item.due_on}</small> : <time>{new Date(item.updated).toLocaleDateString('zh-CN', {timeZone:'Asia/Shanghai'})}</time>}
        <ChevronRight />
      </div>
      <div className="dash-line dash-name"><strong>{item.title}</strong><ReturnValue item={item} /></div>
      <p>{prefix && item.detail.startsWith(prefix) ? item.detail.slice(prefix.length) : item.detail}</p>
    </a>
    {due && <a className="dash-aux" href={'#retrospectives/new/' + item.id}>去复盘<ArrowUpRight /></a>}
    {item.thesis_id && item.kind !== 'thesis' &&
      <a className="dash-aux" href={'#theses/' + item.thesis_id}>查看原论点<ArrowUpRight /></a>}
  </article>
}

function Group({ name, rows }: { name: keyof typeof sections; rows: Card[] }) {
  const [expanded, expand] = useState(false)
  const { title, icon: Icon, empty, path, link } = sections[name]
  return <section className={'panel dash-group ' + name} aria-label={title} id={'dash-' + name} tabIndex={-1}>
    <div className="dash-line dash-head">
      <h2><Icon />{title}</h2><span>{rows.length}</span>
      <a href={'#' + path}>{link}<ArrowUpRight /></a>
    </div>
    {!rows.length && <p className="dash-empty">{empty}</p>}
    {(expanded ? rows : rows.slice(0, 3)).map(item =>
      <Item key={item.kind + item.id} item={item} due={name === 'due'} />)}
    {rows.length > 3 && <button className="dash-more" aria-expanded={expanded} onClick={() => expand(!expanded)}>
      {expanded ? '收起' : '展开全部'}<ChevronDown />
    </button>}
  </section>
}

function StockLeaders({token}: {token: string}) {
  const {data, fallback} = useResource<Board>('watch/board', token)
  return <section className="panel" aria-label="今日个股 Top 3">
    <h2>今日个股 Top 3<a href="#watch">自选股<ArrowUpRight /></a></h2>
    {fallback || (data && <>
      {data.leaders.length ? data.leaders.map((row, index) => row.quote &&
        <a className="leader" key={row.id} href={'#analysis/' + row.symbol}>
          <b>{index + 1}</b>
          <span>{row.name || row.symbol}<time>{row.quote.source === 'synthetic' ? '合成样本 · ' : ''}
            {row.quote.quote_time.slice(0,16).replace('T',' ')}</time></span>
          <span>{row.quote.price.toFixed(2)}</span>
          <ReturnValue item={{return_pct: row.quote.change_pct}} />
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
  return <section className="panel strategy-leaders" aria-label="今日策略 Top 3">
    <h2>今日策略 Top 3<a href="#paper">查看模拟收益<ArrowUpRight /></a></h2>
    {fallback || (data && <>
      {data.items.length ? data.items.map((row, index) =>
        <a className="leader" key={row.name} href={'#paper/' + row.id}>
          <b>{index + 1}</b>
          <span>{row.name}<time>{data.today} · {row.accounts} 个账户</time></span>
          <ReturnValue item={{return_pct:Number(row.return_pct.toFixed(4))}} />
        </a>) : <p>暂无已结算的模拟收益</p>}
      {!!data.pending.length && <p>待结算 · {data.pending.join('、')}</p>}
      {!!data.items.length && <p>同名策略合并全部应结账户，按当日总盈亏除以期初总权益排名。</p>}
    </>)}
  </section>
}

function Home({ token, connected, sessions, discuss, refresh }: Props & { refresh: () => void }) {
  const { data, fallback } = useResource<Snapshot>('dashboard', token)
  if (fallback || !data) return fallback
  const records = data.other.length + data.history.filter(row => row.kind === 'record').length
  return <>
    <div className="page-heading"><h1>首页</h1>
      <button className="quiet" onClick={refresh}><RefreshCw />刷新</button>
    </div>
    <div className="dash-grid rankings">
      <StockLeaders token={token} />
      <StrategyLeaders token={token} />
    </div>
    <CalendarView token={token} scope="all" />
    {!!data.warnings.length && <div className="dash-warning" role="alert">
      <CircleAlert /><div>{data.warnings.map(w => <p key={w}>{w}</p>)}</div>
    </div>}
    <details className="dash-history">
      <summary>研究记录</summary>
    <div className="dash-grid">
      <Group name="due" rows={data.due} />
      <Group name="risks" rows={data.risks} />
      <Group name="changes" rows={data.changes} />
      <Group name="history" rows={data.history} />
      <Group name="paper" rows={data.paper} />
      <Group name="other" rows={data.other} />
      <section className="panel" aria-label="我的策略">
        <div className="dash-line dash-head"><h2><Blocks />我的策略</h2><span>{data.strategies.length}</span>
          <a href="#strategies">管理策略<ArrowUpRight /></a>
        </div>
        <small>策略版本 {data.version_count} · 已存记录 {records} · 研究会话 {sessions}</small>
        {data.strategies.slice(0, 5).map(s => <button className="dash-strategy" key={s.id} disabled={!connected}
          title={'讨论 ' + s.name + ' v' + s.version} onClick={() => discuss('strategy', s.id)}>
          <strong>{s.name} · v{s.version}</strong><MessageCircle />讨论
        </button>)}
        {!data.strategies.length && <p className="dash-empty">在策略管理中创建第一个版本。</p>}
      </section>
    </div>
    </details>
  </>
}

export function Dashboard(props: Props) {
  const [revision, change] = useState(0)
  return <div className="dashboard">
    <Home key={props.token + ':' + revision} {...props} refresh={() => change(n => n + 1)} />
  </div>
}
