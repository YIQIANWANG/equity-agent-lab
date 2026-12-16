import { useEffect, useState, type FormEvent } from 'react'
import {
  ArrowDownRight, ArrowUpRight, Blocks, CalendarCheck, ChevronDown, ChevronRight, CircleAlert,
  Clock3, Files, FlaskConical, MessageCircle, RefreshCw, ShieldAlert, Sparkles, WalletCards,
} from 'lucide-react'
import { api, type ModelCatalog, type Usage } from './api'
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
type Fact = Card & { ref: string; section: string }
type Brief = { digest: string; facts: Fact[] }
type Answer = { digest: string; insights: { ref: string; insight: string; question: string }[]; usage: Usage }
type Snapshot = Record<keyof typeof sections, Card[]> & {
  as_of: string; since: string; warnings: string[]; brief: Brief
  strategies: { id: string; name: string; version: number }[]; version_count: number
}
type Props = {
  token: string; sessions: number; connected: boolean; catalog?: ModelCatalog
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
const clock = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium' })
const stamp = (value: string) => clock.format(new Date(value))
const href = (item: Card) => '#' + targets[item.kind] + '/' + encodeURIComponent(item.id)
const label = (item: Card) => (item.synthetic ? '合成样本 · ' : '') + item.label
const factLabel = (f: Fact) => f.section === f.label ? label(f) : f.section + ' · ' + label(f)
const lead = ['due', 'risks', 'changes'] as const

function ReturnValue({ item }: { item: Card }) {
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
        {item.due_on ? <small>复核日 {item.due_on}</small> : <small>{stamp(item.updated).slice(0, 16)}</small>}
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

function Group({ name, rows, since }: { name: keyof typeof sections; rows: Card[]; since?: string }) {
  const [expanded, expand] = useState(false)
  const { title, icon: Icon, empty, path, link } = sections[name]
  return <section className={'panel dash-group ' + name} aria-label={title} id={'dash-' + name} tabIndex={-1}>
    <div className="dash-line dash-head">
      <h2><Icon />{title}</h2><span>{rows.length}</span>
      <a href={'#' + path}>{link}<ArrowUpRight /></a>
    </div>
    {since && <small>按记录时间排列 · {since} 起</small>}
    {name === 'history' && <small>历史回测与策略实验</small>}
    {name === 'paper' && <small>模拟账户的结算进度与累计收益</small>}
    {!rows.length && <p className="dash-empty">{empty}</p>}
    {(expanded ? rows : rows.slice(0, 3)).map(item =>
      <Item key={item.kind + item.id} item={item} due={name === 'due'} />)}
    {rows.length > 3 && <button className="dash-more" aria-expanded={expanded} onClick={() => expand(!expanded)}>
      {expanded ? '收起' : '展开全部'}<ChevronDown />
    </button>}
  </section>
}

function Reading({ token, connected, catalog, brief, busy, pending, visible }: Pick<Props, 'token' | 'connected' | 'catalog'> & {
  brief: Brief; busy: boolean; pending: (value: boolean) => void; visible: boolean
}) {
  const [modelId, choose] = useState(catalog?.defaults.stock ?? '')
  const [authorized, authorize] = useState(false)
  const [answer, show] = useState<Answer>()
  const [error, fail] = useState('')
  const model = !catalog?.disabled && catalog?.models.find(m => m.id === modelId)
  const ready = connected && !!model && !busy && !error && !answer
  useEffect(() => { if (!connected || !visible) authorize(false) }, [connected, visible])

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!ready || !authorized) return
    const form = event.currentTarget
    pending(true)
    authorize(false)
    try {
      const result = await api<Answer>('dashboard/interpret', token, {
        digest: brief.digest, model_id: modelId, request_id: crypto.randomUUID(), authorized,
      })
      if (result.digest !== brief.digest || !result.insights.length ||
          !result.insights.every(row => brief.facts.some(f => f.ref === row.ref))) {
        throw new Error('返回的解读与本次材料不符，请刷新首页后核对。')
      }
      show(result)
      form.scrollIntoView({ block: 'start' })
    } catch (e) {
      fail(e instanceof Error && !(e instanceof TypeError) ? e.message : '连接中断，本次调用可能已计费。请先查看用量。')
    } finally { pending(false) }
  }

  if (!visible) return null
  return <section className="panel dash-reading" aria-label="AI 解读">
    <form onSubmit={send}>
      <div className="dash-line">
        <h2><Sparkles />{answer ? '解读结果' : '发送材料预览'}</h2>
        <label>解读模型<select aria-label="解读模型" value={model ? modelId : ''}
          disabled={busy || !catalog?.models.length || catalog.disabled} onChange={e => {
            authorize(false)
            choose(e.target.value)
            show(undefined)
            fail('')
          }}>
          <option value="" disabled>请选择已配置的模型</option>
          {catalog?.models.map(m => <option value={m.id} key={m.id}>{m.provider} / {m.model}</option>)}
        </select></label>
      </div>
      {answer && <div className="dash-answer" aria-live="polite">
        {answer.insights.map(row => {
          const fact = brief.facts.find(f => f.ref === row.ref)!
          return <article key={row.ref}>
            <a href={href(fact)} aria-label={'核对 ' + row.ref}>{row.ref} · {factLabel(fact)} · {fact.title}<ArrowUpRight /></a>
            <p>{row.insight}</p><small>待核对 · {row.question}</small>
          </article>
        })}
        <small>仅基于以下材料生成，请核对原始记录。离开或刷新首页后清空解读。<a href="#settings">查看用量</a></small>
      </div>}
      <div className="dash-facts">
        {brief.facts.map(f => <article key={f.ref}>
          <div className="dash-line"><b>{f.ref}</b><span>{factLabel(f)}</span><ReturnValue item={f} /></div>
          <strong>{f.title}</strong><p>{f.detail}</p>
          <small>{f.updated}{f.synthetic === false && ' · 无合成标记'}{f.return_pct === null && ' · 未附收益率'}</small>
        </article>)}
      </div>
      {!answer && <>
        <p>仅发送以上 {brief.facts.length} 条材料。{model && <>调用 <b>{model.provider} / {model.model}</b> 一次，可能计费。</>}
          本次解读不调用工具。DSH 专用目录可能保留会话。</p>
        {!model && <p>请选择可用模型，或检查<a href="#settings">模型与服务</a>。</p>}
        <div className="dash-line">
          <label><input type="checkbox" checked={authorized} disabled={!ready}
            onChange={e => authorize(e.target.checked)} />已核对材料并授权本次解读</label>
          <button className="action primary" disabled={!ready || !authorized}>{busy ? '解读中…' : '生成解读'}</button>
        </div>
        {error && <p role="alert" className="problem">{error} <a href="#settings">查看用量</a></p>}
      </>}
    </form>
  </section>
}

function Home({ token, connected, catalog, sessions, discuss, refresh }: Props & { refresh: () => void }) {
  const { data, fallback } = useResource<Snapshot>('dashboard', token)
  const [reading, toggle] = useState(false)
  const [busy, pending] = useState(false)
  if (fallback || !data) return fallback
  const records = data.other.length + data.history.filter(row => row.kind === 'record').length
  const noWork = !lead.some(key => data[key].length) && !data.history.length && !data.paper.length && !records
  return <>
    <div className="page-heading">
      <div><h1>研究概览</h1><small>上海时间 · {stamp(data.as_of)}</small></div>
      <div className="dash-line">
        <button className="quiet" onClick={refresh} disabled={busy}><RefreshCw />刷新</button>
        <button className="action primary" disabled={busy || !data.brief.facts.length}
          aria-expanded={reading} onClick={() => toggle(!reading)}><Sparkles />{reading ? '收起解读' : 'AI 解读'}</button>
      </div>
    </div>
    {!!data.warnings.length && <div className="dash-warning" role="alert">
      <CircleAlert /><div>{data.warnings.map((w, i) => <p key={i}>{w}</p>)}</div>
    </div>}
    <Reading token={token} catalog={catalog} connected={connected} brief={data.brief}
      visible={reading} busy={busy} pending={pending} />
    <div className="dash-priority">
      {lead.map(key => {
        const { title, icon: Icon } = sections[key]
        return <button key={key} onClick={() => document.getElementById('dash-' + key)?.focus()}>
          <span><Icon />{title}</span><strong>{data[key].length}</strong><ArrowDownRight />
        </button>
      })}
    </div>
    {noWork && !data.warnings.length && <section className="panel dash-line dash-intro">
      <div><h2>从一条投资论点开始</h2><p>先追踪股票或归档报告，再把假设和复核日期记入投资论点。</p></div>
      <a href="#watch">股票追踪<ArrowUpRight /></a><a href="#chat">开始对话<ArrowUpRight /></a>
    </section>}
    <div className="dash-grid">
      <Group name="due" rows={data.due} />
      <Group name="risks" rows={data.risks} />
      <Group name="changes" rows={data.changes} since={data.since} />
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
  </>
}

export function Dashboard(props: Props) {
  const [revision, change] = useState(0)
  return <div className="dashboard">
    <Home key={revision} {...props} refresh={() => change(n => n + 1)} />
  </div>
}
