import { useEffect, useState, type FormEvent } from 'react'
import {
  ArrowUpRight, CalendarDays, FileText, History, MessageCircle, Plus,
} from 'lucide-react'
import { api } from './api'
import { DeleteResearch } from './DeleteResearch'
import { useResource } from './useResource'
import { CalendarPanel } from './CalendarView'
import './events.css'

type Thesis = {
  id: string; series_id: string; version: number; title: string; hypothesis: string
  invalid_if: string; review_on: string; updated: string; reminder_deleted?: boolean; retrospective_id: string | null
}
type Entry = {
  id: string; thesis_id: string; kind: keyof typeof labels; date: string
  text: string; source: string; catalyst_id: string | null; updated: string
}
type Report = { id: string; thesis_id: string; version: number; updated: string; event_ids: string[] }
type Calendar = { today: string; as_of: string; theses: Thesis[]; items: Entry[]; reports: Report[] }
type Props = { token: string; route: string; discuss: (kind: string, id: string) => void }
const labels = { catalyst: '催化剂计划', support: '支持证据', opposition: '反证', neutral: '无方向或取消' }
const title = (t: Thesis) => t.title + ' · v' + t.version + ' · ' + t.id.slice(0, 6)
const stamp = (time: string) => new Date(time).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
const message = (e: unknown) => e instanceof Error && !(e instanceof TypeError)
  ? e.message : '连接中断，请刷新并核对保存状态。'
const byDate = (a: {date: string}, b: {date: string}) => a.date.localeCompare(b.date)

function EntryText({ item, plan }: { item: Entry; plan?: Entry }) {
  return <>
    <p>{item.text}</p>
    <small>{item.source} · 记录于 {stamp(item.updated)}</small>
    {plan && <small className="event-reference">对应计划 · {plan.date}　{plan.text}（{plan.source}）</small>}
  </>
}

function Editor({ data, token, target, plan, cancel, saved }: {
  data: Calendar; token: string; target?: Thesis; plan?: Entry
  cancel: () => void; saved: (notice: string, date: string) => void
}) {
  const [id, select] = useState(target?.id ?? '')
  const thesis = data.theses.find(t => t.id === id)
  const [kind, setKind] = useState<Entry['kind']>(plan ? 'support' : 'catalyst')
  const [authorized, confirm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')
  const planned = kind === 'catalyst'

  async function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (!thesis || busy || !authorized) return
    const fields = new FormData(e.currentTarget)
    const text = String(fields.get('text')).trim(), source = String(fields.get('source')).trim()
    confirm(false)
    if (!text || !source) return fail('请填写事件摘要和来源定位。')
    setBusy(true)
    try {
      const result = await api<{created: boolean; item: Entry}>('events', token, {
        thesis_id: thesis.id, kind, date: fields.get('date'), text, source, catalyst_id: plan?.id ?? null, authorized,
      })
      saved(result.created ? '事件已保存。' : '已记录相同事件，沿用原来源 · ' + result.item.source, result.item.date)
    } catch (problem) { fail(message(problem)) }
    finally { setBusy(false) }
  }

  return <form autoComplete="off" onSubmit={save}>
    <div className="page-heading">
      <h1>{plan ? '核对计划' : '记录事件'}</h1>
      <button type="button" className="quiet" disabled={busy} onClick={cancel}>取消</button>
    </div>
    <fieldset className="panel event-stack" disabled={busy} onChange={e => {
      if (!(e.target instanceof HTMLInputElement && e.target.name === 'authorized')) confirm(false)
      fail('')
    }}>
      {target ? <h2>{title(target)}</h2> :
        <label>关联论点<select required value={id} onChange={e => select(e.target.value)} aria-label="关联论点">
          <option value="">选择一版论点</option>
          {data.theses.map(t => <option key={t.id} value={t.id}>{title(t)}</option>)}
        </select></label>}
      {thesis && <p>{thesis.hypothesis}</p>}
      {plan && <div className="event-note">计划日 {plan.date}<EntryText item={plan} /></div>}
      <div className="event-pair">
        <label>事件类型<select aria-label="事件类型" value={kind}
          onChange={e => setKind(e.target.value as Entry['kind'])}>
          {Object.entries(labels).map(([key, label]) =>
            key === (plan ? 'catalyst' : 'neutral') ? null : <option key={key} value={key}>{label}</option>)}
        </select></label>
        <label>{planned ? '计划日' : '证据可得日'}<input required type="date" key={planned ? 'plan' : 'fact'} name="date"
          min={planned ? data.today : undefined} max={planned ? undefined : data.today} /></label>
      </div>
      <label>事件摘要<textarea required name="text" rows={3} maxLength={500}
        placeholder={planned ? '写下预期发生的事项及需要验证的指标' : '简述已披露的事实和对假设的影响'} /></label>
      <label>来源定位<input required name="source" maxLength={300} placeholder="如公告编号或报告名称及页码" /></label>
      <small>{plan ? '保存结果后，这项计划将标为已核对。' : planned ? '计划到期后仍需核对结果。' :
        '若这条证据是某项计划的结果，请返回日历点击「核对计划」。'}只填摘要，不要粘贴原文、行情序列或凭据。</small>
      <div className="event-bar">
        <label className="event-check"><input name="authorized" type="checkbox" checked={authorized}
          onChange={e => confirm(e.target.checked)} />已核对事件及来源</label>
        <button className="action primary" disabled={busy || !authorized || !thesis}>保存事件</button>
      </div>
      {error && <p className="problem" role="alert">{error}</p>}
    </fieldset>
  </form>
}

function Brief({ token, thesis, items, plans, report, cancel, discuss, retired }: {
  retired?: boolean
  token: string; thesis: Thesis; items: Entry[]; plans: Map<string, Entry>; report?: Pick<Report, 'id' | 'version' | 'updated'>
  cancel?: () => void; discuss: Props['discuss']
}) {
  const [authorized, confirm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')
  async function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const form = e.currentTarget
    if (!authorized || busy || report) return
    setBusy(true)
    confirm(false)
    fail('')
    try {
      const ids = new Set(items.map(item => item.id))
      const prior = items.flatMap(({ catalyst_id: id }) => id && plans.has(id) && !ids.has(id) ? [id] : [])
      const result = await api<{report: Report | null}>('events/reports', token,
        {thesis_id: thesis.id, event_ids: [...ids], prior_plan_ids: [...new Set(prior)], authorized})
      if (!form.isConnected) return
      if (result.report) location.hash = 'events/brief/' + result.report.id
      else fail('暂无新的事件，请刷新日历。')
    } catch (problem) { fail(message(problem)) }
    finally { setBusy(false) }
  }

  return <>
    <div className="page-heading">
      <h1>{report ? '事件简报 · 第 ' + report.version + ' 期' : '预览简报'}</h1>
      {report ? <a href={retired ? '#events' : '#events/' + thesis.id}>返回事件日历</a>
        : <button className="quiet" disabled={busy} onClick={cancel}>取消</button>}
    </div>
    <section className="panel event-stack">
      <div className="event-bar"><h2>{title(thesis)}</h2>
        {retired ? <small>原论点已删除</small> : <a href={'#theses/' + thesis.id}>查看论点<ArrowUpRight /></a>}
      </div>
      <p>{thesis.hypothesis}</p>
      <small>失效条件 · {thesis.invalid_if}　复核日 · {thesis.review_on}</small>
      <div className="event-note">{report ? stamp(report.updated) + ' 生成' : '仅汇总此版论点尚未收录的事件'} · 本期新增 {items.length} 条</div>
      {items.map(item => <article key={item.id}>
        <div className="event-bar">
          <span className={'event-tag ' + item.kind}>{labels[item.kind]}</span>
          {item.kind === 'catalyst' ? '计划日' : '可得日'} {item.date}
        </div>
        <EntryText item={item} plan={plans.get(item.catalyst_id ?? '')} />
      </article>)}
      {report ? <div className="event-bar">
        <button className="action primary" onClick={() => discuss('brief', report.id)}>
          <MessageCircle />讨论简报
        </button>
      </div> : <form className="event-bar" onSubmit={save}>
        <label className="event-check"><input type="checkbox" checked={authorized} disabled={busy}
          onChange={e => confirm(e.target.checked)} />已核对本期新增内容</label>
        <button className="action primary" disabled={!authorized || busy}>生成简报</button>
      </form>}
      {error && <p className="problem" role="alert">{error}</p>}
    </section>
  </>
}

type Row = { date: string; thesis: Thesis; item?: Entry; due: boolean }

function Agenda({ token, removed, data, target, readOnly, savedDate, inspect, preview }: {
  savedDate?: string
  token: string; removed: () => void; data: Calendar; target?: Thesis; readOnly: boolean; inspect: (item: Entry) => void; preview: () => void
}) {
  const scope = data.theses.filter(t => !target || target.id === t.id)
  const indices = new Map(scope.map(t => [t.id, t]))
  const latest = new Map<string, Thesis>()
  for (const t of data.theses) {
    if (t.version > (latest.get(t.series_id)?.version ?? 0)) latest.set(t.series_id, t)
  }
  const covered = new Set(data.reports.flatMap(r => r.event_ids))
  const reports = data.reports.filter(r => r.thesis_id === target?.id).sort((a, b) => b.version - a.version)
  const plans = new Map<string, Entry>(), resolved = new Map<string, Entry>()
  for (const item of data.items) {
    if (item.kind === 'catalyst') plans.set(item.id, item)
    if (item.catalyst_id) resolved.set(item.catalyst_id, item)
  }
  const rows: Row[] = []
  for (const thesis of scope) {
    if (!thesis.reminder_deleted && (latest.get(thesis.series_id) === thesis || (target && thesis.retrospective_id))) {
      rows.push({thesis, date: thesis.review_on, due: !thesis.retrospective_id && thesis.review_on <= data.as_of})
    }
  }
  for (const item of data.items) {
    const thesis = indices.get(item.thesis_id)
    if (thesis) rows.push({thesis, item, date: item.date,
      due: item.kind === 'catalyst' && !resolved.has(item.id) && item.date <= data.as_of})
  }
  rows.sort(byDate)
  const pending = rows.filter(r => r.item && !covered.has(r.item.id))
  const groups = [
    {key: '', name: '全部', rows},
    {key: 'due', name: '到期', rows: rows.filter(r => r.due)},
    {key: 'pending', name: '新增', rows: pending},
    {key: 'support', name: '支持', rows: rows.filter(r => r.item?.kind === 'support')},
    {key: 'opposition', name: '反证', rows: rows.filter(r => r.item?.kind === 'opposition')},
  ]
  const count = pending.length
  const focus = savedDate ?? (target && rows.find(row => !row.item)?.date)
  return <div className="event-stack">
    <CalendarPanel reference={data.as_of} initialMonth={readOnly ? undefined : focus?.slice(0, 7)}
      groups={groups} readOnly={readOnly} showCounts isDue={row => row.due && row.date < data.as_of}
      renderItems={(list, day) => <div className="event-agenda">
        {list.map(({date, item, thesis, due}, i) => {
          const result = item && resolved.get(item.id)
          return <article key={item ? 'event-' + item.id : 'review-' + thesis.id}>
            {!day && date !== list[i - 1]?.date && <h3>{date}{date === data.as_of && ' · 当日'}</h3>}
            <div className="event-bar">
              <span className={'event-tag ' + (item?.kind ?? 'review')}>{item ? labels[item.kind] : '论点复核'}</span>
              {!item && thesis.retrospective_id && <>
                <small>已完成</small>
                {!readOnly && <a href={'#retrospectives/' + thesis.retrospective_id}>查看复盘<ArrowUpRight /></a>}
              </>}
              {due && <b>{date === data.as_of ? '当日到期' : '已逾期'}</b>}
              {item?.kind === 'catalyst' && <small>{result ? '已核对 · ' + labels[result.kind] : '待核对'}</small>}
              {item && !covered.has(item.id) && <small>新增</small>}
              {item?.kind === 'catalyst' && !result && !readOnly &&
                <button className="quiet" onClick={() => inspect(item)}>核对计划</button>}
              {!readOnly && <DeleteResearch token={token} kind={item ? 'event' : 'review'}
                id={item?.id ?? thesis.id} stamp={item?.updated ?? thesis.updated}
                title={date + ' · ' + (item?.text ?? thesis.title)} onDeleted={removed} />}
            </div>
            {!target && (readOnly ? <small>{title(thesis)}</small>
              : <a href={'#events/' + thesis.id}>{title(thesis)}<ArrowUpRight /></a>)}
            {item ? <EntryText item={item} plan={plans.get(item.catalyst_id ?? '')} /> :
              <><p>{thesis.hypothesis}</p><small>失效条件 · {thesis.invalid_if}</small></>}
          </article>
        })}
      </div>} />
    {target && !readOnly && <section className="panel event-stack">
      <h2>事件简报</h2>
      <small>{count ? '此版有 ' + count + ' 条新增事件，包含所有日期。' : '暂无新增事件，无需重复生成。'}</small>
      <button className="quiet" disabled={!count} onClick={preview}><FileText />预览简报</button>
      {reports.map(r => <a key={r.id} href={'#events/brief/' + r.id}>
        第 {r.version} 期 · {r.event_ids.length} 条 · {stamp(r.updated)}<ArrowUpRight />
      </a>)}
    </section>}
  </div>
}

function EventDetail({ data, id, token, removed }: { data: Calendar; id: string; token: string; removed: () => void }) {
  const item = data.items.find(e => e.id === id)
  const thesis = data.theses.find(t => t.id === item?.thesis_id)
  if (!item || !thesis) return <p role="alert">找不到事件或原论点，请核对编号。</p>
  const linked = data.items.find(e => e.thesis_id === thesis.id &&
    (item.kind === 'catalyst' ? e.catalyst_id === item.id : e.id === item.catalyst_id))
  return <>
    <div className="page-heading"><h1>事件详情</h1>
      <div className="event-bar">
        <a href={'#events/' + thesis.id}>返回事件日历</a>
        <DeleteResearch token={token} kind="event" id={id} stamp={item.updated}
          title={item.date + ' · ' + item.text} onDeleted={removed} />
      </div>
    </div>
    <section className="panel event-stack">
      <div className="event-bar"><h2>{title(thesis)}</h2>
        <a href={'#theses/' + thesis.id}>查看原论点<ArrowUpRight /></a>
      </div>
      <p>{thesis.hypothesis}</p>
      <small>失效条件 · {thesis.invalid_if}　复核日 · {thesis.review_on}</small>
      {item.catalyst_id && !linked && <small>对应计划已从日历移除。</small>}
      <article className="event-note">
        <div className="event-bar"><span className={'event-tag ' + item.kind}>{labels[item.kind]}</span>
          {item.kind === 'catalyst' ? '计划日' : '证据可得日'} {item.date}
        </div>
        <EntryText item={item} />
      </article>
      {linked ? <a href={'#events/item/' + linked.id}>
        {item.kind === 'catalyst' ? '核对结果' : '对应计划'} · {linked.date} · {linked.text}<ArrowUpRight />
      </a> : item.kind === 'catalyst' && <small>尚未核对，请在事件日历中记录核对结果。</small>}
    </section>
  </>
}

function PublishedBrief({ token, id, discuss }: Omit<Props, 'route'> & { id: string }) {
  const { data, fallback } = useResource<{
    thesis: Thesis; version: number; updated: string; events: Entry[]; prior_plans: Entry[]; thesis_removed: boolean
  }>('events/reports/' + id, token, 0)
  if (fallback || !data) return fallback
  const plans = new Map([...data.prior_plans, ...data.events].filter(e => e.kind === 'catalyst').map(e => [e.id, e]))
  const report = { id, version: data.version, updated: data.updated }
  return <div className="events"><Brief token={token} thesis={data.thesis} items={[...data.events].sort(byDate)}
    plans={plans} report={report} discuss={discuss} retired={data.thesis_removed} /></div>
}

export function Events({ token, route, discuss }: Props) {
  const eventId = route.match(/^events\/item\/([0-9a-f]{64})$/)?.[1]
  const detail = route.match(/^events\/brief\/([0-9a-f]{64})$/)?.[1]
  const target = route.match(/^events\/([0-9a-f]{64})$/)?.[1]
  const [cutoff, setCutoff] = useState('')
  const [selection, select] = useState(target ?? '')
  const [data, setData] = useState<Calendar>()
  const [attempt, retry] = useState(0)
  const [error, fail] = useState('')
  const [notice, notify] = useState<{text: string; date: string}>()
  const [editing, edit] = useState<Entry | 'new' | 'preview'>()
  const [today, setToday] = useState('')
  const readOnly = !!cutoff
  const id = readOnly ? selection : target
  function reload(next = cutoff) {
    setData(undefined)
    fail('')
    setCutoff(next)
    retry(n => n + 1)
  }

  useEffect(() => {
    if (detail) return
    let stale = false
    const path = 'events' + (cutoff ? '?as_of=' + encodeURIComponent(cutoff) : '')
    api<Calendar>(path, token).then(result => {
      if (stale) return
      if (result.as_of !== (cutoff || result.today)) throw new Error('回看日期不一致，请重新读取。')
      setData(result)
      setToday(result.today)
    }).catch(e => { if (!stale) fail(message(e)) })
    return () => { stale = true }
  }, [cutoff, token, attempt, detail])

  if (detail) return <PublishedBrief key={detail} token={token} id={detail} discuss={discuss} />

  if (eventId) return <div className="events">
    {error ? <p className="problem" role="alert">{error}
      <button onClick={() => reload()}>重新读取</button></p>
      : data ? <EventDetail data={data} id={eventId} token={token} removed={() => {
        reload('')
        if (location.hash === '#' + route) location.hash = 'events/all'
      }} /> : <p role="status">正在读取事件…</p>}
  </div>
  if (!target && route !== 'events') return <p role="alert">事件地址无效。</p>
  const thesis = data?.theses.find(t => t.id === id)
  if (data && editing === 'preview') {
    if (!thesis) return <p role="alert">找不到这条论点，请核对编号。</p>
    const events = data.items.filter(item => item.thesis_id === thesis.id)
    const ids = new Set(data.reports.flatMap(r => r.event_ids))
    const items = events.filter(item => !ids.has(item.id)).sort(byDate)
    const plans = new Map(events.filter(item => item.kind === 'catalyst').map(item => [item.id, item]))
    return <div className="events"><Brief token={token} thesis={thesis} items={items} plans={plans}
      cancel={() => edit(undefined)} discuss={discuss} /></div>
  }
  if (data && editing && editing !== 'preview') {
    const plan = editing === 'new' ? undefined : editing
    const owner = plan ? data.theses.find(t => t.id === plan.thesis_id) : thesis
    return <div className="events"><Editor token={token} data={data} target={owner} plan={plan}
      cancel={() => edit(undefined)} saved={(text, date) => { edit(undefined); notify({text, date}); reload() }} /></div>
  }
  function choose(value: string) {
    if (readOnly) select(value)
    else location.hash = value ? 'events/' + value : 'events/all'
  }
  return <div className="events">
    <div className="page-heading"><h1>事件日历</h1>
      <div className="event-bar">
        <label className="event-date"><History />回看日期
          <input aria-label="回看日期" type="date" max={today} value={cutoff}
            onChange={e => { notify(undefined); reload(e.target.value) }} />
        </label>
        {readOnly && <button className="quiet" onClick={() => reload('')}>回到今天</button>}
      </div>
    </div>
    {readOnly && <p className="event-note">历史回看 · 上海时间 {cutoff}　只读显示截止当时的记录。</p>}
    {error ? <p className="problem" role="alert">{error}
      <button onClick={() => reload()}>重新读取</button></p>
      : !data ? <p role="status">正在读取事件…</p>
      : !data.theses.length ? <div className="panel empty-block">
        <CalendarDays /><strong>{readOnly ? '当日尚无已保存的论点' : '先选择一项值得跟踪的判断'}</strong>
        {!readOnly && <>
          <p>从投资论点开始，跟踪预期中的催化剂与新披露的证据。</p>
          <button className="quiet" onClick={() => { location.hash = 'theses' }}>前往投资论点</button>
        </>}
      </div> : <>
        <div className="event-bar event-tools">
          <select aria-label="跟踪论点" value={id ?? ''} onChange={e => choose(e.target.value)}>
            <option value="">全部论点</option>
            {id && !thesis && <option value={id} disabled>论点版本不可见</option>}
            {data.theses.map(t => <option key={t.id} value={t.id}>{title(t)}</option>)}
          </select>
          {thesis && !readOnly && <a href={'#theses/' + thesis.id}>查看论点<ArrowUpRight /></a>}
          {!readOnly && (!id || thesis) &&
            <button className="action primary" onClick={() => edit('new')}><Plus />记录事件</button>}
        </div>
        {notice && <p role="status" className="event-note">{notice.text}</p>}
        {id && !thesis ? <p role="alert">找不到可见的论点版本，请切换论点或核对日期。</p> : <>
          <p className="event-help">按计划日、证据可得日和最新论点的复核日排列。新增指尚未收录在简报中的事件。
            {!id && '选择具体论点版本查看简报。'}</p>
          <Agenda key={id} token={token} removed={() => { notify(undefined); retry(n => n + 1) }}
            data={data} target={thesis} readOnly={readOnly} savedDate={notice?.date}
            inspect={edit} preview={() => edit('preview')} />
        </>}
      </>}
  </div>
}
