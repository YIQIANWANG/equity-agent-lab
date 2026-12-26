import { useState, type ReactNode } from 'react'
import './strategies.css'

type Cross = { fast: number; slow: number }
export type Spec = {
  id: string; name: string; version: number; schema_version: number
  initial_cash: number; position_pct: number; costs: Record<string, number>
  entry: { consecutive_down?: number; rsi_below?: {period: number; threshold: number}; sma_cross_above?: Cross }
  exit: { holding_days?: number; sma_cross_below?: Cross }
  market?: { index?: string; above_sma?: number }
  universe?: { source?: string; known_on?: string; symbols?: string[] }
  factors?: { lookback?: number; min_pct?: number; max_pct?: number }
  risk?: { stop_loss_pct?: number; take_profit_pct?: number; max_position_pct?: number }
  execution?: { timing: 'next_open'; on_blocked: 'defer' | 'cancel' }
}

const indices: Record<string, string> = {
  '000300.SH': '沪深 300', '000905.SH': '中证 500', '000852.SH': '中证 1000', '000001.SH': '上证综指',
}
const costs: Record<string, string> = {
  commission_bps: '佣金 bp', minimum_commission: '最低佣金 ¥', sell_tax_bps: '卖出税 bp',
  transfer_bps: '过户费 bp', slippage_bps: '滑点 bp',
}
const priority = '空仓时需同时满足所有入场条件。持仓时先检查止损、止盈，再检查普通退出条件，命中任一项只卖出一次。'

export function StrategyRules({ spec }: { spec: Omit<Spec, 'id'> }) {
  const { market, universe, factors, risk, execution, entry, exit, costs: fee } = spec
  const { consecutive_down: n, rsi_below: r, sma_cross_above: up } = entry
  const { holding_days: h, sma_cross_below: down } = exit
  const rows = {
    市场环境: market?.index ? indices[market.index] + '收盘高于 ' + market.above_sma + ' 日均线' : '不限指数走势',
    股票池: universe?.symbols ? universe.source + ' · ' + universe.known_on + ' 可得 · ' + universe.symbols.join('、') : '不限代码',
    因子: factors?.lookback ? factors.lookback + ' 日动量' + [
      factors.min_pct != null && ' ≥ ' + factors.min_pct + '%',
      factors.max_pct != null && ' ≤ ' + factors.max_pct + '%',
    ].filter(Boolean).join(' 且') : '不筛选动量',
    入场: [n && '连续下跌 ' + n + ' 日', r && 'RSI(' + r.period + ') 低于 ' + r.threshold,
      up && '均线上穿 ' + up.fast + ' / ' + up.slow].filter(Boolean).join(' 且 '),
    退出: [h && '持有 ' + h + ' 日', down && '均线下穿 ' + down.fast + ' / ' + down.slow].filter(Boolean).join(' 或 '),
    仓位: '可用现金的 ' + spec.position_pct + '%，含买入费用',
    风控: [risk?.stop_loss_pct && '止损 ' + risk.stop_loss_pct + '%',
      risk?.take_profit_pct && '止盈 ' + risk.take_profit_pct + '%',
      risk?.max_position_pct && '仓位上限 ' + risk.max_position_pct + '%'].filter(Boolean).join(' · ') || '未设置',
    成交规则: '次日开盘，停牌或零量时' + (execution?.on_blocked === 'cancel' ? '取消' : '顺延')
      + '。佣金 ' + fee.commission_bps + ' bp，最低 ¥' + fee.minimum_commission
      + '，卖出税 ' + fee.sell_tax_bps + ' bp，过户费 ' + fee.transfer_bps + ' bp，滑点 ' + fee.slippage_bps + ' bp。',
  }
  return <>
    <dl className="strategy-rules">{Object.entries(rows).map(([name, value]) =>
      <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
    <p>{priority}</p>
  </>
}

function definition(form: HTMLFormElement, version: number) {
  const data = new FormData(form)
  const text = (key: string) => String(data.get(key) ?? '').trim()
  const num = (key: string) => text(key) ? Number(text(key)) : undefined
  const index = text('index'), above_sma = num('above_sma')
  const source = text('source'), known_on = text('known_on')
  const symbols = text('symbols').split(/[\s,，、]+/).filter(Boolean)
  const lookback = num('lookback'), min_pct = num('min_pct'), max_pct = num('max_pct')
  const consecutive_down = num('consecutive_down'), holding_days = num('holding_days')
  const period = num('period'), threshold = num('threshold')
  const position_pct = num('position_pct'), max_position_pct = num('max_position_pct')

  if (!!index !== !!above_sma) throw new Error('市场指数与指数均线天数需同时填写。')
  if ((source || known_on || text('symbols')) && !(source && known_on && symbols.length)) {
    throw new Error('限制股票池时请填写名单来源、可得日和股票代码。')
  }
  if (!!lookback !== (min_pct != null || max_pct != null)) throw new Error('请填写动量天数及至少一项动量界限。')
  if (min_pct != null && max_pct != null && min_pct > max_pct) throw new Error('动量下限不能高于动量上限。')
  if (lookback && consecutive_down && lookback <= consecutive_down && min_pct != null && min_pct >= 0) {
    throw new Error('连跌覆盖整个动量窗口，动量下限不能设为非负数。')
  }
  if (position_pct && max_position_pct && position_pct > max_position_pct) throw new Error('目标仓位不能高于仓位上限。')
  if (!!period !== (threshold != null)) throw new Error('RSI 周期与阈值需同时填写。')
  if (threshold === 0) throw new Error('RSI 不会低于 0，请提高阈值。')

  function cross(side: 'above' | 'below') {
    const fast = num(side + '_fast'), slow = num(side + '_slow')
    if (!fast && !slow) return
    if (!fast || !slow || fast >= slow) {
      throw new Error((side === 'above' ? '上穿' : '下穿') + '均线需同时填写快线和慢线，且快线天数应小于慢线天数。')
    }
    return { fast, slow }
  }
  const sma_cross_above = cross('above'), sma_cross_below = cross('below')
  if (!consecutive_down && !period && !sma_cross_above) throw new Error('至少设置一项入场条件。')
  if (!holding_days && !sma_cross_below) throw new Error('至少设置一项退出条件。')
  return {
    schema_version: 2, name: text('name'), version, initial_cash: num('initial_cash'), position_pct,
    market: index ? { index, above_sma } : {},
    universe: source ? { source, known_on, symbols } : {},
    factors: lookback ? { lookback, min_pct, max_pct } : {},
    entry: { consecutive_down, rsi_below: period ? { period, threshold } : undefined, sma_cross_above },
    exit: { holding_days, sma_cross_below },
    risk: { stop_loss_pct: num('stop_loss_pct'), take_profit_pct: num('take_profit_pct'), max_position_pct },
    execution: { timing: 'next_open', on_blocked: text('on_blocked') },
    costs: Object.fromEntries(Object.keys(costs).map(key => [key, num(key)])),
  }
}

type Sources = { initial: Spec; items: Spec[] }
function ComponentFields({ name, initial, items, children }: Sources & {
  name: string; children: (s: Spec) => ReactNode
}) {
  const [source, setSource] = useState({ spec: initial, revision: 0 })
  return <section className="strategy-part">
    <div className="bar">
      <h3>{name}</h3>
      <select aria-label={'复用' + name} value="" onChange={e => {
        const spec = items.find(row => row.id === e.target.value)
        if (spec) setSource({ spec, revision: source.revision + 1 })
      }}>
        <option value="" disabled>从版本复用</option>
        {items.map(s => <option key={s.id} value={s.id}>{s.name} · v{s.version}</option>)}
      </select>
    </div>
    {source.revision > 0 && <small role="status">已复制 {source.spec.name} · v{source.spec.version} 的{name}参数</small>}
    <div key={source.revision} className="fields">{children(source.spec)}</div>
  </section>
}

function Numeric({ name, label, value, min = 1, max, step = 1, required }: {
  name: string; label: string; value?: number; min?: number; max?: number; step?: number | 'any'; required?: boolean
}) {
  return <label>{label}<input type="number" name={name} defaultValue={value} step={step}
    min={min} max={max ?? (step === 1 ? Number.MAX_SAFE_INTEGER : undefined)} required={required} /></label>
}

export function StrategyEditor({ initial, items, version, saving, save, cancel }: Sources & {
  version: number; saving: boolean; save: (body: object) => Promise<void>; cancel: () => void
}) {
  const [error, fail] = useState('')
  const sources = {initial, items}
  return <form autoComplete="off" onChange={() => fail('')} onSubmit={async e => {
    e.preventDefault()
    if (saving) return
    try { await save(definition(e.currentTarget, version)) }
    catch (err) { fail(err instanceof TypeError ? '连接中断，请刷新后核对已保存版本。' : (err as Error).message) }
  }}>
    <fieldset disabled={saving} className="strategy-editor">
      <h2>{version === 1 ? '新建日线策略' : '从 v' + initial.version + ' 创建版本'} · v{version}</h2>
      <label>策略名称<input name="name" required readOnly={version > 1}
        defaultValue={version === 1 ? '' : initial.name} maxLength={64} /></label>
      <p>以 {initial.name} · v{initial.version} 为起点。选择「从版本复用」只会替换草稿中这一项的参数。留空可停用可选条件。</p>
      <ComponentFields {...sources} name="市场环境">{s => <>
        <label>市场指数<select aria-label="市场指数" name="index" defaultValue={s.market?.index ?? ''}>
          <option value="">不限指数走势</option>
          {Object.entries(indices).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select></label>
        <Numeric name="above_sma" label="指数均线天数" value={s.market?.above_sma} min={2} />
        <small>指数收盘严格高于含当日的均线时才允许入场。</small>
      </>}</ComponentFields>
      <ComponentFields {...sources} name="股票池">{s => <>
        <label>名单来源<input name="source" maxLength={64} defaultValue={s.universe?.source} placeholder="如历史成分名单及版本" /></label>
        <label>名单可得日<input type="date" name="known_on" defaultValue={s.universe?.known_on} /></label>
        <label className="wide">股票代码<textarea name="symbols" rows={2} defaultValue={s.universe?.symbols?.join('，')}
          placeholder="如 600036.SH，000001.SZ。用逗号、空格或换行分隔。" /></label>
        <small>限制股票池后，组合选股计划的有效成员都需在名单内。</small>
      </>}</ComponentFields>
      <ComponentFields {...sources} name="因子">{s => <>
        <Numeric name="lookback" label="动量天数" value={s.factors?.lookback} />
        <Numeric name="min_pct" label="动量下限 %" step="any" min={-100} value={s.factors?.min_pct} />
        <Numeric name="max_pct" label="动量上限 %" step="any" min={-100} value={s.factors?.max_pct} />
        <small>使用有效交易日的含现金分红动量。上下限可单独设置，包含边界值。</small>
      </>}</ComponentFields>
      <ComponentFields {...sources} name="入场">{s => <>
        <Numeric name="consecutive_down" label="连续下跌天数" value={s.entry.consecutive_down} />
        <Numeric name="period" label="RSI 周期" value={s.entry.rsi_below?.period} />
        <Numeric name="threshold" label="RSI 阈值" value={s.entry.rsi_below?.threshold} min={0} max={100} step="any" />
        <Numeric name="above_fast" label="上穿快线" value={s.entry.sma_cross_above?.fast} />
        <Numeric name="above_slow" label="上穿慢线" value={s.entry.sma_cross_above?.slow} />
        <small>至少一项，全部满足才入场。RSI 须低于阈值，均线按交易日填写。</small>
      </>}</ComponentFields>
      <ComponentFields {...sources} name="退出">{s => <>
        <Numeric name="holding_days" label="持有天数" value={s.exit.holding_days} />
        <Numeric name="below_fast" label="下穿快线" value={s.exit.sma_cross_below?.fast} />
        <Numeric name="below_slow" label="下穿慢线" value={s.exit.sma_cross_below?.slow} />
        <small>至少一项，持有期满或快线下穿慢线时退出。</small>
      </>}</ComponentFields>
      <ComponentFields {...sources} name="仓位">{s => <>
        <Numeric name="initial_cash" label="初始资金 ¥" required value={s.initial_cash} step={0.01} min={0.01} max={1e12} />
        <Numeric name="position_pct" label="仓位 %" required value={s.position_pct} step="any" min={0.000001} max={100} />
        <small>每只股票独立分配初始资金，目标仓位按可用现金计算，包含买入费用。</small>
      </>}</ComponentFields>
      <ComponentFields {...sources} name="风控">{s => <>
        <Numeric name="stop_loss_pct" label="止损 %" value={s.risk?.stop_loss_pct} step="any" min={0.000001} max={100} />
        <Numeric name="take_profit_pct" label="止盈 %" value={s.risk?.take_profit_pct} step="any" min={0.000001} max={10000} />
        <Numeric name="max_position_pct" label="仓位上限 %" value={s.risk?.max_position_pct} step="any" min={0.000001} max={100} />
        <small>止盈止损填写正数。按买入成交价计算收盘收益率，含持有期间现金分红，不扣费用。</small>
      </>}</ComponentFields>
      <ComponentFields {...sources} name="成交规则">{s => <>
        <label>停牌或零量<select aria-label="停牌或零量" name="on_blocked" defaultValue={s.execution?.on_blocked ?? 'defer'}>
          <option value="defer">顺延委托</option><option value="cancel">取消委托</option>
        </select></label>
        {Object.entries(costs).map(([key, label]) =>
          <Numeric key={key} name={key} label={label} value={s.costs[key]} required min={0}
            step={key === 'minimum_commission' ? 0.01 : 'any'} />)}
        <small>收盘生成信号，次日开盘模拟成交。涨跌停拒单后原指令失效。</small>
      </>}</ComponentFields>
      <p>{priority}</p>
      {error && <p role="alert">{error}</p>}
      <div className="bar">
        <button type="button" className="line" onClick={cancel}>取消</button>
        <button className="primary">{saving ? '正在保存…' : '保存版本'}</button>
      </div>
    </fieldset>
  </form>
}
