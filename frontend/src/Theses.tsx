import { useEffect, useState, type FormEvent } from 'react'
import {
  ArrowUpRight, BookOpen, CalendarClock, CalendarDays, History, MessageCircle,
  Network, Pencil, Plus, Trash2, Users,
} from 'lucide-react'
import { api } from './api'
import { DeleteResearch } from './DeleteResearch'
import { Viewpoints, type ReportSource } from './Viewpoints'
import './theses.css'

type Origin = { kind: 'watch' | 'report'; id: string; version: number; label: string }
type Evidence = { text: string; source: string; date: string }
type Position = { title: string; hypothesis: string; invalid_if: string; origin: Origin }
type Draft = Position & { today: string; suggestions: Evidence[] }
export type Thesis = Position & {
  id: string; series_id: string; version: number; updated: string; review_on: string
  support: Evidence[]; opposition: Evidence[]; context?: Evidence[]
  support_gap: string; opposition_gap: string; support_note?: string; opposition_note?: string
}
type Collection = { today: string; as_of: string; items: Thesis[] }
type Retrospectives = { items: { id: string; thesis_id: string }[] }
type Props = { token: string; route: string; discuss: (kind: string, id: string) => void }
export const sides = ['support', 'opposition', 'context'] as const
type Side = typeof sides[number]
const names = { support: '支持', opposition: '反对', context: '背景' }
const stamp = (time: string) => new Date(time).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
const sourceName = (origin: Origin) =>
  (origin.kind === 'watch' ? '股票追踪' : '研究报告') + ' · ' + origin.label + ' · v' + origin.version
const sourcePage = (origin: Origin) => origin.kind === 'watch'
  ? 'watch/' + origin.id + '/' + origin.version : 'reports/' + origin.id
const message = (e: unknown) => e instanceof Error && !(e instanceof TypeError)
  ? e.message : '连接中断，请检查已保存的论点后重试。'

function EvidenceFields({ side, rows, previous, today, change }: {
  side: Side; rows: Evidence[]; previous: Thesis | null; today: string; change: (rows: Evidence[]) => void
}) {
  const name = names[side]
  function update(i: number, fields: Partial<Evidence>) {
    change(rows.map((row, index) => i === index ? { ...row, ...fields } : row))
  }
  return <section className={'panel thesis-evidence ' + side}>
    <h2>{name}证据 <small>{rows.length} / 12</small></h2>
    {side === 'context' ? <p className="thesis-meta">背景证据提供核对所需的事实，不标注支持或反对。</p>
      : <label>{side === 'support' ? '支持' : '反方'}待核观点<textarea rows={2} name={side + '_note'}
        maxLength={300} defaultValue={previous?.[`${side}_note`] ?? ''} placeholder="选填。与证据分开记录。" /></label>}
    {rows.map((row, i) => <div key={i} className="thesis-entry">
      <div className="thesis-bar">
        <span>证据 {i + 1}</span>
        <button type="button" className="icon" aria-label={'移除' + name + '证据 ' + (i + 1)}
          onClick={() => change(rows.filter((_, index) => index !== i))}><Trash2 /></button>
      </div>
      <textarea rows={2} aria-label={name + '证据 ' + (i + 1)} value={row.text} required maxLength={500}
        placeholder="简述事实及其对假设的影响" onChange={e => update(i, {text: e.target.value})} />
      <div className="thesis-pair">
        <label>来源定位<input required maxLength={300} value={row.source} aria-label={name + '来源 ' + (i + 1)}
          placeholder="如年报第 42 页" onChange={e => update(i, {source: e.target.value})} /></label>
        <label>可得日<input type="date" required max={today} value={row.date} aria-label={name + '可得日 ' + (i + 1)}
          onChange={e => update(i, {date: e.target.value})} /></label>
      </div>
    </div>)}
    {side !== 'context' && <label hidden={rows.length > 0}>{name}证据缺口<textarea rows={2} name={side + '_gap'} required maxLength={300}
      aria-label={name + '证据缺口'} disabled={rows.length > 0} defaultValue={previous?.[`${side}_gap`] ?? ''}
      placeholder="暂无证据时，说明还需要核实什么。" /></label>}
    <button type="button" className="quiet" disabled={rows.length >= 12}
      onClick={() => change([...rows, { text: '', source: '', date: '' }])}><Plus />添加{name}证据</button>
  </section>
}

function Editor({ token, today, initial, cancel }: {
  token: string; today: string; initial: Draft | Thesis; cancel: () => void
}) {
  const previous = 'id' in initial ? initial : null
  const suggestions = 'suggestions' in initial ? initial.suggestions : []
  const [request] = useState(() => crypto.randomUUID())
  const [evidence, setEvidence] = useState({
    support: previous?.support ?? [], opposition: previous?.opposition ?? [], context: previous?.context ?? [],
  })
  const [authorized, confirm] = useState(false)
  const [error, fail] = useState('')
  const [busy, setBusy] = useState(false)
  function reset() {
    confirm(false)
    fail('')
  }
  function change(side: Side, rows: Evidence[]) {
    reset()
    setEvidence({ ...evidence, [side]: rows })
  }

  async function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (busy || !authorized) return
    const fields = new FormData(e.currentTarget)
    const field = (key: string) => String(fields.get(key) ?? '').trim()
    const title = field('title'), hypothesis = field('hypothesis'), invalid_if = field('invalid_if')
    reset()
    if (!title || !hypothesis || !invalid_if) return fail('请填写论点标题、核心假设和失效条件。')
    for (const side of sides) {
      if (side !== 'context' && !evidence[side].length && !field(side + '_gap')) return fail('请说明' + names[side] + '证据缺口。')
      if (evidence[side].some(row => !row.text.trim() || !row.source.trim())) {
        return fail('请补充' + names[side] + '证据的内容和来源定位。')
      }
    }
    const { kind, id, version } = initial.origin
    const form = e.currentTarget
    setBusy(true)
    try {
      const saved = await api<Thesis>('theses', token, {
        request_id: request, previous_id: previous?.id ?? null, origin: { kind, id, version },
        title, hypothesis, invalid_if, review_on: field('review_on'), ...evidence,
        support_note: field('support_note'), opposition_note: field('opposition_note'),
        support_gap: field('support_gap'), opposition_gap: field('opposition_gap'), authorized,
      })
      if (form.isConnected) location.hash = 'theses/' + saved.id
    } catch (problem) {
      fail(message(problem))
    } finally { setBusy(false) }
  }

  return <form onSubmit={save} autoComplete="off">
    <div className="page-heading"><h1>{previous ? '修订投资论点' : '提炼投资论点'}</h1>
      <button type="button" className="quiet" disabled={busy} onClick={cancel}>取消</button>
    </div>
    <fieldset className="thesis-form" disabled={busy} onChange={e => {
      if (!(e.target instanceof HTMLInputElement && e.target.name === 'authorized')) reset()
    }}>
      <section className="panel thesis-position">
        <p className="thesis-meta">{sourceName(initial.origin)}{previous && '　基于论点 v' + previous.version + ' 修订'}</p>
        <label>论点标题<input name="title" defaultValue={initial.title} maxLength={100} required /></label>
        <label>核心假设<textarea name="hypothesis" aria-label="核心假设" rows={3} defaultValue={initial.hypothesis} maxLength={1000}
          required placeholder="明确可验证的判断、期限和观察指标" /></label>
        <div className="thesis-pair">
          <label>失效条件<textarea name="invalid_if" aria-label="失效条件" rows={2} required maxLength={500}
            defaultValue={initial.invalid_if} placeholder="什么变化会推翻这项判断？" /></label>
          <label>复核日期<input name="review_on" type="date" required min={today}
            defaultValue={previous && previous.review_on >= today ? previous.review_on : ''} /></label>
        </div>
      </section>
      {!previous && <section className="panel thesis-material">
        <h2>来源线索 <small>{suggestions.length}</small></h2>
        <p className="thesis-meta">请核对原件和公开可得日。事件日期可能早于披露日。过长的材料请自行提炼摘要。</p>
        {suggestions.map((row, index) => {
          const added = sides.some(side => evidence[side].some(entry =>
            entry.text === row.text && entry.source === row.source && entry.date === row.date))
          return <div className="thesis-suggestion" key={index}>
            <div><p>{row.text}</p><small>{row.date} · {row.source}</small></div>
            <div className="thesis-bar">{sides.map(side => <button type="button" className="quiet"
              key={side} disabled={added || evidence[side].length >= 12}
              onClick={() => change(side, [...evidence[side], row])}>列为{names[side]}</button>)}</div>
          </div>
        })}
      </section>}
      <div className="thesis-panes">{sides.map(side => <EvidenceFields key={side} side={side} today={today}
        rows={evidence[side]} previous={previous}
        change={rows => change(side, rows)} />)}</div>
      <div className="panel thesis-submit">
        <div>
          <label><input type="checkbox" required name="authorized" checked={authorized}
            onChange={e => confirm(e.target.checked)} />已核对假设、证据与复核计划</label>
          <p className="thesis-meta">仅保存研究摘要和出处，请勿填入行情序列、公告全文或凭据。确认后将保留此版本。</p>
        </div>
        <button className="action primary" disabled={!authorized || busy}>
          {busy ? '保存中…' : previous ? '保存新版本' : '保存论点'}
        </button>
        {error && <p className="problem" role="alert">{error}</p>}
      </div>
    </fieldset>
  </form>
}

function reviewStatus(due: string, asOf: string) {
  return due < asOf ? '复核逾期' : due === asOf ? '当日复核' : '计划复核'
}

function Review({ due, asOf, completed, history }: {
  due: string; asOf: string; completed?: string; history: boolean
}) {
  if (history) return <span>复核日期 · {due}</span>
  if (completed) return <span>已复盘 · {due}</span>
  return <span className={due <= asOf ? 'thesis-due' : ''}>
    {reviewStatus(due, asOf)} · {due}
  </span>
}

function Detail({ token, item, versions, asOf, history, choose, edit, discuss, completed }: {
  token: string; item: Thesis; versions: Thesis[]; asOf: string; history: boolean; completed?: string
  choose: (item: Thesis) => void; edit: () => void; discuss: Props['discuss']
}) {
  const latest = versions[0].id === item.id
  return <article className="thesis-detail">
    <section className="panel">
      <div className="thesis-bar">
        <h2>{item.title}</h2>
        <select aria-label="论点版本" value={item.id} onChange={e => choose(versions[e.target.selectedIndex])}>
          {versions.map(row => <option key={row.id} value={row.id}>v{row.version} · {stamp(row.updated)}</option>)}
        </select>
      </div>
      <div className="thesis-origin">
        {history ? sourceName(item.origin) : <a href={'#' + sourcePage(item.origin)}>
          <span>{sourceName(item.origin)}</span><ArrowUpRight /></a>}
      </div>
      <h3>核心假设</h3><p className="thesis-statement">{item.hypothesis}</p>
      <div className="thesis-trigger">
        <h3>失效条件</h3><p>{item.invalid_if}</p>
      </div>
      <div className="thesis-bar thesis-next">
        <div><CalendarClock />{latest ? <Review due={item.review_on} asOf={asOf} completed={completed} history={history} />
          : 'v' + item.version + ' 记录的复核日 · ' + item.review_on}</div>
        {!history && <>
          {latest && <DeleteResearch token={token} kind="thesis" id={item.id} title={item.title}
            stamp={item.updated} onDeleted={() => {
              if (location.hash === '#theses/' + item.id) location.hash = 'theses'
            }} />}
          {latest && <button className="quiet" onClick={edit}><Pencil />修订论点</button>}
          <button className="quiet" onClick={() => { location.hash = 'reviews/new/' + item.id }}>
            <Users />发起评审
          </button>
          {completed ? <button className="quiet" onClick={() => {
            location.hash = 'retrospectives/' + completed
          }}><History />查看复盘</button> : item.review_on <= asOf && <button className="quiet" onClick={() => {
            location.hash = 'retrospectives/new/' + item.id
          }}><History />到期复盘</button>}
          <button className="quiet" onClick={() => { location.hash = 'events/' + item.id }}>
            <CalendarDays />跟踪事件
          </button>
          <button className="quiet" onClick={() => { location.hash = 'chains/new/' + item.id }}>
            <Network />新建产业链
          </button>
          <button className="action primary" onClick={() => discuss('thesis', item.id)}>
            <MessageCircle />讨论此版本
          </button>
        </>}
      </div>
    </section>
    <div className="thesis-panes">{sides.map(side => {
      const rows = item[side] ?? []
      if (side === 'context' && !rows.length) return null
      const note = side !== 'context' && item[`${side}_note`]
      return <section className={'panel thesis-evidence ' + side} key={side}>
        <h2>{names[side]}证据 <small>{rows.length}</small></h2>
        {note && <><h3>待核观点</h3><p>{note}</p></>}
        {rows.length ? rows.map((row, i) => <div className="thesis-fact" key={i}>
          <p>{row.text}</p><small>可得日 {row.date} · {row.source}</small>
        </div>) : <><h3>证据缺口</h3><p>{side === 'support' ? item.support_gap : item.opposition_gap}</p></>}
      </section>
    })}</div>
  </article>
}

export function Theses({ token, route, discuss }: Props) {
  const draft = route.match(/^theses\/new\/(watch|report)\/([a-f0-9]{64})\/([1-9]\d*)$/)
  const target = route.match(/^theses\/([a-f0-9]{64})$/)?.[1]
  const [cutoff, setCutoff] = useState('')
  const [selection, select] = useState('')
  const [series, setSeries] = useState('')
  const [editing, edit] = useState<Thesis>()
  const [attempt, retry] = useState(0)
  const [data, setData] = useState<Collection | Draft>()
  const [sources, setSources] = useState<ReportSource[]>([])
  const [completed, setCompleted] = useState(new Map<string, string>())
  const [error, fail] = useState('')
  const [today, setToday] = useState('')
  const path = draft ? 'theses/draft/' + draft[1] + '/' + draft[2] + '?version=' + draft[3]
    : 'theses' + (cutoff ? '?as_of=' + encodeURIComponent(cutoff) : '')

  useEffect(() => {
    let stale = false
    fail('')
    Promise.all([
      api<Collection | Draft>(path, token),
      route === 'theses' && !cutoff ? api<ReportSource[]>('viewpoints/sources', token) : [],
      !draft && !cutoff ? api<Retrospectives>('retrospectives', token) : { items: [] },
    ]).then(([result, documents, retrospectives]) => {
      if (stale) return
      if ('items' in result && result.as_of !== (cutoff || result.today)) {
        throw new Error('回看日期不一致，请重新读取。')
      }
      setToday(result.today)
      setSources(documents)
      setCompleted(new Map(retrospectives.items.map(item => [item.thesis_id, item.id])))
      setData(result)
    }).catch(e => { if (!stale) fail(message(e)) })
    return () => { stale = true }
  }, [route, path, cutoff, token, attempt])

  const history = !!cutoff
  const rows = data && 'items' in data ? data.items : []
  const latest = new Map<string, Thesis>()
  for (const row of rows) {
    if (row.version > (latest.get(row.series_id)?.version ?? 0)) latest.set(row.series_id, row)
  }
  const list = [...latest.values()].sort((a, b) => a.review_on.localeCompare(b.review_on))
  const id = history ? selection : target
  const item = id ? rows.find(row => row.id === id) : series ? latest.get(series) : list[0]
  const versions = rows.filter(row => row.series_id === item?.series_id).sort((a, b) => b.version - a.version)
  function choose(next: Thesis) {
    if (history) select(next.id)
    else location.hash = 'theses/' + next.id
  }
  function changeDate(date: string) {
    if (date === cutoff) return
    setSeries(item?.series_id ?? series)
    select('')
    setData(undefined)
    fail('')
    setCutoff(date)
  }

  if (!draft && !target && route !== 'theses') return <p role="alert">论点地址无效。</p>
  const initial = data && 'suggestions' in data ? data : editing
  if (initial && data) {
    return <div className="theses"><Editor token={token} today={data.today} initial={initial}
      cancel={() => { if (draft) location.hash = sourcePage(initial.origin); else edit(undefined) }} /></div>
  }

  return <div className="theses">
    <div className="page-heading">
      <h1>论点分析</h1>
      {target && <div className="thesis-bar">
        <a className="thesis-back" href="#theses">返回论点列表</a>
        <label className="thesis-date"><History />回看日期
          <input type="date" aria-label="回看日期" value={cutoff} max={today}
            onChange={e => changeDate(e.target.value)} /></label>
        {history && <button className="quiet" onClick={() => changeDate('')}>回到今天</button>}
      </div>}
    </div>
    {history && <p className="thesis-asof">历史回看 · 上海时间 {cutoff}　只读显示当日及之前已保存的版本。</p>}
    {error ? <p role="alert" className="problem">{error}
      <button onClick={() => retry(n => n + 1)}>重新读取</button></p>
      : !data || !('items' in data) ? <p role="status">正在读取论点…</p>
      : route === 'theses' ? <Viewpoints token={token} index={{
        sources, refresh: () => retry(n => n + 1),
        theses: list.map(row => ({ ...row, status: completed.has(row.id) ? '已复盘' : reviewStatus(row.review_on, data.as_of) })),
      }} />
      : !list.length && !id ? history && <div className="panel empty-block">
        <BookOpen /><strong>当日尚无已保存的论点</strong>
      </div> : <div className="thesis-grid">
        <nav aria-label="论点列表" className="panel thesis-index">
          <h2>手动论点 · {list.length}</h2>
          {list.map(row => <button key={row.id} aria-pressed={row.series_id === item?.series_id} onClick={() => choose(row)}>
            <strong>{row.title}</strong>
            <small><Review due={row.review_on} asOf={data.as_of} completed={completed.get(row.id)} history={history} /></small>
          </button>)}
        </nav>
        {item ? <Detail token={token} item={item} completed={completed.get(item.id)} versions={versions} asOf={data.as_of} history={history} choose={choose}
          edit={() => edit(item)} discuss={discuss} />
          : <p role="alert">{history ? '该论点在回看日期尚无可见版本。可从列表选择其他论点。' : '找不到此论点版本，请核对编号。'}</p>}
      </div>}
  </div>
}
