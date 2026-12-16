import { useState, type FormEvent } from 'react'
import { ArrowLeft, ArrowUpRight, ChartLine, ChevronRight, History, MessageCircle, Plus } from 'lucide-react'
import { api } from './api'
import { useResource } from './Results'
import './retrospectives.css'

const judgments = { supported: '判断成立', refuted: '判断失败', unclear: '证据不足' }
const executions = { as_planned: '按计划执行', deviated: '执行有偏差', unfilled: '未成交', no_plan: '无执行计划' }
const limits = { none: '无限制', price_limit: '涨跌停', suspension: '停牌或零量', capital: '资金不足',
  pending: '期末待执行', no_signal: '无信号', other: '其他' }
const decisions = { retain: '保留判断', revise: '需要修订', defer: '暂缓判断' }
const statuses = { rejected: '拒单', deferred: '顺延', cancelled: '取消' }
const directions = { support: '支持', opposition: '反证', neutral: '无方向' }
type Basis = {
  id: string; title: string; version: number; review_on: string; updated: string
  hypothesis: string; invalid_if: string; symbol: string | null; latest: boolean
}
type Summary = Pick<Basis, 'id' | 'title' | 'version' | 'review_on' | 'updated' | 'symbol'> & {
  thesis_id: string; judgment: keyof typeof judgments; execution: keyof typeof executions; limit: keyof typeof limits
}
type Index = { today: string; theses: Basis[]; items: Summary[] }
type Review = { id: string; decision: keyof typeof decisions; note: string; updated: string }
type Account = { id: string; name: string; version: number }
type Fact = { id: string; kind: keyof typeof directions; text: string; source: string; date: string }
type Draft = { draft_id: string; basis: Basis; papers: Account[]; events: Fact[]; reviews: Review[] }
type Performance = {
  symbol: string; start: string; end: string; sessions: number; stock_pct: number; benchmark_pct: number
  excess_pp: number; source: string; benchmark_source: string; synthetic: boolean; has_dividend: boolean
}
type Paper = Account & {
  signals: number; filled: number; rejected: number; deferred: number; cancelled: number; pending: boolean
  reasons: { status: keyof typeof statuses; reason: string; count: number }[]
}
type Preview = { preview_id: string; performance: Performance; paper: Paper | null }
type Detail = Summary & Pick<Draft, 'basis' | 'reviews'> & {
  performance: Performance | null; paper: Paper | null; comparison_gap: string
  outcome: string; date: string; source: string; execution_note: string; unfilled_reason: string; lesson: string
}
type Access = { token: string; connected: boolean }
type Props = Access & { route: string; discuss: (kind: string, id: string) => void }
const clock = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium' })
const stamp = (time: string) => clock.format(new Date(time))
const title = (item: Basis | Summary) => item.title + ' · v' + item.version
const account = (item: Account) => item.name + ' · v' + item.version
const options = (labels: Record<string, string>) =>
  Object.entries(labels).map(([key, label]) => <option key={key} value={key}>{label}</option>)
const filters = { all: '全部', refuted: '判断失败', deviated: '执行有偏差', unfilled: '未成交' }

function Archive({ data }: { data: Index }) {
  const [filter, select] = useState<keyof typeof filters>('all')
  const done = new Set(data.items.map(r => r.thesis_id))
  const due = data.theses.filter(t => t.latest && !done.has(t.id) && t.review_on <= data.today)
    .sort((a, b) => a.review_on.localeCompare(b.review_on))
  const rows = data.items.filter(r => filter === 'all' || filter === r.judgment || filter === r.execution)
  return <div className="retro-stack">
    <section className="panel">
      <div className="retro-line"><h2>到期待复盘 · {due.length}</h2><small>仅列最新版 · 上海 {data.today}</small></div>
      {due.map(t => <a key={t.id} className="retro-row" href={'#retrospectives/new/' + t.id}>
        <div><strong>{title(t)}</strong><small>{t.symbol && t.symbol + ' · '}复核日 {t.review_on}</small></div>
        <span>到期复盘 <ChevronRight /></span>
      </a>)}
      {!due.length && <p className="retro-empty">{data.theses.length
        ? '暂无到期待复盘的最新论点。旧版可从「新建复盘」选择。'
        : <>请先保存一版<a href="#theses">投资论点</a>并指定复核日期。</>}</p>}
    </section>
    <section className="panel">
      <div className="retro-line">
        <h2>复盘记录 · {rows.length}</h2>
        <div className="retro-filters">{(Object.keys(filters) as (keyof typeof filters)[]).map(key =>
          <button key={key} aria-pressed={filter === key} onClick={() => select(key)}>{filters[key]}</button>)}</div>
      </div>
      {rows.map(item => <a className="retro-row" key={item.id} href={'#retrospectives/' + item.id}
        aria-label={'打开复盘 ' + item.id.slice(0, 8)}>
        <div><strong>{title(item)}</strong><small>{item.symbol && item.symbol + ' · '}复核日 {item.review_on} · {item.id.slice(0, 8)}</small></div>
        <span className={'retro-tag ' + item.judgment}>{judgments[item.judgment]}</span>
        <span>{executions[item.execution]}{item.limit !== 'none' && ' · ' + limits[item.limit]}</span><ChevronRight />
      </a>)}
      {!rows.length && <div className="empty-block"><History /><strong>{filter === 'all' ? '还没有复盘记录' : '当前筛选下暂无记录'}</strong></div>}
    </section>
  </div>
}

function Original({ basis, reviews }: Pick<Draft, 'basis' | 'reviews'>) {
  return <section className="panel retro-stack">
    <div className="retro-line"><h2>{title(basis)}</h2>
      <a href={'#theses/' + basis.id}>查看原论点<ArrowUpRight /></a>
    </div>
    <small>{basis.symbol && basis.symbol + ' · '}保存于 {stamp(basis.updated)}（上海时间） · 复核日 {basis.review_on}</small>
    <div className="retro-pair">
      <div className="retro-block"><h3>原假设</h3><p>{basis.hypothesis}</p></div>
      <div className="retro-block"><h3>失效条件</h3><p>{basis.invalid_if}</p></div>
    </div>
    {reviews.length > 0 && <div><h3>截至复核日已确认的评审决定</h3>
      {reviews.map(r => <div className="retro-reference" key={r.id}>
        <a href={'#reviews/' + r.id}>{decisions[r.decision]} · {stamp(r.updated)}<ArrowUpRight /></a>
        <p>{r.note}</p>
      </div>)}
    </div>}
  </section>
}

function Trades({ paper }: { paper: Paper }) {
  return <div className="retro-block">
    <h3>同期前向模拟 · {account(paper)}</h3>
    <p>信号 {paper.signals} · 成交 {paper.filled} · 拒单 {paper.rejected} · 顺延 {paper.deferred} · 取消 {paper.cancelled}</p>
    {!paper.signals ? <strong>区间内无信号</strong> : !paper.filled && <strong>有信号，区间内未成交</strong>}
    {paper.reasons.map(r => <p key={r.status + r.reason}>{statuses[r.status]} · {r.reason} × {r.count}</p>)}
    {paper.pending && <p>期末仍有待执行信号</p>}
    <small>仅统计区间内产生的信号与同期委托，顺延可能涉及多个交易日。模拟不代表实际执行。</small>
  </div>
}

const signed = (n: number) => (n > 0 ? '+' : '') + n.toString()
function Comparison({ performance: p, paper, manual }: Pick<Preview, 'performance' | 'paper'> & { manual: boolean }) {
  return <div className="retro-stack">
    <div>
      <strong>{p.synthetic && '合成样本 · '}{p.symbol}{manual && ' · 复盘时指定'}</strong>
      <small>{p.start} 至 {p.end} · {p.sessions} 个交易日 · 个股 {p.source} · 基准 {p.benchmark_source}</small>
    </div>
    <div className="retro-metrics">
      <div><small>个股价格变动</small><strong>{signed(p.stock_pct)}%</strong></div>
      <div><small>沪深300</small><strong>{signed(p.benchmark_pct)}%</strong></div>
      <div><small>相差（百分点）</small><strong>{signed(p.excess_pp)}</strong></div>
    </div>
    <small>统一采用沪深300作事后参照。个股按不复权收盘价计算，不含分红、费用或成交假设。{p.has_dividend && '区间内存在现金分红，请注意除息影响。'}</small>
    {paper && <Trades paper={paper} />}
  </div>
}

function Report({ item, connected, discuss }: Pick<Props, 'connected' | 'discuss'> & { item: Detail }) {
  return <div className="retro-stack">
    <Original basis={item.basis} reviews={item.reviews} />
    <div className="retro-pair">
      <section className="panel retro-stack">
        <div className="retro-line"><h2>实际结果</h2><span className={'retro-tag ' + item.judgment}>{judgments[item.judgment]}</span></div>
        <p>{item.outcome}</p><small>可得日 {item.date} · {item.source}</small>
      </section>
      <section className="panel retro-stack">
        <div className="retro-line"><h2>执行情况</h2><strong>{executions[item.execution]}</strong></div>
        <p>{item.execution_note}</p>
        <small>成交限制 · {limits[item.limit]}{item.unfilled_reason && ' · ' + item.unfilled_reason}</small>
      </section>
    </div>
    <section className="panel retro-stack"><h2>同期表现</h2>
      {item.performance ? <Comparison performance={item.performance} paper={item.paper} manual={!item.basis.symbol} />
        : <p>未对照沪深300 · {item.comparison_gap}</p>}
    </section>
    <section className="panel retro-stack">
      <h2>复盘心得</h2><p>{item.lesson}</p>
      <div className="retro-line">
        <small>保存于 {stamp(item.updated)}（上海时间）</small>
        <button className="action primary" disabled={!connected} onClick={() => discuss('retrospective', item.id)}>
          <MessageCircle />讨论复盘
        </button>
      </div>
    </section>
  </div>
}

function Editor({ token, connected, draft }: Access & { draft: Draft }) {
  const { basis, events, papers } = draft
  const first = stamp(basis.updated).slice(0, 10)
  const [fact, fill] = useState({ text: '', date: '', source: '' })
  const [symbol, setSymbol] = useState(basis.symbol ?? '')
  const [paper, setPaper] = useState('')
  const [preview, show] = useState<Preview>()
  const [execution, choose] = useState('')
  const [limit, restrict] = useState('')
  const [checked, consent] = useState(false)
  const [busy, pending] = useState<'save' | 'compare'>()
  const [error, fail] = useState('')
  const [gap, explain] = useState('')
  const [problem, warn] = useState('')
  const disabled = !connected || !!busy
  const restricted = !!limit && limit !== 'none'

  function reset() {
    consent(false)
    fail('')
  }
  function discard() {
    reset()
    warn('')
    show(undefined)
  }
  async function compare() {
    if (disabled || !symbol.trim()) return
    discard()
    pending('compare')
    try {
      show(await api<Preview>('retrospectives/preview', token, {
        thesis_id: basis.id, symbol: symbol.trim(), paper_id: paper || null,
      }))
    } catch (e) {
      warn(e instanceof Error && !(e instanceof TypeError) ? e.message : '连接中断，暂时无法对照。')
    } finally {
      pending(undefined)
    }
  }
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (disabled || !checked) return
    const form = event.currentTarget, from = location.hash
    const fields = new FormData(form)
    pending('save')
    reset()
    try {
      const item = await api<Detail>('retrospectives', token, {
        thesis_id: basis.id, draft_id: draft.draft_id, authorized: true,
        symbol: preview?.performance.symbol ?? basis.symbol, paper_id: preview?.paper?.id ?? null,
        preview_id: preview?.preview_id ?? null, comparison_gap: preview ? '' : gap,
        judgment: fields.get('judgment'), outcome: fact.text, date: fact.date, source: fact.source,
        execution, execution_note: fields.get('execution_note'), limit,
        unfilled_reason: fields.get('unfilled_reason') ?? '', lesson: fields.get('lesson'),
      })
      if (form.isConnected && location.hash === from) location.hash = 'retrospectives/' + item.id
    } catch (e) {
      fail(e instanceof Error && !(e instanceof TypeError) ? e.message : '连接中断，请返回列表核对保存结果。')
      pending(undefined)
    }
  }

  return <form className="retro-stack" onSubmit={save}>
    <Original basis={basis} reviews={draft.reviews} />
    <fieldset disabled={!!busy} className="retro-stack" onChange={reset}>
      <section className="panel retro-stack">
        <div className="retro-line"><h2>实际结果</h2><small>按原假设和失效条件判断，价格表现仅供参照。</small></div>
        {events.length > 0 && <div><h3>截至复核日已记录的事件</h3>
          {events.map(e => <div className="retro-line retro-reference" key={e.id}>
            <div><p>{e.text}</p><small>{directions[e.kind]} · {e.date} · {e.source}</small></div>
            <button type="button" className="quiet" onClick={() => {
              fill({ text: e.text, source: e.source, date: e.date })
              reset()
            }}>带入事件</button>
          </div>)}
        </div>}
        <label>实际结果<textarea aria-label="实际结果" rows={3} required maxLength={500} value={fact.text} placeholder="原假设中的关键变化是否发生？"
          onChange={e => fill({ ...fact, text: e.target.value })} /></label>
        <div className="retro-pair">
          <label>结果可得日<input type="date" required min={first} max={basis.review_on}
            value={fact.date} onChange={e => fill({ ...fact, date: e.target.value })} /></label>
          <label>判断结果<select required name="judgment" aria-label="判断结果" defaultValue="">
            <option value="" disabled>请选择判断结果</option>{options(judgments)}
          </select></label>
        </div>
        {fact.date === first && <small>与论点保存日相同，请核实该结果在原判断之后才可得。</small>}
        <label>来源定位<input required maxLength={300} placeholder="披露日期、报告名称与页码" value={fact.source}
          onChange={e => fill({ ...fact, source: e.target.value })} /></label>
      </section>
      <section className="panel retro-stack">
        <h2>同期表现</h2>
        <small>从论点保存后的首个收盘到复核日内最后一次收盘。至少需两个交易日，复核日当天 15:30 后可查。沪深300 为事后统一基准。</small>
        <div className="retro-pair" onChange={discard}>
          <label>证券代码<input value={symbol} readOnly={!!basis.symbol} maxLength={16} placeholder="事后指定 · 例如 600036.SH"
            onChange={e => setSymbol(e.target.value)} /></label>
          <label>模拟账户<select value={paper} aria-label="模拟账户" disabled={!papers.length}
            onChange={e => setPaper(e.target.value)}>
            <option value="">{papers.length ? '仅对照价格' : '无可选同期账户'}</option>
            {papers.map(p => <option value={p.id} key={p.id}>{account(p)}</option>)}
          </select></label>
        </div>
        <div className="retro-line">
          <button type="button" className="quiet" disabled={disabled || !symbol.trim()} onClick={compare}>
            <ChartLine />{busy === 'compare' ? '对照中…' : '对照沪深300'}
          </button>
          {preview && <button type="button" className="quiet" onClick={discard}>移除对照</button>}
        </div>
        {problem && <p role="alert" className="problem">{problem}</p>}
        {preview ? <Comparison {...preview} manual={!basis.symbol} /> : <>
          <label>未对照原因<input required maxLength={300} value={gap} onChange={e => explain(e.target.value)}
            placeholder="无法对照时写明原因，保留判断及执行记录" /></label>
          <small>未对照时不记录自填代码、模拟账户或涨跌幅。</small>
        </>}
      </section>
      <section className="panel retro-stack">
        <div className="retro-line"><h2>执行复核</h2><small>请独立记录实际执行，前向模拟仅供核对。</small></div>
        <div className="retro-pair">
          <label>执行情况<select aria-label="执行情况" value={execution} required onChange={e => {
            choose(e.target.value)
            restrict(e.target.value === 'no_plan' ? 'none' : '')
          }}>
            <option value="" disabled>请选择执行情况</option>{options(executions)}
          </select></label>
          <label>成交限制<select aria-label="成交限制" value={limit} onChange={e => restrict(e.target.value)}
            required disabled={!execution || execution === 'no_plan'}>
            <option value="" disabled>请选择成交限制</option>
            {Object.entries(limits).filter(([key]) => execution !== 'unfilled' || key !== 'none')
              .map(([key, label]) => <option value={key} key={key}>{label}</option>)}
          </select></label>
        </div>
        {restricted && <label>未成交原因<input name="unfilled_reason" maxLength={300} required
          placeholder="说明未成交、部分成交或顺延的具体原因" /></label>}
        <label>执行说明<textarea name="execution_note" required rows={3} maxLength={500}
          placeholder="原计划、实际执行情况与偏差原因。没有计划时请说明。" /></label>
        <label>复盘心得<textarea name="lesson" required rows={3} maxLength={500}
          placeholder="哪些假设、执行方式或数据口径需要改进？" /></label>
      </section>
    </fieldset>
    <section className="panel retro-stack">
      <small>每版论点只保存一份复盘，保存后无法覆盖。{preview && '保存时会重新取数并核对本次预览。'}请勿填入原始行情、全文或凭据。</small>
      <div className="retro-line">
        <label className="retro-check"><input type="checkbox" checked={checked} disabled={disabled}
          onChange={e => consent(e.target.checked)} />已核对原判断、结果与执行情况</label>
        <button className="action primary" disabled={disabled || !checked}>
          {busy === 'save' ? '保存中…' : '保存复盘'}
        </button>
      </div>
      {error && <p className="problem" role="alert">{error} <a href="#retrospectives">查看已存记录</a></p>}
    </section>
  </form>
}

function LoadedDraft({ token, connected, id }: Access & { id: string }) {
  const { data, fallback } = useResource<Draft>('retrospectives/draft/' + id, token)
  return fallback || (data && <Editor token={token} connected={connected} draft={data} />)
}

function Overview({ token, connected, selected, list }: Access & { selected?: string; list: boolean }) {
  const { data, fallback } = useResource<Index>('retrospectives', token)
  if (fallback || !data) return fallback
  if (list) return <Archive data={data} />
  if (!data.theses.length) return <div className="empty-block panel"><History />
    <strong>还没有投资论点</strong><a href="#theses">前往投资论点</a></div>
  const basis = data.theses.find(t => t.id === selected)
  const saved = data.items.find(r => r.thesis_id === selected)
  return <div className="retro-stack">
    <label className="panel">复盘论点
      <select aria-label="复盘论点" value={selected ?? ''} required
        onChange={e => { location.hash = 'retrospectives/new/' + e.target.value }}>
        <option value="" disabled>请选择论点版本</option>
        {data.theses.map(t => <option key={t.id} value={t.id}>
          {title(t)} · {t.latest ? '最新版' : '旧版'} · 复核日 {t.review_on} · {t.id.slice(0, 8)}
        </option>)}
      </select>
    </label>
    {saved ? <div className="panel">该版已复盘。<a href={'#retrospectives/' + saved.id}>打开已保存的复盘</a></div>
      : basis ? basis.review_on <= data.today ? <LoadedDraft token={token} connected={connected} id={basis.id} />
        : <div className="panel">尚未到复核日，请于 {basis.review_on} 或之后再复盘。</div>
      : selected && <div className="problem" role="alert">找不到指定论点版本，请重新选择。</div>}
  </div>
}

function Saved({ token, connected, discuss, id }: Props & { id: string }) {
  const { data, fallback } = useResource<Detail>('retrospectives/' + id, token)
  return fallback || (data && <Report item={data} connected={connected} discuss={discuss} />)
}

export function Retrospectives(props: Props) {
  const { route } = props
  const list = route === 'retrospectives'
  const create = route.match(/^retrospectives\/new(?:\/([0-9a-f]{64}))?$/)
  const id = route.match(/^retrospectives\/([0-9a-f]{64})$/)?.[1]
  return <div className="retro">
    <div className="page-heading">
      <h1>{list ? '投资判断复盘' : create ? '新建复盘' : '复盘详情'}</h1>
      {list ? <button className="action primary" onClick={() => { location.hash = 'retrospectives/new' }}>
        <Plus />新建复盘</button> : <a href="#retrospectives"><ArrowLeft />返回复盘列表</a>}
    </div>
    {list || create ? <Overview token={props.token} connected={props.connected} list={list} selected={create?.[1]} />
      : id ? <Saved {...props} id={id} /> : <p className="problem" role="alert">复盘地址无效。</p>}
  </div>
}
