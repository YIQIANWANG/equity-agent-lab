import { useEffect, useState, type FormEvent } from 'react'
import { GitBranch, Plus } from 'lucide-react'
import { api } from './api'

const costs = [
  ['commission_bps', '佣金 bp'], ['minimum_commission', '最低佣金 元'], ['sell_tax_bps', '卖出税 bp'],
  ['transfer_bps', '过户费 bp'], ['slippage_bps', '滑点 bp'],
] as const

export type MinuteStrategy = {
  id: string; name: string; version: number; interval: number; fast: number; slow: number
} & Record<typeof costs[number][0], number>

const defaults = {
  name: '', interval: 5, fast: 3, slow: 8, commission_bps: 3, minimum_commission: 5,
  sell_tax_bps: 5, transfer_bps: 0.1, slippage_bps: 10,
}
const label = (row: MinuteStrategy) => row.name + ' · v' + row.version
const message = (e: unknown) => e instanceof Error && !(e instanceof TypeError)
  ? e.message : '连接中断，请重新读取盘中策略并核对版本。'

export function MinuteStrategies({token}: {token: string}) {
  const [rows, setRows] = useState<MinuteStrategy[]>()
  const [selected, choose] = useState('')
  const [loading, reload] = useState(0)
  const [error, fail] = useState('')
  const [busy, lock] = useState(false)
  const [mode, edit] = useState<'new' | 'version'>()
  const current = rows?.find(s => s.id === selected) ?? rows?.[0]
  const base = mode === 'version' && current ? current : defaults
  const version = mode === 'version' && rows
    ? 1 + Math.max(...rows.filter(row => row.name === base.name).map(row => row.version)) : 1

  useEffect(() => {
    const controller = new AbortController()
    api<MinuteStrategy[]>('minute-strategies', token, undefined, controller.signal)
      .then(list => { if (!controller.signal.aborted) setRows(list) })
      .catch(e => { if (!controller.signal.aborted) fail(message(e)) })
    return () => controller.abort()
  }, [token, loading])

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !rows) return
    const fields = new FormData(event.currentTarget)
    const name = String(fields.get('name')).trim()
    if (!/^[a-zA-Z0-9_一-鿿.-]{1,64}$/.test(name)) return fail('名称只支持中文、英文字母、数字、下划线、句点和短横线。')
    if (rows.some(row => row.name === name && row.version === version)) {
      return fail('已有同名策略，请选择旧版后另存盘中版本。')
    }
    const fast = Number(fields.get('fast'))
    const slow = Number(fields.get('slow'))
    if (fast >= slow) return fail('快线周期应小于慢线周期。')
    lock(true)
    fail('')
    try {
      const saved = await api<MinuteStrategy>('minute-strategies', token, {
        name, version, interval: Number(fields.get('interval')), fast, slow,
        ...Object.fromEntries(costs.map(([key]) => [key, Number(fields.get(key))])),
      })
      setRows([saved, ...rows])
      choose(saved.id)
      edit(undefined)
    } catch (e) {
      fail(message(e))
    } finally {
      lock(false)
    }
  }

  return <section className="minute-editor sheet" aria-label="盘中策略">
    <div className="bar"><h2>盘中策略</h2>
      {!mode && rows && <button className="primary" onClick={() => edit('new')}><Plus />新建盘中策略</button>}
    </div>
    {error && <p role="alert">{error} <button disabled={busy} onClick={() => {
      edit(undefined); fail(''); setRows(undefined); reload(n => n + 1)
    }}>重新读取盘中策略</button></p>}
    {!rows && !error && <p>正在读取盘中策略…</p>}
    {mode ? <form onSubmit={save}>
      <fieldset className="strategy-editor" disabled={busy}>
        <h3>{current && mode === 'version' ? '基于 ' + label(current) + ' 另存为 v' + version : '新建盘中策略'}</h3>
        <div className="fields">
          <label>盘中策略名称<input name="name" required maxLength={64} readOnly={mode === 'version'}
            placeholder="中英文、数字、_ . -" defaultValue={base.name} /></label>
          <label>盘中周期<select name="interval" aria-label="盘中周期" defaultValue={base.interval}>
            {[1,5,15,30,60].map(n => <option key={n} value={n}>{n} 分钟</option>)}
          </select></label>
          <label>快线周期<input type="number" min={1} max={499} name="fast" defaultValue={base.fast} required /></label>
          <label>慢线周期<input type="number" min={2} max={500} name="slow" defaultValue={base.slow} required /></label>
        </div>
        <div className="fields">
          {costs.map(([key, text]) => <label key={key}>{text}<input type="number" name={key}
            step={key === 'minimum_commission' ? 0.01 : 0.0001} min={0} max={1000} defaultValue={base[key]} required /></label>)}
        </div>
        <div className="bar"><button type="button" className="line" onClick={() => { edit(undefined); fail('') }}>取消编辑</button>
          <button className="primary">{busy ? '正在保存…' : '保存盘中版本'}</button>
        </div>
      </fieldset>
    </form> : current && <div className="minute-view">
      <div>
        <label>盘中版本<select aria-label="盘中版本" value={current.id} onChange={e => choose(e.target.value)}>
          {rows?.map(row => <option key={row.id} value={row.id}>{label(row)}</option>)}
        </select></label>
        <button className="line" onClick={() => edit('version')}><GitBranch />另存盘中版本</button>
      </div>
      <div>
        <h3>{label(current)}</h3>
        <div>{current.interval} 分钟 · EMA {current.fast} / {current.slow}</div>
        <p>收满 {current.slow} 根有效 K 线时快线高于慢线，或之后快线上穿，发出买入信号。持仓后快线回到慢线或以下时卖出。每根收盘确认，下一周期开盘尝试成交。</p>
        <p>佣金 {current.commission_bps} bp，最低 {current.minimum_commission} 元 · 卖出税 {current.sell_tax_bps} bp · 过户费 {current.transfer_bps} bp · 滑点 {current.slippage_bps} bp</p>
      </div>
    </div>}
  </section>
}
