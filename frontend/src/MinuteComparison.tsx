import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ChartNoAxesCombined } from 'lucide-react'
import { api } from './api'
import type { MinuteStrategy } from './MinuteStrategies'
import './minute-comparison.css'

type Point = { time: string; equity: number }
type Trace = {
  strategy: MinuteStrategy; curve: Point[]
  orders: { status: string; reason: string | null }[]
  metrics: { final_equity: number; return_pct: number; fees: number; fills: number; max_drawdown_pct: number }
}
type Comparison = {
  symbols: string[]; source: 'sample' | 'online'; start: string; end: string
  cash: number; warnings: string[]; traces: Trace[]
}
const palette = ['#087e70', '#3459b8', '#c16527', '#8741a6', '#b83c65', '#517b2c', '#53697b', '#956c05']
const label = (s: MinuteStrategy) => s.name + ' · v' + s.version
const pct = (n: number) => (n > 0 ? '+' : '') + n.toFixed(2) + '%'
const money = (n: number) => n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const message = (e: unknown) => e instanceof Error && !(e instanceof TypeError)
  ? e.message : '连接失败，请检查本地服务。'

function CumulativeChart({cash, traces}: Comparison) {
  const canvas = useRef<SVGSVGElement>(null)
  const [width, resize] = useState(800)
  const [cursor, move] = useState<number>()
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => resize(entry.contentRect.width))
    if (canvas.current) observer.observe(canvas.current)
    return () => observer.disconnect()
  }, [])
  // Use actual bar-end times on a shared exchange clock. Overnight and lunch closures have no bars.
  const stamps = [...new Set(traces.flatMap(t => t.curve.map(p => p.time)))].sort()
  const days = [...new Set(stamps.map(t => t.slice(0,10)))]
  const left = 62, right = Math.max(width - 8, left + 1), top = 14, bottom = width < 480 ? 180 : 220
  const x = (time: string) => {
    const h = Number(time.slice(11,13)), minute = Number(time.slice(14,16))
    const elapsed = days.indexOf(time.slice(0,10)) * 240 + h * 60 + minute - (h < 13 ? 570 : 660)
    return left + (right - left) * elapsed / (days.length * 240)
  }
  const rate = (p: Point) => (p.equity / cash - 1) * 100
  const values = traces.flatMap(t => t.curve.map(rate))
  const low = Math.min(0, ...values), high = Math.max(0, ...values)
  const pad = Math.max((high - low) * .1, .02)
  const y = (v: number) => top + (bottom - top) * (high + pad - v) / (high - low + 2 * pad)
  const index = cursor ?? stamps.length - 1
  const selected = stamps[index]
  const legend = traces.map(t => {
    const point = t.curve.find(p => p.time === selected)
    return label(t.strategy) + ' ' + (point ? pct(rate(point)) : '—')
  })
  function pick(clientX: number) {
    if (!canvas.current) return
    const position = clientX - canvas.current.getBoundingClientRect().left
    move(stamps.reduce((best, t, i) => Math.abs(x(t) - position) < Math.abs(x(stamps[best]) - position) ? i : best, 0))
  }
  return <div className="minute-plot">
    <div className="minute-legend"><time>{selected.slice(0,16).replace('T',' ')}</time>
      {legend.map((entry, i) => <span key={i} style={{borderColor: palette[i]}}>{entry}</span>)}
    </div>
    <svg ref={canvas} role="slider" aria-label="累计收益比较" tabIndex={0} width="100%" height={bottom + 33}
      aria-valuemin={0} aria-valuemax={stamps.length - 1} aria-valuenow={index}
      aria-valuetext={selected + ' ' + legend.join('，')} onPointerDown={e => pick(e.clientX)}
      onPointerMove={e => pick(e.clientX)} onKeyDown={e => {
        const keys: Record<string, number> = { ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: stamps.length - 1 }
        if (Object.hasOwn(keys, e.key)) {
          e.preventDefault()
          move(Math.max(0, Math.min(stamps.length - 1, keys[e.key])))
        }
      }}>
      {[0,1,2,3,4].map(i => {
        const value = low - pad + (high - low + 2 * pad) * i / 4
        return <g key={i}>
          <line x1={left} x2={right} y1={y(value)} y2={y(value)} stroke="#e3eeeb" />
          <text x={left - 8} y={y(value) + 4} textAnchor="end">{value.toFixed(2)}%</text>
        </g>
      })}
      <line x1={left} x2={right} y1={y(0)} y2={y(0)} stroke="#acbdba" />
      {traces.map((t, i) => <path key={t.strategy.id} className="minute-line" fill="none" stroke={palette[i]}
        strokeWidth={2} strokeLinejoin="round" d={'M' + left + ' ' + y(0) + t.curve.map(p =>
          'H' + x(p.time).toFixed(2) + 'V' + y(rate(p)).toFixed(2)).join('')} />)}
      <line x1={x(selected)} x2={x(selected)} y1={top} y2={bottom} stroke="#53697b" strokeDasharray="3 3" />
      <text x={left} y={bottom+22}>{days[0].slice(5)} 09:30</text>
      <text x={right} y={bottom+22} textAnchor="end">{days.at(-1)!.slice(5)} 15:00</text>
    </svg>
    <p>横轴为上海交易时间，休市时段折叠。曲线在周期结束时更新，横线沿用上次结果，「—」表示该时刻没有新结算。</p>
  </div>
}

const reasons: Record<string, string> = {
  suspended: '停牌或零成交', insufficient_cash: '资金不足', limit_up: '涨停', limit_down: '跌停', t_plus_one: 'T+1 限制',
}

function Statistics({trace, index}: {trace: Trace; index: number}) {
  const { strategy: s, metrics: m, orders } = trace
  const issues = new Map<string, number>()
  for (const order of orders) {
    if (order.status === 'filled') continue
    const reason = (order.status === 'deferred' ? '顺延' : '拒单') + ' · ' + (reasons[order.reason ?? ''] ?? order.reason ?? '其他')
    issues.set(reason, (issues.get(reason) ?? 0) + 1)
  }
  return <article style={{borderColor: palette[index]}}>
    <h3>{label(s)} <strong>{pct(m.return_pct)}</strong></h3>
    <p>期末 {money(m.final_equity)} 元 · 最大回撤 {m.max_drawdown_pct.toFixed(2)}%</p>
    <p>成交 {m.fills} 笔 · 费用 {money(m.fees)} 元</p>
    {issues.size > 0 && <p>{[...issues].map(([name,count]) => name + ' ' + count + ' 次').join('，')}</p>}
    <details><summary>参数与成本</summary><p>{s.interval} 分钟 · EMA {s.fast} / {s.slow}</p>
      <p>佣金 {s.commission_bps} bp，最低 {s.minimum_commission} 元，卖出税 {s.sell_tax_bps} bp，
        过户费 {s.transfer_bps} bp，滑点 {s.slippage_bps} bp。滑点已计入成交价格。</p></details>
  </article>
}

export function MinuteComparison({token}: {token: string}) {
  const [strategies, list] = useState<MinuteStrategy[]>()
  const [grouped, group] = useState(false)
  const [groups, populate] = useState<string[]>()
  const [online, source] = useState(false)
  const [running, busy] = useState(false)
  const [result, display] = useState<Comparison>()
  const [error, fail] = useState('')
  const [loadError, report] = useState('')
  const [attempt, reload] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    report('')
    const read = async () => {
      try {
        if (!strategies) list(await api<MinuteStrategy[]>('minute-strategies', token, undefined, controller.signal))
        if (grouped) {
          const rows = await api<{groups?: string[]}[]>('watch', token, undefined, controller.signal)
          populate(rows.length ? [...new Set(['全部', ...rows.flatMap(r => r.groups?.length ? r.groups : ['未分组'])])] : [])
        }
      } catch (e) {
        if (!controller.signal.aborted) report(message(e))
      }
    }
    void read()
    return () => controller.abort()
  }, [token, grouped, attempt])

  function reset() {
    display(undefined)
    fail('')
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (running) return
    reset()
    const fields = new FormData(event.currentTarget)
    const versions = fields.getAll('minute')
    if (!versions.length || versions.length > 8) return fail('请选择 1 至 8 个盘中策略版本。')
    busy(true)
    try {
      display(await api<Comparison>('minute-validation', token, {
        strategies: versions, cash: Number(fields.get('cash')), source: online ? 'online' : 'sample',
        ...(grouped ? { group: fields.get('group') } : { symbol: String(fields.get('symbol')).trim() }),
        ...(online && {start: fields.get('start'), end: fields.get('end')}),
      }))
    } catch (e) { fail(message(e)) }
    finally { busy(false) }
  }
  return <section className="minute-comparison panel">
    <h2>盘中策略比较</h2>
    <form onSubmit={submit} onChange={reset}>
      <fieldset disabled={running}>
        <div className="validation-inputs">
          <label>回测范围<select aria-label="盘中回测范围" onChange={e => { populate(undefined); group(e.target.value === 'group') }}>
            <option value="symbol">单只股票</option><option value="group">自选组</option>
          </select></label>
          {grouped ? <label>回测自选组<select aria-label="回测自选组" name="group" required>
            <option value="">{!groups ? '正在读取…' : groups.length ? '选择分组' : '请先添加自选股'}</option>
            {groups?.map(name => <option key={name}>{name}</option>)}
          </select></label> : <label>回测股票代码<input name="symbol" required maxLength={9} defaultValue="600519.SH" /></label>}
          <label>每个策略本金（元）<input name="cash" type="number" min="0.01" max="1000000000000" step="0.01"
            defaultValue="1000000" required /></label>
          <label>盘中数据来源<select aria-label="盘中数据来源" onChange={e => source(e.target.value === 'online')}>
            <option value="sample">合成样本</option><option value="online">在线分钟行情</option>
          </select></label>
          {online && <>
            <label>分钟开始日<input type="date" name="start" required /></label>
            <label>分钟结束日<input type="date" name="end" required /></label>
          </>}
        </div>
        <div className="candidate-list" role="group" aria-label="比较策略版本">
          {strategies?.map(s => <label key={s.id}><input type="checkbox" name="minute" value={s.id}
            aria-label={'比较 ' + label(s)} defaultChecked={['ema-5m','ema-15m'].includes(s.name) && s.version === 1} />
            {label(s)} · {s.interval} 分钟</label>)}
        </div>
        <div className="validation-run">
          <p>{online ? '仅使用完整交易日，每档最多读取近期 640 条。' : '三日合成样本仅演示流程。'}
            {grouped && '按当前分组回放，组内共用本金。'}</p>
          <button className="action primary" disabled={!strategies?.length || (grouped && !groups?.length)}>
            <ChartNoAxesCombined />{running ? '计算中…' : '比较盘中策略'}
          </button>
        </div>
      </fieldset>
    </form>
    {loadError && <div role="alert" className="problem">{loadError}
      <button onClick={() => reload(n => n + 1)}>重新读取</button></div>}
    {error && <div role="alert" className="problem">{error}</div>}
    {result && <div className="minute-outcome">
      <h2>累计收益</h2>
      <p>{result.source === 'sample' ? '合成样本' : '在线行情'} · {result.start} 至 {result.end} ·
        本金 {money(result.cash)} 元 · {result.symbols.join('、')}</p>
      <CumulativeChart {...result} />
      <div className="minute-statistics">{result.traces.map((t,i) =>
        <Statistics key={t.strategy.id} trace={t} index={i} />)}</div>
      {result.warnings.map((text,i) => <p key={i}>{text}</p>)}
    </div>}
  </section>
}
