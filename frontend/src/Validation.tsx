import { useEffect, useId, useRef, useState, type FormEvent } from 'react'
import { ArrowUpRight, ChartNoAxesCombined, LoaderCircle, Play } from 'lucide-react'
import { api } from './api'
import { MinuteComparison } from './MinuteComparison'
import './validation.css'

type Strategy = { id: string; name: string; version: number }
export type NavPoint = { date: string; nav: number; benchmark?: number }
type Order = {
  symbol: string; date: string; signal_date: string; side: string; status: string; reason?: string; trigger?: string
  price: number | null; quantity: number; fees: number; cash_after: number; shares_after: number
  commission: number; transfer_fee: number; sell_tax: number; slippage: number
}
type Trace = {
  phase: 'single' | 'training' | 'out_of_sample'; name: string; version: number
  curve: NavPoint[]; orders: Order[]; excess_return_pp?: number
  metrics: { return_pct: number; max_drawdown_pct: number; final_equity: number }
}
export type ValidationResult = {
  id: string; saved: boolean; traces: Trace[]
  summary: { benchmark?: string; symbol?: string; warnings?: string[] }
}
const benchmarks: Record<string, string> = {
  '000300.SH': '沪深 300', '000905.SH': '中证 500', '000852.SH': '中证 1000', '000001.SH': '上证综指',
}
const amount = (value?: number | null) => value == null ? '—' : value.toLocaleString('zh-CN', {
  maximumFractionDigits: 2, minimumFractionDigits: 2,
})
const label = (strategy: Pick<Strategy, 'name' | 'version'>) => strategy.name + ' · v' + strategy.version

/** Daily marks in execution order. No interpolation over missing sessions. */
export function NavChart({ points, benchmark, name = '策略' }: {
  points: NavPoint[]; benchmark?: string; name?: string
}) {
  const ref = useRef<SVGSVGElement>(null)
  const gradient = useId()
  const [width, setWidth] = useState(800)
  const [selected, select] = useState<number>()
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(220, entry.contentRect.width)))
    if (ref.current) observer.observe(ref.current)
    return () => observer.disconnect()
  }, [])
  if (!points.length) return <p>区间内没有净值记录。</p>
  const left = 60, right = width - 14, top = 15, bottom = width < 480 ? 185 : 225
  const end = points.length - 1
  const index = Math.min(selected ?? end, end)
  const point = points[index]
  const hasIndex = points.every(p => p.benchmark != null)
  const values = points.flatMap(p => [p.nav, p.benchmark ?? p.nav])
  const low = Math.min(1, ...values), high = Math.max(1, ...values)
  const margin = Math.max((high - low) * 0.1, .0001)
  const floor = low - margin, span = high + margin - floor
  const x = (i: number) => left + (end ? i / end : 0.5) * (right - left)
  const y = (value: number) => bottom - (value - floor) / span * (bottom - top)
  const line = (series: 'nav' | 'benchmark') => points.map((p, i) =>
    (i ? 'L' : 'M') + x(i).toFixed(2) + ' ' + y(p[series]!).toFixed(2)).join(' ')
  const primary = line('nav')
  const ticks = Math.min(end, Math.max(1, Math.floor((right - left) / 112)))
  const move = (clientX: number) => {
    if (!ref.current) return
    const fraction = (clientX - ref.current.getBoundingClientRect().left - left) / (right - left)
    select(Math.max(0, Math.min(end, Math.round(fraction * end))))
  }
  const reference = benchmarks[benchmark ?? ''] ?? benchmark ?? '基准'
  const detail = point.date + ' ' + name + '净值 ' + point.nav.toFixed(6)
    + (hasIndex ? ' ' + reference + ' ' + point.benchmark!.toFixed(6) : '')

  return <div className="nav-chart">
    <div className="nav-legend">
      <time>{point.date}</time>
      <span>{name}净值 <b>{point.nav.toFixed(6)}</b></span>
      {hasIndex && <span className="benchmark">{reference} <b>{point.benchmark!.toFixed(6)}</b></span>}
    </div>
    <svg role="slider" aria-label="净值曲线" tabIndex={0} ref={ref}
      aria-valuemin={0} aria-valuemax={end} aria-valuenow={index} aria-valuetext={detail}
      width="100%" height={bottom + 38} onPointerMove={event => move(event.clientX)}
      onPointerDown={event => move(event.clientX)} onKeyDown={event => {
        const keys: Record<string, number> = {
          ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: end,
        }
        if (Object.hasOwn(keys, event.key)) {
          event.preventDefault()
          select(Math.max(0, Math.min(end, keys[event.key])))
        }
      }}>
      <defs><linearGradient id={gradient} x1="0" x2="0" y1="0" y2="1">
        <stop stopColor="#138f78" stopOpacity=".16" /><stop offset="1" stopColor="#138f78" stopOpacity="0" />
      </linearGradient></defs>
      {[0, 1, 2, 3, 4].map(i => {
        const level = floor + span * i / 4
        return <g key={i}>
          <line x1={left} x2={right} y1={y(level)} y2={y(level)} stroke="#e7eeec" />
          <text x={left - 10} y={y(level) + 4} textAnchor="end">{level.toFixed(span < .01 ? 5 : 3)}</text>
        </g>
      })}
      {Array.from({ length: ticks + 1 }, (_, i) => {
        const idx = ticks ? Math.round(i / ticks * end) : 0
        return <text key={idx} x={x(idx)} y={bottom + 25}
          textAnchor={!ticks ? 'middle' : i === 0 ? 'start' : i === ticks ? 'end' : 'middle'}>
          {points[idx].date}
        </text>
      })}
      <path d={primary + ' L' + x(end) + ' ' + bottom + ' L' + x(0) + ' ' + bottom + 'Z'} fill={'url(#' + gradient + ')'} />
      {hasIndex && <path d={line('benchmark')} fill="none" stroke="#738ab8" strokeWidth="2" strokeDasharray="6 4" />}
      <path d={primary} stroke="var(--teal)" strokeWidth="2.4" fill="none" strokeLinejoin="round" />
      <line x1={x(index)} x2={x(index)} y1={top} y2={bottom} stroke="#92a3a2" strokeDasharray="3 3" />
      {hasIndex && <circle cx={x(index)} cy={y(point.benchmark!)} r="4" fill="#738ab8" stroke="white" strokeWidth="2" />}
      <circle cx={x(index)} cy={y(point.nav)} r="5" fill="var(--teal)" stroke="white" strokeWidth="2" />
    </svg>
  </div>
}

const reasons: Record<string, string> = {
  suspended: '停牌', no_volume: '零成交量', insufficient_cash: '资金不足', limit_up: '涨停',
  limit_down: '跌停', t_plus_one: 'T+1 限制', already_in_position: '已有持仓', no_position: '无持仓',
}
const triggers: Record<string, string> = {
  entry: '入场条件', exit: '普通退出', stop_loss: '止损', take_profit: '止盈',
}

export function Orders({ orders }: { orders: Order[] }) {
  return <div className="trade-details">
    <h2>交易明细</h2>
    {!orders.length ? <p>此区间没有委托记录。</p> :
      <div className="trade-scroll" tabIndex={0}>
        <table aria-label="交易明细">
          <thead><tr>{['执行日', '信号日', '证券', '方向', '状态', '价格（元）', '数量（股）', '费用（元）',
            '剩余现金（元）', '持仓（股）', '佣金', '过户费', '卖出税', '滑点成本'].map(k => <th key={k}>{k}</th>)}</tr></thead>
          <tbody>{orders.map((o, i) => <tr key={i}>
            <td>{o.date}</td><td>{o.signal_date}</td><td>{o.symbol}</td>
            <td className={o.side === 'buy' ? 'rise' : 'fall'}>{o.side === 'buy' ? '买入' : '卖出'}
              {o.trigger && ' · ' + (triggers[o.trigger] ?? o.trigger)}</td>
            <td>{o.status === 'filled' ? '成交' : o.status === 'deferred' ? '顺延' : o.status === 'cancelled' ? '取消' : '拒单'}
              {o.reason && ' · ' + (reasons[o.reason] ?? o.reason)}</td>
            <td>{amount(o.price)}</td><td>{o.quantity}</td><td>{amount(o.fees)}</td>
            <td>{amount(o.cash_after)}</td><td>{o.shares_after}</td>
            {[o.commission, o.transfer_fee, o.sell_tax, o.slippage].map((v, j) => <td key={j}>{amount(v)}</td>)}
          </tr>)}</tbody>
        </table>
      </div>}
  </div>
}

export function ValidationTraces({ traces, benchmark }: { traces: Trace[]; benchmark?: string }) {
  const [index, select] = useState(() => Math.max(0, traces.findIndex(t => t.phase === 'out_of_sample')))
  const trace = traces[index]
  if (!trace) return null
  const { metrics, phase } = trace
  return <div className="panel validation-traces">
    <div className="trace-heading">
      <h2>净值走势</h2>
      {phase !== 'single' && <div className="segments">
        <button aria-pressed={phase === 'training'} onClick={() => select(traces.findIndex(t => t.phase === 'training'))}>训练期</button>
        <button aria-pressed={phase === 'out_of_sample'} onClick={() => select(traces.findIndex(t => t.phase === 'out_of_sample'))}>样本外</button>
      </div>}
      {phase === 'training' ? <select aria-label="训练期策略" value={index} onChange={e => select(+e.target.value)}>
        {traces.map((t, i) => t.phase === phase && <option key={i} value={i}>{label(t)}</option>)}
      </select> : <span>{label(trace)}</span>}
    </div>
    <div className="trace-metrics">
      <div>区间收益<strong className={metrics.return_pct > 0 ? 'rise' : 'fall'}>{metrics.return_pct.toFixed(4)}%</strong></div>
      <div>最大回撤<strong>{metrics.max_drawdown_pct.toFixed(4)}%</strong></div>
      <div>期末权益（元）<strong>{amount(metrics.final_equity)}</strong></div>
      {trace.excess_return_pp != null
        ? <div>超额收益（百分点）<strong>{trace.excess_return_pp.toFixed(4)}</strong></div>
        : <div>成交笔数<strong>{trace.orders.filter(o => o.status === 'filled').length}</strong></div>}
    </div>
    <NavChart key={index} points={trace.curve} benchmark={benchmark} name={phase === 'single' ? '策略' : '组合'} />
    <Orders orders={trace.orders} />
  </div>
}

export function Validation({ token, open }: { token: string; open: (id: string) => void }) {
  const [strategies, setStrategies] = useState<Strategy[]>([])
  const [template, setTemplate] = useState('')
  const [portfolio, setPortfolio] = useState(false)
  const [online, setOnline] = useState(false)
  const [error, fail] = useState('')
  const [result, setResult] = useState<ValidationResult>()
  const [running, setRunning] = useState(false)
  const [attempt, refresh] = useState(0)

  useEffect(() => {
    let stale = false
    fail('')
    api<Strategy[]>('strategies', token).then(data => {
      if (!stale) setStrategies(data)
    }).catch(e => { if (!stale) fail(e.message) })
    return () => { stale = true }
  }, [token, attempt])

  useEffect(() => {
    if (!online || !portfolio || template) return
    let stale = false
    api<object>('validation/plan', token).then(data => {
      if (!stale) setTemplate(JSON.stringify(data, null, 2))
    }).catch(e => { if (!stale) fail(e.message) })
    return () => { stale = true }
  }, [token, online, portfolio, template, attempt])

  function reset() {
    fail('')
    setResult(undefined)
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (running) return
    reset()
    const values = new FormData(event.currentTarget)
    const chosen = values.getAll('strategy')
    if (!chosen.length) return fail('请至少选择一个策略版本')
    setRunning(true)
    try {
      const scope = !online ? {} : portfolio ? {
        plan: JSON.parse(String(values.get('plan'))), train_end: values.get('train_end'),
        end: values.get('end'), benchmark: values.get('benchmark'),
      } : { symbol: values.get('symbol'), start: values.get('start'), end: values.get('end') }
      const data = await api<ValidationResult>('validation', token, {
        mode: portfolio ? 'portfolio' : 'single', source: online ? 'online' : 'sample',
        strategies: chosen, save: values.has('save'), ...scope,
      })
      setResult(data)
    } catch (e) {
      fail(e instanceof SyntaxError ? '选股计划 JSON 格式错误，请检查括号与引号。'
        : e instanceof TypeError ? '连接失败，请检查本地服务后重试。' : (e as Error).message)
    } finally {
      setRunning(false)
    }
  }

  const defaultStrategy = strategies.find(s => s.name === 'three-down' && s.version === 1) ?? strategies[0]
  const waiting = !strategies.length || (portfolio && online && !template)
  return <div className="validation">
    <div className="page-heading"><h1>历史验证</h1><a href="#lab">高级验证 · 策略实验室</a></div>
    <MinuteComparison token={token} />
    <form className="panel validation-form" onSubmit={submit} onChange={reset}>
      <h2>日线与样本外验证</h2>
      <fieldset disabled={running}>
        <div className="validation-choices">
          <div className="segments" role="group" aria-label="验证方式">
            {['单股回测', '组合验证'].map((text, i) => <button key={text} type="button"
              aria-pressed={portfolio === !!i} onClick={() => { reset(); setPortfolio(!!i) }}>{text}</button>)}
          </div>
          <div className="segments" role="group" aria-label="数据来源">
            {['合成样本', '在线数据'].map((text, i) => <button key={text} type="button"
              aria-pressed={online === !!i} onClick={() => { reset(); setOnline(!!i) }}>{text}</button>)}
          </div>
        </div>
        {strategies.length > 0 && (portfolio
          ? <div className="candidate-list" role="group" aria-label="候选策略">
              {strategies.map(s => <label key={s.id}><input type="checkbox" name="strategy" value={s.id}
                defaultChecked={s.id === defaultStrategy.id || (s.name === 'one-down' && s.version === 1)} />
                {label(s)}</label>)}
            </div>
          : <label className="strategy-picker">策略版本
              <select name="strategy" defaultValue={defaultStrategy.id} aria-label="策略版本">
                {strategies.map(s => <option key={s.id} value={s.id}>{label(s)}</option>)}
              </select>
            </label>)}
        {online ? <div key={portfolio ? 'portfolio' : 'single'} className="validation-inputs">
          {portfolio ? <>
            <label>基准指数<select name="benchmark">{Object.entries(benchmarks).map(([id, name]) =>
              <option value={id} key={id}>{name}</option>)}</select></label>
            <label>训练截止日<input type="date" name="train_end" required defaultValue="2025-01-17" /></label>
          </> : <>
            <label>证券代码<input name="symbol" defaultValue="600036.SH" required /></label>
            <label>开始日期<input type="date" name="start" required defaultValue="2025-01-06" /></label>
          </>}
          <label>结束日期<input type="date" name="end" required defaultValue={portfolio ? '2025-01-24' : '2025-01-17'} /></label>
          {portfolio && template && <label className="validation-plan">选股计划 JSON
            <textarea name="plan" required rows={9} defaultValue={template} spellCheck={false} />
            <small>模板股票池仅供演示。请核实历史成员、资料可得日、选股日和训练区间后再运行。</small>
          </label>}
        </div> : <p>使用内置合成数据验证流程，结果不代表真实市场表现。</p>}
        <div className="validation-run">
          <label><input type="checkbox" name="save" />保存结果</label>
          <button className="action primary" disabled={waiting || running}>
            {running ? <><LoaderCircle className="spin" />验证中…</> : <><Play />运行验证</>}
          </button>
        </div>
      </fieldset>
      {error && <div role="alert" className="problem">{error}
        {waiting && <button onClick={() => refresh(n => n + 1)} type="button">重新加载</button>}
      </div>}
    </form>
    {result ? <>
      <div className="validation-outcome">
        <span>{online ? '在线数据' : '合成样本'}{result.summary.symbol && ' · ' + result.summary.symbol}
          {result.saved ? ' · 已保存' : ' · 仅预览'}</span>
        {result.saved && <button onClick={() => open(result.id)}>打开成果<ArrowUpRight /></button>}
      </div>
      <ValidationTraces traces={result.traces} benchmark={result.summary.benchmark} />
      {result.summary.warnings?.map((warning, i) => <p key={i}>{warning}</p>)}
    </> : !running && <div className="validation-placeholder">
        <ChartNoAxesCombined /><span>{portfolio ? '运行后可分别查看训练期与样本外的收益、基准和交易。'
          : '运行后可查看策略净值、回撤和逐笔交易。'}</span>
      </div>}
  </div>
}
