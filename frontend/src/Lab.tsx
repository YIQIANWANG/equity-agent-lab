import { useEffect, useRef, useState, type FormEvent } from 'react'
import {
  ArrowLeft, CheckCircle2, ChevronRight, ClipboardCheck,
  FlaskConical, LoaderCircle, LockKeyhole, MessageCircle, Play, TriangleAlert,
} from 'lucide-react'
import { api } from './api'
import { useResource, type Version } from './Results'
import { StrategyRules, type Spec } from './StrategyEditor'
import './lab.css'

type Access = { token: string; connected: boolean }
type Props = Access & { route: string; discuss: (kind: string, id: string) => void }
type Settings = {
  source: 'sample' | 'online'; train_end: string; end: string; benchmark: string; extra_bps: number
}
type Summary = Settings & { id: string; updated: string; completed: boolean }
type Preview = {
  id: string; config: Settings & { strategies: Spec[]; plan: { as_of: string } }
  checks: { label: string; detail: string; level: 'ok' | 'warning' }[]; selected: string[]
  train_start: string; test_start: string; train_sessions: number; test_sessions: number
  selection_sha256: string; calendar_sha256: string; anchor_sha256: string
}
type Metrics = { return_pct: number; benchmark_pct: number; excess_return_pp: number }
type Row = Version & Metrics & {
  extra_bps: number; max_drawdown_pct: number; fills: number; fees: number; slippage: number
  rejections: number; cancellations: number; deferred_sessions: number; pending: number
}
type Regime = { kind: 'up' | 'flat' | 'down'; days: number } & { [K in keyof Metrics]: number | null }
type Outcome = {
  winner: Version; training: Row[]; scenarios: Row[]; regimes: Regime[]
  frozen_sha256: string; run_sha256: string; warnings: string[]
}
type Trial = Preview & { updated: string; result: Outcome | null }
const indices: Record<string, string> = {
  '000300.SH': '沪深 300', '000905.SH': '中证 500', '000852.SH': '中证 1000', '000001.SH': '上证综指',
}
const strategy = (s: Version) => s.name + ' · v' + s.version
const origin = (s: Settings) => s.source === 'sample' ? '合成样本' : '在线数据'
const stamp = (time: string) => new Date(time).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
const amount = (n: number) => n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const signed = (n: number | null, unit = '%') => n == null ? '—'
  : (n > 0 ? '+' : '') + n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 6 }) + unit
const failure = (problem: unknown) => problem instanceof Error && !(problem instanceof TypeError)
  ? problem.message : '连接中断，请刷新后检查实验记录。'

function History({ token }: { token: string }) {
  const { data, fallback } = useResource<Summary[]>('lab', token)
  return <section className="panel lab-history">
    <h2>实验记录</h2>
    {fallback || (data?.length ? data.map(row => <a key={row.id} href={'#lab/' + row.id}
      aria-label={'打开实验 ' + row.id.slice(0, 8)}>
      <span><strong>{indices[row.benchmark]} · {origin(row)}</strong>
        <small>训练截至 {row.train_end}</small>
        <small>样本外截至 {row.end} · 加 {row.extra_bps} bp</small>
        <span className="lab-line"><b>{row.completed ? '已完成' : '待运行'}</b>
          <code title={stamp(row.updated)}>{row.id.slice(0, 8)}</code>
        </span>
      </span><ChevronRight />
    </a>) : <div className="lab-empty">
      <FlaskConical /><strong>还没有锁定的实验</strong>
      <p>锁定后可随时回来运行。完成后可查看同一份结果。</p>
    </div>)}
  </section>
}

function Snapshot({ data }: { data: Preview }) {
  const { config, checks, selected } = data
  return <section className="panel lab-stack">
    <div className="lab-line"><h2>预检结果</h2>
      <small>{origin(config)} · {indices[config.benchmark]} · 每边额外滑点 {config.extra_bps} bp</small>
    </div>
    <div className="lab-ranges">
      <div>选股日 · 入选 {selected.length} 只<strong>{config.plan.as_of}</strong></div>
      <div>训练期 · {data.train_sessions} 个交易日<strong>{data.train_start} 至 {config.train_end}</strong></div>
      <div>样本外 · {data.test_sessions} 个交易日<strong>{data.test_start} 至 {config.end}</strong></div>
    </div>
    <p>入选股票　{selected.join('、')}</p>
    <ul className="lab-checks">{checks.map((check, i) =>
      <li key={i} className={check.level === 'warning' ? 'lab-warning' : ''}>
        {check.level === 'warning' ? <TriangleAlert aria-label="需核对" /> : <CheckCircle2 aria-label="通过" />}
        <div><strong>{check.label}</strong><p>{check.detail}</p></div>
      </li>)}
    </ul>
    <div className="lab-params">
      {config.strategies.map(s => <details key={s.id}>
        <summary>{strategy(s)}　·　单只初始资金 ¥{amount(s.initial_cash)}</summary>
        <StrategyRules spec={s} />
      </details>)}
      <details><summary>选股计划与预检指纹</summary>
        <pre>{JSON.stringify(config.plan, null, 2)}</pre>
        <small>实验编号　{data.id}</small>
        <small>选股指纹　{data.selection_sha256}</small>
        <small>交易日历　{data.calendar_sha256}</small>
        <small>基准锚点　{data.anchor_sha256}</small>
      </details>
    </div>
  </section>
}

function Setup({ token, connected, choices }: Access & { choices: Spec[] }) {
  const [online, toggle] = useState(false)
  const { data: plan, fallback } = useResource<object>('validation/plan', token)
  const [draft, edit] = useState<string>()
  const [benchmark, choose] = useState('000300.SH')
  const [checked, setChecked] = useState<{ preview: Preview; body: object }>()
  const [authorized, consent] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')
  const review = useRef<HTMLDivElement>(null)
  useEffect(() => { if (checked) review.current?.scrollIntoView({ block: 'start' }) }, [checked])
  useEffect(() => { if (!connected) consent(false) }, [connected])

  function reset() {
    fail('')
    consent(false)
    setChecked(undefined)
  }
  async function preflight(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (busy || !connected) return
    reset()
    const form = new FormData(e.currentTarget)
    const strategies = form.getAll('strategy')
    if (!strategies.length || strategies.length > 12) return fail('请选择 1 至 12 个候选策略版本。')
    setBusy(true)
    try {
      const body = {
        source: online ? 'online' : 'sample', strategies, train_end: form.get('train_end'), end: form.get('end'),
        benchmark: online ? form.get('benchmark') : '000300.SH', extra_bps: Number(form.get('extra_bps')),
        ...(online ? { plan: JSON.parse(String(form.get('plan'))) } : {}),
      }
      const preview = await api<Preview>('lab/preflight', token, body)
      setChecked({ preview, body })
    } catch (problem) {
      fail(problem instanceof SyntaxError ? '选股计划的 JSON 格式有误，请检查括号和引号。' : failure(problem))
    } finally { setBusy(false) }
  }
  async function lock() {
    if (busy || !connected || !authorized || !checked) return
    setBusy(true)
    try {
      const saved = await api<Trial>('lab/lock', token,
        { ...checked.body, preflight_id: checked.preview.id, authorized: true })
      if (saved.id !== checked.preview.id) throw new Error('实验编号不一致，请重新预检。')
      if (review.current) location.hash = 'lab/' + saved.id
    } catch (problem) {
      reset()
      fail(failure(problem))
    } finally { setBusy(false) }
  }

  return <div className="lab-stack">
    <form className="panel" onSubmit={preflight} onChange={reset}>
      <fieldset className="lab-stack" disabled={busy}>
        <div className="lab-line"><h2>实验设置</h2>
          <div className="segments" role="group" aria-label="数据来源">
            {['合成样本', '在线数据'].map((name, i) => <button key={name} type="button"
              aria-pressed={online === !!i} onClick={() => { if (online !== !!i) { reset(); toggle(!!i) } }}>
              {name}</button>)}
          </div>
        </div>
        <p>{online ? '预检和锁定会查询交易日历及选股时已公开的数据。请核对历史成分、可得日和应有数量。'
          : '合成样本使用演示名单和沪深 300，选股日为 2025-01-09。结果仅用于验证流程。'}</p>
        <div role="group" aria-label="候选策略">
          <div className="lab-line"><strong>候选策略</strong><small>选择 1 至 12 个版本</small></div>
          <div className="lab-candidates">{choices.map(s => <label key={s.id}>
            <input name="strategy" type="checkbox" value={s.id} aria-label={strategy(s)}
              defaultChecked={s.version === 1 && ['one-down','three-down'].includes(s.name)} />
            {strategy(s)}
          </label>)}</div>
        </div>
        <div className="lab-grid">
          <label>训练截止日<input name="train_end" type="date" defaultValue="2025-01-17" required /></label>
          <label>样本外结束日<input name="end" type="date" defaultValue="2025-01-24" required /></label>
          <label>额外滑点 bp<input name="extra_bps" type="number" defaultValue={10} min={1} max={500} required /></label>
          {online && <label>基准指数<select name="benchmark" aria-label="基准指数" value={benchmark}
            onChange={e => choose(e.target.value)}>
            {Object.entries(indices).map(([code, label]) => <option value={code} key={code}>{label}</option>)}
          </select></label>}
        </div>
        {online && (fallback || <label>选股计划<textarea aria-label="选股计划" name="plan" rows={7} required spellCheck={false}
          value={draft ?? JSON.stringify(plan, null, 2)} onChange={e => edit(e.target.value)} /></label>)}
        <p>按不复权日线模拟次日开盘成交。额外滑点仅用于样本外压力测试，在每边原滑点上增加。1 bp 等于 0.01%。</p>
        <div className="lab-line lab-submit">
          <small>预检不保存结果，也不计算样本外收益。</small>
          <button className="action primary" disabled={!connected || (online && !plan)}>
            {busy && !checked ? <LoaderCircle /> : <ClipboardCheck />}运行预检</button>
        </div>
      </fieldset>
      {error && <p className="problem" role="alert">{error}</p>}
    </form>
    {checked && <div className="lab-stack" ref={review}>
      <Snapshot data={checked.preview} />
      <div className="panel lab-line">
        <label><input type="checkbox" disabled={!connected || busy} checked={authorized} onChange={e => consent(e.target.checked)} />
          已核对实验参数与样本外区间</label>
        <button className="action primary" disabled={!connected || !authorized || busy} onClick={lock}>
          <LockKeyhole />锁定实验</button>
      </div>
    </div>}
  </div>
}

function Comparison({ rows, winner }: { rows: Row[]; winner?: Version }) {
  return <div className="lab-table" tabIndex={0}>
    <table aria-label={winner ? '训练策略比较' : '样本外成本比较'}>
      <thead><tr>{[winner ? '候选版本' : '成本情景', '收益', '基准收益', '超额（百分点）', '最大回撤', '成交笔数',
        '费用（元）', '滑点（元）', '拒单', '取消', '顺延天数', '期末待执行'].map(k => <th key={k}>{k}</th>)}</tr></thead>
      <tbody>{rows.map(row => <tr key={strategy(row) + '/' + row.extra_bps}>
        <th scope="row">{winner ? <>
          {strategy(row)}{strategy(row) === strategy(winner) && <b>胜出</b>}
        </> : row.extra_bps ? '每边加 ' + row.extra_bps + ' bp' : '原始成本'}</th>
        <td>{signed(row.return_pct)}</td><td>{signed(row.benchmark_pct)}</td>
        <td>{signed(row.excess_return_pp, '')}</td><td>{row.max_drawdown_pct}%</td><td>{row.fills}</td>
        <td>{amount(row.fees)}</td><td>{amount(row.slippage)}</td>
        <td>{row.rejections}</td><td>{row.cancellations}</td><td>{row.deferred_sessions}</td><td>{row.pending}</td>
      </tr>)}</tbody>
    </table>
  </div>
}

function Regimes({ rows }: { rows: Regime[] }) {
  const scale = Math.max(...rows.map(r => Math.abs(r.excess_return_pp ?? 0))) || 1
  return <section className="panel lab-stack">
    <div className="lab-line"><h2>市场阶段</h2><small>样本外 · 原始成本</small></div>
    <div className="lab-regimes">
      {rows.map(r => {
        const excess = r.excess_return_pp
        const width = 50 * Math.abs(excess ?? 0) / scale
        return <article key={r.kind}>
          <div className="lab-line">
            <strong>{{up: '上行', flat: '震荡', down: '下行'}[r.kind]}</strong>
            <small>{r.days} 个交易日</small>
          </div>
          <div className="lab-bar" aria-hidden="true">
            {excess != null && <span style={{ width: width + '%', left: (excess < 0 ? 50 - width : 50) + '%' }} />}
          </div>
          <strong>超额 {signed(excess, ' 个百分点')}</strong>
          <small>组合 {signed(r.return_pct)}　基准 {signed(r.benchmark_pct)}</small>
        </article>
      })}
    </div>
    <p>按前一交易日的基准涨跌幅分组。超过 0.5% 为上行，低于 −0.5% 为下行，其余为震荡。
      每组分别连乘对应交易日的收益，横条以零为中心显示超额收益。分组可能跨越不连续的日期，缺少样本显示 —。</p>
  </section>
}

function Report({ data, result }: { data: Trial; result: Outcome }) {
  const [base, stress] = result.scenarios
  const delta = Number((stress.return_pct - base.return_pct).toFixed(6))
  return <>
    <section className="panel lab-stack">
      <div className="lab-line"><h2>样本外表现</h2>
        <strong>{strategy(result.winner)}</strong></div>
      <p>{origin(data.config)} · {data.test_start} 至 {data.config.end} · {data.test_sessions} 个交易日</p>
      <div className="trace-metrics">
        <div>组合收益<strong>{signed(base.return_pct)}</strong></div>
        <div>{indices[data.config.benchmark]} 收益<strong>{signed(base.benchmark_pct)}</strong></div>
        <div>超额（百分点）<strong>{signed(base.excess_return_pp, '')}</strong></div>
        <div>最大回撤<strong>{base.max_drawdown_pct}%</strong></div>
      </div>
      {!!result.warnings.length && <ul className="lab-notes">
        {result.warnings.map((w, i) => <li key={i}>{w}</li>)}
      </ul>}
    </section>
    <section className="panel lab-stack">
      <h2>成本敏感性</h2>
      <p>固定训练胜出版本，每边额外增加 {stress.extra_bps} bp 滑点后，样本外收益变化
        <strong> {signed(delta, ' 个百分点')}</strong>。压力测试不参与选优。</p>
      <Comparison rows={result.scenarios} />
    </section>
    <Regimes rows={result.regimes} />
    <section className="panel lab-stack">
      <div className="lab-line"><h2>训练期比较</h2>
        <small>{data.train_start} 至 {data.config.train_end} · {data.train_sessions} 个交易日</small>
      </div>
      <p>按原始成本比较各版本，先看收益，再看最大回撤。样本外仅运行胜出版本。</p>
      <Comparison rows={result.training} winner={result.winner} />
      <details><summary>查看运行指纹</summary>
        <small>训练冻结　{result.frozen_sha256}</small>
        <small>基线验证　{result.run_sha256}</small>
      </details>
    </section>
  </>
}

function Detail({ id, token, connected, discuss }: Omit<Props, 'route'> & { id: string }) {
  const { data, fallback } = useResource<Trial>('lab/' + id, token)
  const [completed, show] = useState<Trial>()
  const trial = completed ?? data
  const [authorized, consent] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')
  const header = useRef<HTMLDivElement>(null)
  useEffect(() => { if (!connected) consent(false) }, [connected])
  useEffect(() => { if (completed) header.current?.scrollIntoView({ block: 'start' }) }, [completed])

  async function run() {
    if (!connected || !authorized || busy) return
    setBusy(true)
    consent(false)
    fail('')
    try {
      const response = await api<Trial>('lab/' + id + '/run', token, { authorized: true })
      if (!response.result || response.id !== id) throw new Error('未收到对应的实验结果，请刷新页面核对。')
      show(response)
    } catch (problem) { fail(failure(problem)) }
    finally { setBusy(false) }
  }

  if (fallback || !trial) return fallback
  if (trial.id !== id) return <p className="problem" role="alert">实验编号不一致，请从实验记录重新打开。</p>
  return <div className="lab-stack">
    <div className="lab-line" ref={header}>
      <small><LockKeyhole /> {origin(trial.config)} · {id.slice(0, 8)} · {stamp(trial.updated)} 锁定</small>
      {trial.result && <button className="action primary" onClick={() => discuss('lab', id)}>
        <MessageCircle />讨论实验</button>}
    </div>
    {trial.result && <Report data={trial} result={trial.result} />}
    <Snapshot data={trial} />
    {!trial.result && <section className="panel lab-stack">
      <h2>已锁定，等待运行</h2>
      <p>仅使用此处锁定的策略和日期。在训练期选出一个版本，再计算样本外表现与成本影响。
        完成后在本机保存摘要，重复打开会复用原结果。</p>
      <div className="lab-line">
        <label><input type="checkbox" disabled={!connected || busy} checked={authorized} onChange={e => consent(e.target.checked)} />
          确认运行并保存结果</label>
        <button className="action primary" disabled={!connected || !authorized || busy} onClick={run}>
          {busy ? <LoaderCircle /> : <Play />}{busy ? '运行中…' : '运行实验'}</button>
      </div>
      {error && <p className="problem" role="alert">{error}</p>}
    </section>}
  </div>
}

function Home({ token, connected }: Access) {
  const { data, fallback } = useResource<Spec[]>('strategies', token)
  return <div className="lab-home">
    {fallback || (data?.length ? <Setup choices={data} token={token} connected={connected} />
      : <p>还没有候选版本。请先在<a href="#strategies">策略管理</a>中创建。</p>)}
    <History token={token} />
  </div>
}

export function Lab({ route, token, connected, discuss }: Props) {
  const id = route.match(/^lab\/([0-9a-f]{64})$/)?.[1]
  return <div className="lab">
    <div className="page-heading">
      <h1>策略实验室</h1>
      {route !== 'lab' && <a href="#lab"><ArrowLeft />返回实验室</a>}
    </div>
    {id ? <Detail id={id} token={token} connected={connected} discuss={discuss} />
      : route === 'lab' ? <Home token={token} connected={connected} /> : <p role="alert">实验地址无效。</p>}
  </div>
}
