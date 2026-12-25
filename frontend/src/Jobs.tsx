import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowUpRight, CalendarClock, Clock3, MessageCircle, Pause, Play, Plus, RefreshCw } from 'lucide-react'
import { api, type ModelCatalog } from './api'
import { Routines } from './Routines'
import './jobs.css'

type Job = {
  id: string; name: string; rev: number; at: string; plan: object
  window_days: number; analyze: boolean; enabled: boolean
  model_id?: string | null
}
const states = { running: '执行中', succeeded: '已成功', failed: '已失败', skipped: '已跳过' }
type Run = {
  model_id?: string | null
  id: string; job_id: string; rev: number; day: string | null; attempt: number; status: keyof typeof states
  manual: boolean; requested_at: string; failures: { attempt: number; at: string; error: string }[]
  result_id: string | null; session_id: string | null; error: string | null; updated: string
}
type Links = { open: (id: string) => void; choose: (id: string) => void }
const shanghai = (date: string) => new Date(date).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' })
const message = (e: unknown) => e instanceof Error && !(e instanceof TypeError)
  ? e.message : '连接中断，请先核对任务和执行记录。'

function ModelField({ catalog, value, change, disabled }: {
  catalog: ModelCatalog; value: string; change: (value: string) => void; disabled?: boolean
}) {
  const valid = catalog.models.some(m => m.id === value)
  return <div className="job-model">分析模型
    <select aria-label="任务分析模型" value={valid ? value : ''} required disabled={disabled}
      onChange={event => change(event.target.value)}>
      {!valid && <option value="" disabled>请选择可用模型</option>}
      {catalog.models.map(m => <option value={m.id} key={m.id}>
        {m.model} · {m.mode === 'desktop' ? '桌面 GPT' : m.provider}
      </option>)}
    </select>
  </div>
}

function JobForm({ token, done, cancel, catalog }: {
  catalog: ModelCatalog
  token: string; done: (job: Job) => void; cancel: () => void
}) {
  const [plan, edit] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')
  const [loaded, setLoaded] = useState(false)
  const [analyze, enable] = useState(false)
  const [model, choose] = useState(catalog.defaults.job ?? '')
  useEffect(() => {
    let stale = false
    api<object>('validation/plan', token).then(data => {
      if (!stale) edit(JSON.stringify(data, null, 2))
    }).catch(e => { if (!stale) fail(message(e)) })
      .finally(() => { if (!stale) setLoaded(true) })
    return () => { stale = true }
  }, [token])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !loaded) return
    const fields = new FormData(event.currentTarget)
    const name = String(fields.get('name')).trim()
    if (!name) return fail('请填写任务名称。')
    if (Array.from(name).length > 80) return fail('任务名称限 80 字。')
    let parsed
    try { parsed = JSON.parse(plan) } catch { return fail('选股计划须为有效的 JSON。') }
    if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') return fail('选股计划须为 JSON 对象。')
    setBusy(true)
    fail('')
    try {
      done(await api<Job>('jobs', token, {
        name, plan: parsed, at: fields.get('at'), window_days: Number(fields.get('days')),
        analyze, model_id: analyze ? model : undefined,
      }))
    } catch (e) {
      fail(message(e))
    } finally {
      setBusy(false)
    }
  }

  return <form className="panel job-form" onSubmit={submit}>
    <h2>新建选股任务</h2>
    <fieldset disabled={busy}>
      <label>任务名称<input required name="name" placeholder="例如 收盘后低波动筛选" /></label>
      <label>执行时间<input required type="time" name="at" min="15:30" defaultValue="16:00" /></label>
      <label>回看天数<input required name="days" type="number" min="2" defaultValue="30" /></label>
      <div className="job-plan">
        <label>选股计划<textarea required rows={12} spellCheck={false} readOnly={!loaded}
          value={plan} onChange={e => edit(e.target.value)} placeholder={loaded ? '请填写选股计划 JSON' : '正在读取模板…'} /></label>
        <p>模板使用演示股票池，未核验历史成分。请按实际来源调整成员、筛选条件和排序。
          执行时会按收盘日和回看自然日数更新计划的起止日期。</p>
      </div>
      <div className="job-analysis">
        <label><input type="checkbox" name="analyze" checked={analyze} onChange={e => enable(e.target.checked)} />启用后续分析</label>
        {analyze && <ModelField catalog={catalog} value={model} change={choose} />}
        <p>勾选后，每次选股成功都会把结果编号交给 DSH，发起研究对话并调用模型。</p>
      </div>
      {error && <p role="alert" className="problem">{error}</p>}
      <div className="job-actions">
        <span>创建后默认停用。启用后将自动执行并保存选股结果。</span>
        <button type="button" className="quiet" onClick={cancel}>取消</button>
        <button className="action primary" disabled={!loaded}>创建任务</button>
      </div>
    </fieldset>
  </form>
}

function Execution({ run, open, choose, retry, busy, catalog, analyze }: Links & {
  run: Run; retry: () => void; busy: boolean; catalog: ModelCatalog; analyze: boolean
}) {
  const model = catalog.models.find(m => m.id === run.model_id)
  return <article className="job-run">
    <div className="job-actions">
      <strong className={'job-status ' + run.status}>{states[run.status]}</strong>
      <b>{run.day ?? '交易日待核实'}</b>
      <span>第 {run.attempt} 次尝试</span>
      {run.status === 'failed' && <button className="quiet" disabled={busy || (analyze && !model)} onClick={retry}><RefreshCw />重试</button>}
      {run.result_id && <button className="quiet" onClick={() => open(run.result_id!)}>打开结果<ArrowUpRight /></button>}
      {run.session_id && <button className="quiet" onClick={() => choose(run.session_id!)}><MessageCircle />打开会话</button>}
    </div>
    {analyze && <p>{model
      ? '本次分析与重试使用 ' + model.model + ' · ' + (model.mode === 'desktop' ? '桌面 GPT' : model.provider)
      : '原模型不可用，请为任务指定模型后发起新执行。'}</p>}
    {run.error && <p className="job-reason">{run.error}</p>}
    <details>
      <summary>{run.manual ? '手动执行' : '定时执行'}详情 · {shanghai(run.updated)} 更新</summary>
      <p>发起时间　{shanghai(run.requested_at)}</p>
      <p>执行编号　{run.id}</p>
      {run.result_id && <p>结果编号　{run.result_id}</p>}
      {run.session_id && <p>会话编号　{run.session_id}</p>}
      {run.failures.map(f => <p key={f.attempt}>第 {f.attempt} 次尝试 · {shanghai(f.at)}　{f.error}</p>)}
    </details>
  </article>
}

export function Jobs({ token, open, choose, catalog, initialId }: Links & {
  token: string; catalog: ModelCatalog; initialId?: string
}) {
  const [jobs, setJobs] = useState<Job[]>()
  const [runs, setRuns] = useState<Run[]>([])
  const [id, select] = useState(initialId ?? '')
  const [creating, create] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')
  const [readError, setReadError] = useState('')
  const pending = useRef(new Map<string, string>())
  const sequence = useRef(0)
  const current = id ? jobs?.find(j => j.id === id) : jobs?.[0]
  const history = runs.filter(r => r.job_id === current?.id)
    .sort((a, b) => b.updated.localeCompare(a.updated))
  const running = history.some(r => r.status === 'running')
  const missing = current?.analyze && !catalog.models.some(m => m.id === current.model_id)

  async function setModel(job: Job, model_id: string) {
    if (busy || !window.confirm('将后续分析切到所选模型？已有执行记录及其重试保持原模型。')) return
    setBusy(true)
    fail('')
    try {
      await api('jobs/' + job.id + '/model', token, {rev: job.rev, model_id})
      await refresh()
    } catch (e) { fail(message(e)) }
    finally { setBusy(false) }
  }

  const refresh = useCallback(async () => {
    const request = ++sequence.current
    try {
      const [list, records] = await Promise.all([api<Job[]>('jobs', token), api<Run[]>('jobs/runs', token)])
      if (request !== sequence.current) return
      setJobs(list)
      setRuns(records)
      setReadError('')
      select(prev => prev || list[0]?.id || '')
    } catch (e) {
      if (request === sequence.current) setReadError(message(e))
    }
  }, [token])

  useEffect(() => {
    let stopped = false
    let timer: number
    async function poll() {
      await refresh()
      if (!stopped) timer = window.setTimeout(poll, running ? 1800 : 10000)
    }
    void poll()
    return () => { stopped = true; clearTimeout(timer); sequence.current++ }
  }, [refresh, running])

  async function act(job: Job, action: 'toggle' | 'run' | 'retry', run?: Run) {
    if (busy) return
    setBusy(true)
    fail('')
    try {
      if (action === 'run') {
        const request_id = pending.current.get(job.id) ?? crypto.randomUUID()
        pending.current.set(job.id, request_id)
        await api('jobs/' + encodeURIComponent(job.id) + '/run', token, { request_id, rev: job.rev })
        pending.current.delete(job.id)
      } else if (action === 'retry' && run) {
        await api('jobs/runs/' + encodeURIComponent(run.id) + '/retry', token, { rev: run.rev })
      } else if (action === 'toggle') {
        await api('jobs/' + encodeURIComponent(job.id) + '/toggle', token, { rev: job.rev, enabled: !job.enabled })
      }
    } catch (e) {
      if (action === 'run' && !(e instanceof TypeError)) pending.current.delete(job.id)
      fail(message(e))
    } finally {
      await refresh()
      setBusy(false)
    }
  }

  return <div className="jobs">
    <div className="page-heading"><h1>定时任务</h1></div>
    <Routines token={token} catalog={catalog} />
    <div className="page-heading">
      <h2>收盘选股</h2>
      {!creating && <button className="action primary" disabled={busy}
        onClick={() => { create(true); fail('') }}><Plus />新建任务</button>}
    </div>
    <div className="job-schedule"><Clock3 />
      <p>按上海时间在工作日 15:30 后执行，休市日跳过。请保持本地服务运行，浏览器和桌面端可以关闭。</p>
    </div>
    {readError && <p className="problem" role="alert">{readError}<button onClick={refresh}>刷新</button></p>}
    {creating ? <JobForm token={token} catalog={catalog} cancel={() => create(false)} done={job => {
      setJobs(list => [job, ...(list || []).filter(j => j.id !== job.id)])
      select(job.id)
      create(false)
      void refresh()
    }} /> : !jobs ? (!readError && <p>正在读取任务…</p>) : !current && id ?
      <p role="alert">找不到指定的任务。<a href="#jobs">返回任务列表</a></p> : !current ?
      <div className="panel empty-block"><CalendarClock /><strong>还没有收盘选股任务</strong>
        <p>新建一个收盘选股计划，可以先手动执行一次，再决定是否启用。</p></div> :
      <div className="job-grid">
        <nav className="panel job-index" aria-label="任务列表">
          <h2>收盘任务 · {jobs.length}</h2>
          {jobs.map(j => <button key={j.id} disabled={busy} aria-pressed={current.id === j.id}
            onClick={() => { select(j.id); fail('') }}>
            <b>{j.name}</b><small>{j.at}　{j.enabled ? '已启用' : '已停用'}</small>
          </button>)}
        </nav>
        <div className="job-detail" key={current.id}>
          <div className="panel">
            <div className="job-actions"><h2>{current.name}</h2>
              <strong className={'job-status ' + (current.enabled ? 'succeeded' : 'skipped')}>
                {current.enabled ? '已启用' : '已停用'}
              </strong>
            </div>
            <div className="job-facts">
              <span>工作日 <b>{current.at}</b></span>
              <span>回看 <b>{current.window_days} 天</b></span>
              <span>后续分析 <b>{current.analyze ? '开启' : '关闭'}</b></span>
            </div>
            {current.analyze && <ModelField catalog={catalog} disabled={busy || running || current.enabled}
              value={current.model_id ?? ''} change={id => void setModel(current, id)} />}
            {missing && <p className="problem">请在任务停用且空闲时选择可用模型。</p>}
            <details><summary>查看选股计划</summary><pre>{JSON.stringify(current.plan, null, 2)}</pre></details>
            <p>启用后会自动保存选股结果。手动执行使用最近已完成收盘的交易日，也会保存结果。
              {current.analyze && '选股成功后会自动调用 DSH 分析。'}</p>
            <div className="job-actions">
              <button className="quiet" disabled={busy || (missing && !current.enabled)} onClick={() => act(current, 'toggle')}>
                {current.enabled ? <><Pause />停用任务</> : <><CalendarClock />启用任务</>}
              </button>
              <button className="action primary" disabled={busy || running || missing}
                onClick={() => act(current, 'run')}><Play />立即执行</button>
            </div>
            {error && <p className="problem" role="alert">{error}</p>}
          </div>
          <div className="panel">
            <div className="panel-title"><h2>执行记录</h2><button onClick={refresh}><RefreshCw />刷新记录</button></div>
            {!history.length && <p>还没有执行记录。</p>}
            {history.map(run => <Execution key={run.id} run={run} open={open} choose={choose}
              catalog={catalog} analyze={current.analyze}
              busy={busy || running} retry={() => act(current, 'retry', run)} />)}
          </div>
        </div>
      </div>}
  </div>
}
