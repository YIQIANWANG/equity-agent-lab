import { useEffect, useRef, useState, type FormEvent } from 'react'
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
type Source = Pick<Fact, 'ref' | 'id' | 'kind' | 'title' | 'label' | 'section' | 'updated' | 'synthetic'>
type ReadingRecord = {
  id: string; updated: string; digest: string; model: string; provider: string; model_id: string
  insights: { ref: string; insight: string; question: string }[]; sources: Source[]
}
type Answer = { digest: string; insights: ReadingRecord['insights']; reading: ReadingRecord; usage: Usage }
type Snapshot = Record<keyof typeof sections, Card[]> & {
  as_of: string; since: string; warnings: string[]; brief: Brief; readings: ReadingRecord[]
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
const href = (item: Pick<Card, 'kind' | 'id'>) => '#' + targets[item.kind] + '/' + encodeURIComponent(item.id)
const label = (item: Pick<Card, 'label' | 'synthetic'>) => (item.synthetic ? '合成样本 · ' : '') + item.label
const factLabel = (f: Source) => f.section === f.label ? label(f) : f.section + ' · ' + label(f)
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

// A ref such as S1 is local to a particular preview. Never resolve it against a different snapshot.
function matches(record: ReadingRecord, brief: Brief) {
  return record.digest === brief.digest && record.sources.length === brief.facts.length &&
    record.sources.every((s, i) => {
      const fact = brief.facts[i]
      return s.ref === fact.ref && s.kind === fact.kind && s.id === fact.id && s.updated === fact.updated &&
        s.label === fact.label && s.section === fact.section && s.title === fact.title && s.synthetic === fact.synthetic
    })
}

function FactList({ facts }: { facts: Fact[] }) {
  return <div className="dash-facts">
    {facts.map(f => <article key={f.ref}>
      <div className="dash-line"><b>{f.ref}</b><span>{factLabel(f)}</span><ReturnValue item={f} /></div>
      <strong>{f.title}</strong><p>{f.detail}</p>
      <small>{f.updated}{f.synthetic === false && ' · 无合成标记'}{f.return_pct === null && ' · 未附收益率'}</small>
    </article>)}
  </div>
}

function SavedReading({ record, brief, history }: { record: ReadingRecord; brief: Brief; history: boolean }) {
  const same = matches(record, brief)
  return <>
    <div className="dash-line">
      <small>已保存 · {stamp(record.updated)}（上海时间） · {record.provider} / {record.model}</small>
      <a href="#settings">查看用量</a>
    </div>
    {!same && <p role="status" className="dash-changed">首页材料已变化。以下是当时的解读，引用沿用生成时的来源。原记录可能已有更新。</p>}
    <div className="dash-answer" aria-live="polite">
      {record.insights.map(row => {
        const source = record.sources.find(item => item.ref === row.ref)
        return <article key={row.ref}>
          {source ? <a href={href(source)} aria-label={'核对 ' + row.ref}>
            {row.ref} · {factLabel(source)} · {source.title}<ArrowUpRight /></a>
            : <small>{row.ref} · 缺少当时的来源定位</small>}
          <p>{row.insight}</p><small>待核对 · {row.question}</small>
        </article>
      })}
    </div>
    {history ? <details className="dash-sources">
      <summary>生成时的来源 · {record.sources.length} 条</summary>
      {record.sources.map(s => <div key={s.ref}>
        <a href={href(s)}>{s.ref} · {factLabel(s)} · {s.title}<ArrowUpRight /></a>
        <small>{stamp(s.updated)}（上海时间）{s.synthetic === false && ' · 无合成标记'}</small>
      </div>)}
    </details> : same && <details className="dash-sources">
      <summary>查看解读材料 · {brief.facts.length} 条</summary>
      <FactList facts={brief.facts} />
    </details>}
  </>
}

type View = 'closed' | 'current' | 'preview' | 'history'

function Reading({ token, connected, catalog, data, refresh }: Pick<Props, 'token' | 'connected' | 'catalog'> & {
  data: Snapshot; refresh: () => void
}) {
  const { brief } = data
  const [records, update] = useState<ReadingRecord[]>(data.readings ?? [])
  const current = records.find(row => matches(row, brief))
  const [view, setView] = useState<View>(current ? 'current' : 'closed')
  const [historyId, select] = useState(records[0]?.id)
  const [modelId, choose] = useState(catalog?.defaults.stock ?? '')
  const [authorized, authorize] = useState(false)
  const [busy, pending] = useState(false)
  const [error, fail] = useState('')
  const submitted = useRef(false)
  const history = view === 'history'
  const visible = view !== 'closed'
  const answer = history ? records.find(row => row.id === historyId) : current
  const model = !catalog?.disabled && catalog?.models.find(m => m.id === modelId)
  const ready = view === 'preview' && connected && !!model && !busy && !error
  useEffect(() => { if (!connected) authorize(false) }, [connected])

  function open(next: View) {
    authorize(false)
    setView(next)
  }
  function showCurrent() {
    open(current ? 'current' : brief.facts.length ? 'preview' : 'closed')
  }
  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!ready || !authorized || submitted.current) return
    const form = event.currentTarget
    submitted.current = true
    pending(true)
    authorize(false)
    try {
      const result = await api<Answer>('dashboard/interpret', token, {
        digest: brief.digest, model_id: modelId, request_id: crypto.randomUUID(), authorized,
      })
      const saved = result.reading
      if (!saved || result.digest !== brief.digest || !matches(saved, brief) || saved.model_id !== modelId ||
          !saved.insights.length || !saved.insights.every(row => saved.sources.some(s => s.ref === row.ref))) {
        throw new Error('返回的解读与本次材料或模型不符，请刷新首页后核对。')
      }
      update(rows => [saved, ...rows.filter(row => row.id !== saved.id)].slice(0, 20))
      select(saved.id)
      open('current')
      form.scrollIntoView({ block: 'start' })
    } catch (e) {
      fail(e instanceof Error && !(e instanceof TypeError) ? e.message : '连接中断，本次调用可能已计费。')
    } finally {
      submitted.current = false
      pending(false)
    }
  }

  return <>
    <div className="page-heading">
      <div><h1>研究概览</h1><small>上海时间 · {stamp(data.as_of)}</small></div>
      <div className="dash-line">
        <button className="quiet" onClick={refresh} disabled={busy}><RefreshCw />刷新</button>
        {!!records.length && <button className="quiet" disabled={busy} onClick={() => history ? showCurrent() : open('history')}>
          {history ? '返回当前材料' : '历史解读'}</button>}
        <button className="action primary" disabled={busy || (!visible && !brief.facts.length)}
          aria-expanded={visible} onClick={() => visible ? open('closed') : showCurrent()}>
          <Sparkles />{visible ? '收起解读' : 'AI 解读'}</button>
      </div>
    </div>
    {!!data.warnings.length && <div className="dash-warning" role="alert">
      <CircleAlert /><div>{data.warnings.map((w, i) => <p key={i}>{w}</p>)}</div>
    </div>}
    {visible && <section className="panel dash-reading" aria-label="AI 解读">
      <form onSubmit={send}>
        {view === 'preview' ? <>
          <div className="dash-line">
            <h2><Sparkles />发送材料预览</h2>
            {current && <button type="button" className="quiet" disabled={busy} onClick={showCurrent}>返回解读</button>}
            <label>解读模型<select aria-label="解读模型" value={model ? modelId : ''}
              disabled={busy || !catalog?.models.length || catalog.disabled} onChange={e => {
                authorize(false)
                choose(e.target.value)
              }}>
              <option value="" disabled>请选择已配置的模型</option>
              {catalog?.models.map(m => <option value={m.id} key={m.id}>{m.provider} / {m.model}</option>)}
            </select></label>
          </div>
          <FactList facts={brief.facts} />
          <p>仅发送以上 {brief.facts.length} 条材料。{model && <>调用 <b>{model.provider} / {model.model}</b> 一次，可能计费。</>}
            本次解读不调用工具。成功后解读与来源定位保存在本机，DSH 专用目录可能保留会话。</p>
          {!model && <p>请选择可用模型，或检查<a href="#settings">模型与服务</a>。</p>}
          <div className="dash-line">
            <label><input type="checkbox" checked={authorized} disabled={!ready}
              onChange={e => authorize(e.target.checked)} />已核对材料并授权本次解读</label>
            <button className="action primary" disabled={!ready || !authorized}>{busy ? '解读中…' : '生成解读'}</button>
          </div>
          {error && <p role="alert" className="problem">{error} 请刷新首页核对已保存的解读和<a href="#settings">用量</a>。系统不会自动重发。</p>}
        </> : answer && <>
          <div className="dash-line">
            <h2><Sparkles />{history ? '历史解读' : '解读结果'}</h2>
            {history ? <label>选择记录<select aria-label="历史解读记录" value={historyId}
              onChange={e => select(e.target.value)}>
              {records.map(row => <option key={row.id} value={row.id}>
                {stamp(row.updated)} · {row.model} · {matches(row, brief) ? '同批材料' : '历史材料'}
              </option>)}
            </select></label> : <button type="button" className="quiet" onClick={() => open('preview')}>重新生成</button>}
          </div>
          <SavedReading key={answer.id} record={answer} brief={brief} history={history} />
        </>}
      </form>
    </section>}
  </>
}

function Home({ token, connected, catalog, sessions, discuss, refresh }: Props & { refresh: () => void }) {
  const { data, fallback } = useResource<Snapshot>('dashboard', token)
  if (fallback || !data) return fallback
  const records = data.other.length + data.history.filter(row => row.kind === 'record').length
  const noWork = !lead.some(key => data[key].length) && !data.history.length && !data.paper.length && !records
  return <>
    <Reading token={token} catalog={catalog} connected={connected} data={data} refresh={refresh} />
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
    <Home key={props.token + ':' + revision} {...props} refresh={() => change(n => n + 1)} />
  </div>
}
