import { useEffect, useState, type FormEvent } from 'react'
import { ArrowLeft, ArrowUpRight, ChevronRight, MessageCircle, Plus, RefreshCw, ShieldCheck, Users } from 'lucide-react'
import { agentModel, api, modelLabel, type ModelCatalog } from './api'
import { useResource } from './useResource'
import { sides, type Thesis } from './Theses'
import './reviews.css'

const roles = { bull: '多头', bear: '空头', industry: '行业', finance: '财务' }
const stances = { support: '支持', oppose: '反对', uncertain: '尚不确定' }
const states = { running: '评审中', ready: '待确认', confirmed: '已确认', failed: '评审失败', cancelled: '已停止' }
const decisions = { retain: '保留判断', revise: '需要修订', defer: '暂缓判断' }
type Role = keyof typeof roles
type Evidence = Thesis['support'][number] & { id: string; side: typeof sides[number] }
const directions = { support: '支持证据', opposition: '反对证据', context: '背景证据' }
export type Material = Pick<Thesis, 'title' | 'version' | 'updated' | 'hypothesis' | 'invalid_if'
  | 'support_gap' | 'opposition_gap' | 'support_note' | 'opposition_note'>
  & { evidence: Evidence[] }
type Result = {
  opinions: { role: Role; stance: keyof typeof stances; reason: string; refs: string[]; gap: string }[]
  risk: { summary: string; conflicts: string[]; questions: string[] }
  checks: { conflicts: string[]; duplicates: { source: string; refs: string[]; roles: Role[] }[]; gaps: string[] }
}
type Summary = {
  id: string; thesis_id: string; title: string; version: number; model: string; provider: string; started_at: string
  status: keyof typeof states; progress: number; error: string | null; digest: string
  confirmation: { decision: keyof typeof decisions; note: string; updated: string } | null
}
type Review = Summary & { material: Material; result: Result | null }
type Access = { token: string; connected: boolean }
type Props = Access & { route: string; catalog: ModelCatalog; discuss: (kind: string, id: string) => void }
const stamp = (time: string) => new Date(time).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
const failure = (e: unknown) => e instanceof Error && !(e instanceof TypeError)
  ? e.message : '连接中断，请在评审列表核对本次操作的结果。'

// Poll reads only. Leaving the page or losing a response never replays a paid request.
function useReviews<T extends Summary[] | Review>(path: string, token: string) {
  const [revision, change] = useState(0)
  const { data, fallback } = useResource<T>(path, token, revision)
  const running = Array.isArray(data) ? data.some(row => row.status === 'running') : data?.status === 'running'
  useEffect(() => {
    if (!running) return
    const timer = window.setTimeout(() => change(n => n + 1), 1500)
    return () => clearTimeout(timer)
  }, [running, data])
  return { data, fallback, refresh: () => change(n => n + 1) }
}

function Status({ item }: { item: Summary }) {
  return <span className={'review-tag ' + item.status}>{states[item.status]}
    {item.status === 'running' && ' · ' + item.progress + '/5'}
  </span>
}

function History({ token }: { token: string }) {
  const { data, fallback, refresh } = useReviews<Summary[]>('reviews', token)
  return <>
    <div className="page-heading">
      <h1>投研评审</h1>
      <button className="action primary" onClick={() => { location.hash = 'reviews/new' }}><Plus />新建评审</button>
    </div>
    <section className="panel">
      <div className="panel-title"><h2>评审记录</h2>
        <button onClick={refresh}><RefreshCw />刷新记录</button>
      </div>
      {fallback || (data?.length ? data.map(row => <a className="review-row" key={row.id}
        href={'#reviews/' + row.id} aria-label={'打开评审 ' + row.id.slice(0, 8)}>
        <span className="row-content">
          <strong>{row.title} · v{row.version}</strong>
          <small>{stamp(row.started_at)} · {row.model} · {row.id.slice(0, 8)}</small>
        </span>
        {row.confirmation && <span>{decisions[row.confirmation.decision]}</span>}
        <Status item={row} /><ChevronRight />
      </a>) : <div className="empty-block"><Users /><strong>还没有评审记录</strong>
        <p>选择一版<a href="#theses">投资论点</a>，让四个角色独立审阅证据。<br />风险评审汇总分歧，最终判断由你确认。</p>
      </div>)}
    </section>
  </>
}

function Fact({ item }: { item: Evidence }) {
  return <div className="review-fact">
    <strong>{item.id} · {directions[item.side]}</strong>
    <p>{item.text}</p><small>可得日 {item.date} · {item.source}</small>
  </div>
}

export function Materials({ item }: { item: Material }) {
  return <div className="review-stack">
    <div><strong>{item.title} · v{item.version}</strong><small>保存于 {stamp(item.updated)}（上海时间）</small></div>
    <div><h3>核心假设</h3><p>{item.hypothesis}</p></div>
    <div><h3>失效条件</h3><p>{item.invalid_if}</p></div>
    <div className="review-pair">
      {item.evidence.map(e => <Fact key={e.id} item={e} />)}
      {item.support_note && <div className="review-fact"><strong>支持待核观点</strong><p>{item.support_note}</p></div>}
      {item.opposition_note && <div className="review-fact"><strong>反方待核观点</strong><p>{item.opposition_note}</p></div>}
      {item.support_gap && <div className="review-fact"><strong>支持证据缺口</strong><p>{item.support_gap}</p></div>}
      {item.opposition_gap && <div className="review-fact"><strong>反对证据缺口</strong><p>{item.opposition_gap}</p></div>}
    </div>
  </div>
}

function Start({ token, catalog, connected, selected }: Access & { catalog: ModelCatalog; selected?: string }) {
  const theses = useResource<{ items: Thesis[] }>('theses', token)
  const reviews = useResource<Summary[]>('reviews', token)
  const [model, choose] = useState(agentModel(catalog, 'equity-research') ?? '')
  const [request] = useState(() => crypto.randomUUID())
  const [busy, pending] = useState(false)
  const [error, fail] = useState('')
  const [authorized, consent] = useState(false)
  const route = !catalog.disabled && catalog.models.find(m => m.id === model)
  const item = theses.data?.items.find(t => t.id === selected)
  const active = reviews.data?.find(r => r.thesis_id === selected && (r.status === 'running' || r.status === 'ready'))
  const evidence = item ? sides.flatMap(side => (item[side] ?? []).map(e => ({ ...e, side })))
    .map((e, i) => ({ ...e, id: 'E' + (i + 1) })) : []
  const enabled = connected && !busy && !!route && !!evidence.length && !active && !error

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!enabled || !authorized || !item) return
    const form = event.currentTarget, from = location.hash
    pending(true)
    consent(false)
    try {
      const row = await api<Review>('reviews', token, {
        request_id: request, thesis_id: item.id, model_id: model, authorized: true,
      })
      if (form.isConnected && location.hash === from) location.hash = 'reviews/' + row.id
    } catch (e) {
      fail(failure(e))
      pending(false)
    }
  }

  if (theses.fallback || reviews.fallback) return theses.fallback || reviews.fallback
  if (!theses.data?.items.length) return <div className="panel empty-block"><Users />
    <strong>请先保存投资论点</strong><a href="#theses">前往投资论点</a>
  </div>
  if (selected && !item) return <p className="problem" role="alert">找不到指定论点。<a href="#reviews/new">重新选择</a></p>
  return <form className="review-stack" onSubmit={start}>
    <div className="panel review-pair">
      <label>评审论点<select aria-label="评审论点" required value={selected ?? ''} disabled={busy}
        onChange={e => { location.hash = 'reviews/new/' + e.target.value }}>
        <option value="" disabled>请选择已保存的论点版本</option>
        {theses.data.items.map(t => <option key={t.id} value={t.id}>
          {t.title} · v{t.version} · {stamp(t.updated)} · {t.id.slice(0, 8)}
        </option>)}
      </select></label>
      <label>评审模型<select aria-label="评审模型" required value={route ? model : ''}
        disabled={!item || busy || !catalog.models.length || catalog.disabled || !!active}
        onChange={e => { choose(e.target.value); consent(false) }}>
        <option value="" disabled>请选择可用模型</option>
        {catalog.models.map(m => <option key={m.id} value={m.id}>{modelLabel(m, catalog.models)}</option>)}
      </select></label>
      {!route && <small>请选用已配置的模型，或检查<a href="#settings">模型与服务</a>。</small>}
    </div>
    {item && <section className="panel review-stack">
      <h2>发送材料预览</h2>
      <Materials item={{ ...item, evidence }} />
    </section>}
    <div className="panel review-stack">
      <p>多头、空头、行业和财务分别审阅同一版材料。风险评审还会收到四份意见和本地核对结果。仅使用本页材料，不另行查询数据。</p>
      <small>五个角色使用同一模型{route && <strong> {modelLabel(route, catalog.models)}</strong>}，最多调用 5 次，可能计费。
        评审记录保存在本机，DSH 可能保留会话历史。</small>
      {active ? <p>该版本已有评审。<a href={'#reviews/' + active.id}>查看本轮评审</a></p>
        : item && !evidence.length ? <p>该版本暂无证据，请在<a href={'#theses/' + item.id}>投资论点</a>中补充后再发起。</p>
        : <div className="review-line">
          <label><input type="checkbox" checked={authorized} disabled={!enabled}
            onChange={e => consent(e.target.checked)} />已核对材料并授权模型调用</label>
          <button className="action primary" disabled={!enabled || !authorized}>{busy ? '正在提交…' : '开始评审'}</button>
        </div>}
      {error && <div role="alert" className="problem">{error}<a href="#reviews">查看评审记录</a></div>}
    </div>
  </form>
}

function Citations({ refs, evidence }: { refs: string[]; evidence: Evidence[] }) {
  const [open, show] = useState('')
  const item = evidence.find(e => e.id === open)
  if (!refs.length) return null
  return <div className="review-refs">
    {refs.map(id => <button key={id} aria-expanded={id === open}
      onClick={() => show(open === id ? '' : id)}>核对 {id}</button>)}
    {item && <Fact item={item} />}
  </div>
}

function Findings({ title, lines }: { title: string; lines: string[] }) {
  return <div><h3>{title}</h3>
    {lines.length ? <ul>{lines.map((line, index) => <li key={index}>{line}</li>)}</ul> : <small>未列出</small>}
  </div>
}

function Report({ result, evidence }: { result: Result; evidence: Evidence[] }) {
  const { checks, opinions, risk } = result
  return <>
    <section className="panel review-stack">
      <div className="review-line"><h2>独立意见</h2><small>仅依据该版论点，点击编号核对证据。</small></div>
      <div className="review-pair">
        {opinions.map(o => <article className="review-opinion" key={o.role}>
          <div className="review-line"><strong>{roles[o.role]}</strong>
            <span className={'review-tag ' + o.stance}>{stances[o.stance]}</span>
          </div>
          <p>{o.reason}</p>
          {o.gap && <small>证据缺口 · {o.gap}</small>}
          <Citations refs={o.refs} evidence={evidence} />
        </article>)}
      </div>
    </section>
    <div className="review-pair">
      <section className="panel review-stack">
        <h2><ShieldCheck />风险评审</h2>
        <p>{risk.summary}</p>
        <Findings title="意见冲突" lines={risk.conflicts} />
        <Findings title="未决问题" lines={risk.questions} />
      </section>
      <section className="panel review-stack">
        <h2>本地核对</h2>
        <Findings title="分歧提示" lines={checks.conflicts} />
        <div>
          <h3>重复来源</h3>
          {checks.duplicates.length ? checks.duplicates.map((match, i) => <div key={i} className="review-duplicate">
            <p>{match.source}</p>
            <small>{match.roles.length ? match.roles.map(r => roles[r]).join('、') : '各方均未引用'}</small>
            <Citations refs={match.refs} evidence={evidence} />
          </div>) : <small>未发现相同来源定位</small>}
        </div>
        <Findings title="待补证据" lines={checks.gaps} />
      </section>
    </div>
  </>
}

function Confirm({ token, item, refresh }: { token: string; item: Review; refresh: () => void }) {
  const [checked, consent] = useState(false)
  const [busy, pending] = useState(false)
  const [error, fail] = useState('')
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!checked || busy) return
    const fields = new FormData(event.currentTarget)
    pending(true)
    consent(false)
    try {
      await api('reviews/' + item.id + '/confirm', token, {
        digest: item.digest, decision: fields.get('decision'), note: String(fields.get('note')).trim(), authorized: true,
      })
      refresh()
    } catch (e) {
      fail(failure(e))
      pending(false)
    }
  }
  return <form className="panel review-stack" onSubmit={save}>
    <h2>人工确认</h2>
    <small>决定和理由会随本轮评审保存。确认后不改写原论点，也不会下单。</small>
    <fieldset className="review-stack" disabled={busy} onChange={() => { consent(false); fail('') }}>
      <label>评审决定<select name="decision" aria-label="评审决定" required defaultValue="">
        <option disabled value="">请核对各方意见后选择</option>
        {Object.entries(decisions).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select></label>
      <label>确认理由<textarea name="note" rows={3} required maxLength={500}
        placeholder="如何看待分歧，还有哪些证据需要核实？" /></label>
    </fieldset>
    {error && <div className="problem" role="alert">{error}</div>}
    <div className="review-line">
      <label><input type="checkbox" checked={checked} disabled={busy}
        onChange={e => consent(e.target.checked)} />已核对评审结果与分歧</label>
      <button className="action primary" disabled={!checked || busy}>{busy ? '保存中…' : '确认决定'}</button>
    </div>
  </form>
}

function Detail({ token, connected, discuss, id }: Access & { discuss: Props['discuss']; id: string }) {
  const { data: item, fallback, refresh } = useReviews<Review>('reviews/' + id, token)
  const [stopping, stop] = useState(false)
  const [error, fail] = useState('')
  async function cancel() {
    stop(true)
    fail('')
    try {
      await api('reviews/' + id + '/cancel', token, {})
      refresh()
    } catch (e) {
      stop(false)
      fail(failure(e))
    }
  }
  if (fallback || !item) return fallback
  const { status, confirmation } = item
  return <div className="review-stack">
    <section className="panel review-stack">
      <div className="review-line">
        <h2>{item.title} · v{item.version}</h2><Status item={item} />
      </div>
      <div className="review-line">
        <small>{item.provider} · {item.model} · 发起于 {stamp(item.started_at)}（上海时间）</small>
        <a href={'#theses/' + item.thesis_id}>查看论点<ArrowUpRight /></a>
      </div>
      <details>
        <summary>本轮材料 · {item.material.evidence.length} 条证据</summary>
        <Materials item={item.material} />
      </details>
      {status === 'running' && <>
        <progress max={5} value={item.progress} aria-label="评审进度" />
        <div className="review-line">
          <p role="status">已完成 {item.progress} / 5 次调用，离开页面后继续运行。</p>
          <button className="quiet" onClick={cancel} disabled={!connected || stopping}>
            {stopping ? '停止中…' : '停止评审'}
          </button>
        </div>
        {error && <div role="alert" className="problem">{error}</div>}
      </>}
      {(status === 'failed' || status === 'cancelled') && <>
        {item.error && <div className="problem" role="alert">{item.error}</div>}
        <div className="review-line">
          <small>已发生的调用可能计费。重新评审需再次授权。</small>
          <button className="quiet" onClick={() => { location.hash = 'reviews/new/' + item.thesis_id }}>重新评审</button>
        </div>
      </>}
    </section>
    {item.result && <Report result={item.result} evidence={item.material.evidence} />}
    {item.result && status === 'ready' && connected &&
      <Confirm key={item.digest} item={item} token={token} refresh={refresh} />}
    {confirmation && <section className="panel review-stack">
      <h2>人工确认 · {decisions[confirmation.decision]}</h2>
      <p>{confirmation.note}</p>
      <div className="review-line"><small>确认于 {stamp(confirmation.updated)}（上海时间）</small>
        <button className="action primary" onClick={() => discuss('review', id)} disabled={!connected}>
          <MessageCircle />讨论评审
        </button>
      </div>
    </section>}
  </div>
}

export function Reviews(props: Props) {
  const { route, token } = props
  const start = route.match(/^reviews\/new(?:\/([0-9a-f]{64}))?$/)
  const id = route.match(/^reviews\/([0-9a-f]{64})$/)?.[1]
  return <div className="reviews">
    {route === 'reviews' ? <History token={token} /> : <>
      <div className="page-heading">
        <h1>{start ? '新建评审' : '评审详情'}</h1>
        <a href="#reviews"><ArrowLeft />返回评审列表</a>
      </div>
      {start ? <Start {...props} selected={start[1]} /> : id ? <Detail {...props} id={id} />
        : <p className="problem" role="alert">评审地址无效。</p>}
    </>}
  </div>
}
