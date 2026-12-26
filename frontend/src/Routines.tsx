import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Clock3, Pause, Play, Plus, RefreshCw } from 'lucide-react'
import { api, modelLabel, type ModelCatalog } from './api'
import { useResource } from './useResource'

const actions = { refresh: '更新数据', analyze: '重新分析', strategy: '运行策略' }
const frequencies = { daily: '每日收盘后', hourly: '每交易小时' }
const states = { running: '运行中', completed: '已完成', failed: '执行失败', interrupted: '已中断' }
type Stock = { symbol: string; groups?: string[] }
type Strategy = { id: string; name: string; version: number }
type Routine = {
  id: string; rev: number; enabled: boolean; symbols: string[]; group?: string | null
  action: keyof typeof actions; frequency: keyof typeof frequencies; strategy_id?: string | null
  authorized: boolean; model_id: string | null; daily_limit: number | null
}
type RecordRow = {
  id: string; routine_id: string; slot: string; status: keyof typeof states; manual: boolean; summary: string
  reports: {symbol: string; report_id: string}[]
  results: {symbol: string; return_pct: number; fills: number; as_of: string}[]
}
type Schedule = { items: Routine[]; runs: RecordRow[] }
type Props = { token: string; catalog: ModelCatalog }
const message = (e: unknown) => e instanceof Error && !(e instanceof TypeError)
  ? e.message : '连接中断，请先刷新并检查自选任务与执行记录。'
const version = (s: Strategy) => s.name + ' · v' + s.version
const times = (hourly: boolean) => hourly ? '10:30、11:30、14:00、15:30' : '15:30'
const label = (r: Routine) => (r.group ? '分组 · ' + r.group : r.symbols[0]) + ' · ' + actions[r.action]

function CreateRoutine({token, catalog, strategies, cancel, done, refreshRoster}: Props & {
  strategies: Strategy[]; cancel: () => void; done: (item: Routine) => void; refreshRoster: () => void
}) {
  const {data: rows, fallback} = useResource<Stock[]>('watch', token)
  const [grouped, groupBy] = useState(false)
  const [target, select] = useState('')
  const [frequency, schedule] = useState('daily')
  const [action, choose] = useState('refresh')
  const [modelId, model] = useState('')
  const [consent, grant] = useState(false)
  const [busy, lock] = useState(false)
  const [error, fail] = useState('')
  const request = useRef('')
  const groups = [...new Set(['全部', ...(rows ?? []).flatMap(row => row.groups?.length ? row.groups : ['未分组'])])]
  const symbols = (rows ?? []).filter(row => !grouped ? row.symbol === target :
    target === '全部' || (target === '未分组' ? !row.groups?.length : row.groups?.includes(target)))
  const paid = action === 'analyze' && !!modelId

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !symbols.length || (paid && !consent)) return
    lock(true)
    fail('')
    const fields = new FormData(event.currentTarget)
    request.current ||= crypto.randomUUID()
    try {
      done(await api<Routine>('routines', token, {
        request_id: request.current, [grouped ? 'group' : 'symbol']: target, frequency, action,
        confirmed_symbols: grouped ? symbols.map(s => s.symbol) : undefined,
        strategy_id: action === 'strategy' ? fields.get('strategy') : undefined,
        ...(paid && {authorized: true, model_id: modelId, daily_limit: Number(fields.get('limit'))}),
      }))
    } catch (e) {
      fail(message(e))
    } finally {
      lock(false)
      grant(false)
    }
  }

  return <form className="panel job-form" onSubmit={submit}>
    <fieldset disabled={busy} onChange={e => {
      if (e.target.name === 'consent') return
      request.current = ''
      grant(false)
      fail('')
    }}>
      {fallback || (!rows?.length ? <p>请先<a href="#watch">添加自选股</a>，再创建任务。</p> : <>
        <label>任务范围<select aria-label="任务范围" value={grouped ? 'group' : 'symbol'}
          onChange={e => { groupBy(e.target.value === 'group'); select('') }}>
          <option value="symbol">单股</option><option value="group">自选组</option>
        </select></label>
        <label>{grouped ? '任务分组' : '任务股票'}<select aria-label={grouped ? '任务分组' : '任务股票'}
          required value={target} onChange={e => select(e.target.value)}>
          <option value="">请选择</option>
          {(grouped ? groups : rows.map(r => r.symbol)).map(key => <option key={key}>{key}</option>)}
        </select></label>
        <label>执行频率<select aria-label="执行频率" value={frequency} onChange={e => schedule(e.target.value)}>
          <option value="daily">{frequencies.daily}</option><option value="hourly">{frequencies.hourly}</option>
        </select></label>
        <label>自选动作<select aria-label="自选动作" value={action} onChange={e => { choose(e.target.value); model('') }}>
          {Object.entries(actions).map(([key,name]) => <option key={key} value={key}>{name}</option>)}
        </select></label>
        {action === 'strategy' && <label>日线策略<select name="strategy" aria-label="日线策略" required>
          <option value="">请选择版本</option>
          {strategies.map(s => <option key={s.id} value={s.id}>{version(s)}</option>)}
        </select></label>}
        {action === 'analyze' && <label>分析方式<select aria-label="分析方式" value={modelId} onChange={e => model(e.target.value)}>
          <option value="">本地计算</option>
          {catalog.models.map(m => <option key={m.id} value={m.id}>{modelLabel(m, catalog.models)}</option>)}
        </select></label>}
        {paid && <label>每日调用上限<input key={symbols.length} type="number" name="limit" required
          min={Math.max(1,symbols.length)} max={100} defaultValue={Math.max(1,symbols.length)} /></label>}
        <p>上海交易日 {times(frequency === 'hourly')} 执行。保存后名单固定，分组变更不影响已有任务。
          {!!symbols.length && <> 共 {symbols.length} 只，{symbols.map(r => r.symbol).join('、')}。</>}
          {symbols.length > 30 && '单个任务最多 30 只，请缩小分组。'}</p>
        {action === 'analyze' && <p>每只股票生成一份研究文档。{paid
          ? '每轮最多调用 ' + symbols.length + ' 次模型，手动和自动共享每日上限，可能产生费用。'
          : '本地计算不调用模型。'}</p>}
        {paid && <div className="job-analysis"><label><input name="consent" type="checkbox" checked={consent}
          onChange={e => grant(e.target.checked)} />授权所选模型按名单及每日上限分析</label></div>}
        {action === 'strategy' && <p>按最近 90 个自然日的完整日线逐股独立回放，盘中只用截至上一交易日的数据。</p>}
      </>)}
      {error && <p role="alert" className="problem">{error}
        {error.startsWith('自选名单已变化') && <button type="button" className="quiet" onClick={refreshRoster}>刷新名单</button>}
      </p>}
      <div className="job-actions">
        <span>新任务默认暂停。</span>
        <button type="button" className="quiet" onClick={cancel}>取消新建</button>
        <button className="primary action" disabled={!symbols.length || symbols.length > 30 ||
          (paid && (!consent || !catalog.models.some(m => m.id === modelId)))}>保存自选任务</button>
      </div>
    </fieldset>
  </form>
}

function Record({run}: {run: RecordRow}) {
  const failed = run.status === 'failed' || run.status === 'interrupted'
  return <article className="job-run">
    <div className="job-actions">
      <strong className={'job-status ' + (failed ? 'failed' : run.status === 'running' ? 'running' : 'succeeded')}>
        {states[run.status]}
      </strong>
      <span>{run.manual ? '手动' : '计划'} · {new Date(run.slot).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai'})}</span>
    </div>
    <p className={failed ? 'job-reason' : ''}>{run.summary}</p>
    <div className="job-actions">{run.reports.map(r =>
      <a key={r.report_id} href={'#reports/' + encodeURIComponent(r.report_id)}>{r.symbol} 研究文档</a>)}</div>
    {!!run.results.length && <details><summary>逐股回放</summary>
      {run.results.map(r => <p key={r.symbol}>{r.symbol} · 截至 {r.as_of} · 收益 {r.return_pct}% · 成交 {r.fills} 笔</p>)}
    </details>}
  </article>
}

export function Routines({token, catalog}: Props) {
  const {data: strategies, fallback} = useResource<Strategy[]>('strategies', token)
  const [data, setData] = useState<Schedule>()
  const [revision, refresh] = useState(0)
  const [id, select] = useState('')
  const [creating, create] = useState(false)
  const [busy, lock] = useState(false)
  const [readError, readFail] = useState('')
  const [error, fail] = useState('')
  const requests = useRef(new Map<string, string>())
  const row = data?.items.find(r => r.id === id) ?? data?.items[0]
  const history = data?.runs.filter(r => r.routine_id === row?.id) ?? []
  const running = history.some(r => r.status === 'running')
  const strategy = strategies?.find(s => row?.strategy_id === s.id)
  const model = catalog.models.find(m => m.id === row?.model_id)
  const unavailable = row?.authorized && !model
  const modelName = model ? modelLabel(model, catalog.models) : '模型不可用'
  useEffect(() => {
    if (busy) return
    const controller = new AbortController()
    let timer: number
    async function load() {
      try {
        const value = await api<Schedule>('routines', token, undefined, controller.signal)
        if (controller.signal.aborted) return
        setData(value)
        readFail('')
      } catch (e) {
        if (!controller.signal.aborted) readFail(message(e))
      }
      if (!controller.signal.aborted) timer = window.setTimeout(load, running ? 1800 : 10000)
    }
    void load()
    return () => { controller.abort(); clearTimeout(timer) }
  }, [token, busy, running, revision])

  async function act(item: Routine, run: boolean) {
    if (busy) return
    if (item.authorized && (run || !item.enabled) && !window.confirm(
      (run ? '执行一次' : '启用定时分析') + '将授权 ' + modelName + ' 分析 ' + item.symbols.join('、') +
      '，每日最多 ' + item.daily_limit + ' 次，可能产生费用。继续吗？')) return
    lock(true)
    fail('')
    try {
      const path = 'routines/' + encodeURIComponent(item.id)
      if (run) {
        const request_id = requests.current.get(item.id) ?? crypto.randomUUID()
        requests.current.set(item.id, request_id)
        await api(path + '/run', token, {request_id, rev: item.rev})
        requests.current.delete(item.id)
      } else {
        await api(path + '/toggle', token, {rev: item.rev, enabled: !item.enabled})
      }
    } catch (e) { fail(message(e)) }
    finally { lock(false); refresh(n => n + 1) }
  }

  return <section className="routines" aria-label="自选任务">
    <div className="page-heading"><h2>自选任务</h2>
      {!creating && <button className="action primary" disabled={busy}
        onClick={() => { create(true); fail('') }}><Plus />新建自选任务</button>}
    </div>
    {readError && <p className="problem" role="alert">{readError}</p>}
    {creating ? <CreateRoutine key={revision} refreshRoster={() => refresh(n => n + 1)}
      token={token} catalog={catalog} strategies={strategies ?? []}
      cancel={() => create(false)} done={item => {
        select(item.id); create(false); refresh(n => n + 1)
      }} /> : !data ? !readError && <p>正在读取自选任务…</p> : !row ?
      <div className="job-schedule"><Clock3 /><p>按单股或自选组更新数据、重新分析或运行日线策略。启用后请保持本地服务运行。</p></div> :
      <div className="job-grid">
        <nav className="panel job-index" aria-label="自选任务列表">
          {data.items.map(item => <button key={item.id} aria-pressed={row.id === item.id} disabled={busy}
            onClick={() => { select(item.id); fail('') }}><b>{label(item)}</b>
            <small>{frequencies[item.frequency]} · {item.enabled ? '已启用' : '已暂停'}</small></button>)}
        </nav>
        <div className="job-detail">
          <div className="panel">
            <div className="job-actions"><h2>{label(row)}</h2>
              <strong className={'job-status ' + (row.enabled ? 'succeeded' : 'skipped')}>{row.enabled ? '已启用' : '已暂停'}</strong>
            </div>
            <p>上海交易日 {times(row.frequency === 'hourly')} 执行。请保持本地服务运行，错过时只补当日最近时点。</p>
            <p>固定名单 · {row.symbols.join('、')}</p>
            {row.strategy_id && <p>{strategy ? version(strategy) : '日线策略 · ' + row.strategy_id.slice(0,10)}</p>}
            {row.authorized && <p>{modelName} · 手动与自动合计每日最多 {row.daily_limit} 次</p>}
            {row.action === 'analyze' && !row.authorized && <p>本地计算，不调用模型。</p>}
            <div className="job-actions">
              <button className="quiet" disabled={busy || (!row.enabled && (unavailable || !!readError))} onClick={() => act(row,false)}>
                {row.enabled ? <><Pause />暂停自选任务</> : <><Play />启用自选任务</>}
              </button>
              <button className="action primary" disabled={busy || running || unavailable || !!readError}
                onClick={() => act(row,true)}><Play />执行一次</button>
            </div>
            {error && <p role="alert" className="problem">{error}</p>}
          </div>
          <div className="panel">
            <div className="panel-title"><h2>自选执行记录</h2>
              <button onClick={() => refresh(n => n+1)}><RefreshCw />刷新自选记录</button></div>
            {!history.length && <p>暂无执行记录。</p>}
            {history.map(run => <Record key={run.id} run={run} />)}
          </div>
        </div>
      </div>}
    {creating && fallback}
  </section>
}
