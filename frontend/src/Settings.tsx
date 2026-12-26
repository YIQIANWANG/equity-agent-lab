import { useEffect, useState, type FormEvent } from 'react'
import { Activity, Check, CircleCheck, Clock3, Copy, Cpu, Plus, RefreshCw, Server, Terminal, Trash2 } from 'lucide-react'
import { api, modelLabel, type AgentCatalog, type ModelCatalog, type ModelOption, type Usage } from './api'
import { cacheCount, count, dollars, rate, UsageDetails, usageModels } from './Usage'
import './settings.css'

type Probe = { ok: boolean; detail: string; partial?: boolean }
type LastCheck = Probe & { at: string }
const schedulerNames = { jobs: '收盘选股', routines: '自选任务', viewpoints: '观点核验', simulation: '分组模拟' }
const schedulerStates = { running: '运行中', retrying: '数据库异常，等待重试', stopped: '已停止' }
type Health = {
  schedulers?: Record<keyof typeof schedulerNames, { state: keyof typeof schedulerStates; last_success_at: string | null }>
  backend: boolean; dsh: boolean; scheduler: boolean
  service: { state: string; autostart: boolean | null; managed: boolean; detail: string }
  market: LastCheck | null; models: Record<string, LastCheck>
}
type Props = {
  token: string; catalog: ModelCatalog; agents?: AgentCatalog; connected: boolean; refresh: () => Promise<void>
}
const usageRoles = {
  chat: '研究对话', stock: '个股研究', strategy: '策略研究', job: '定时任务',
  test: '连接测试', review: '投研评审', dashboard: '首页解读',
}
const states = { done: '完成', error: '失败', cancelled: '已取消' }
const commands = { status: '查看状态', start: '后台启动', stop: '停止服务', restart: '重启服务', enable: '开启登录自启', disable: '关闭登录自启', configure: '重设启动配置' }
const sources = { builtin: '启动配置', file: '本地文件', user: '工作台添加' }
const stamp = (value: string) => new Date(value).toLocaleString('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
})

function ServiceCommands() {
  const [command, select] = useState('status')
  const [copied, setCopied] = useState('')
  const line = '.venv/bin/python -B -m equity_agent_lab.workbench.service ' + command
  async function copy() {
    try {
      await navigator.clipboard.writeText(line)
      setCopied(command)
    } catch { setCopied('failed') }
  }
  return <details className="service-commands">
    <summary>管理后台服务</summary>
    <p>在 macOS 项目根目录执行。复制命令不会改变服务状态。停止或重启服务会中断当前任务。</p>
    {command === 'configure' && <p>请先关闭登录自启并停止服务。此命令会使用当前终端环境重新设置后台路由。</p>}
    <div className="settings-actions">
      <select aria-label="后台服务命令" value={command} onChange={e => { select(e.target.value); setCopied('') }}>
        {Object.entries(commands).map(([key, name]) => <option value={key} key={key}>{name}</option>)}
      </select>
      <code>{line}</code>
      <button className="quiet" onClick={copy}>{copied === command ? <><Check />已复制</> : <><Copy />复制命令</>}</button>
    </div>
    {copied === 'failed' && <p role="alert">浏览器未允许复制，请选中命令手动复制。</p>}
  </details>
}

function Services({ health, busy, market }: { health?: Health; busy: string; market: () => void }) {
  const service = health?.service
  const facts = [
    { icon: Server, title: '本地后端', ok: health?.backend, yes: '已连接', no: '连接异常' },
    { icon: Terminal, title: 'DSH 命令', ok: health?.dsh, yes: '可用', no: '未找到' },
    { icon: Clock3, title: '任务调度器', ok: health?.scheduler, yes: '运行中', no: '需检查' },
    { icon: Activity, title: '行情源', ok: health?.market?.ok, partial: health?.market?.partial, yes: '上次成功', no: '上次失败' },
  ]
  return <section className="panel services">
    <div className="settings-actions"><h2>服务状态</h2>
      <button className="quiet" disabled={!!busy} onClick={market}>
        <Activity />{busy === 'health/market' ? '检查中…' : '检查行情源'}
      </button>
    </div>
    <div className="service-grid">{facts.map(({ icon: Icon, title, ok, partial, yes, no }) =>
      <div key={title}>
        <span><Icon />{title}</span>
        <b className={partial ? 'caution' : ok == null ? '' : ok ? 'good' : 'bad'}>
          {partial ? '需复核' : ok == null ? (health ? '尚未检查' : '—') : ok ? yes : no}
        </b>
      </div>)}</div>
    {health?.schedulers && <details key={String(health.scheduler)} open={!health.scheduler} className="scheduler-status">
      <summary>调度器明细</summary>
      <div>{(Object.keys(schedulerNames) as (keyof typeof schedulerNames)[]).map(key => {
        const info = health.schedulers![key]
        return <div key={key}>
          <span>{schedulerNames[key]}</span>
          <strong className={info.state === 'running' ? 'good' : 'bad'}>{schedulerStates[info.state]}</strong>
          <span>上次成功检查　{info.last_success_at ? stamp(info.last_success_at) : '—'}</span>
        </div>
      })}</div>
    </details>}
    {health?.market && <p>行情检查 · {stamp(health.market.at)}　{health.market.detail}</p>}
    <div className="service-controls">
      <p>{service?.detail}　登录自启{service?.autostart == null ? '状态未知' : service.autostart ? '已开启' : '已关闭'}</p>
      <ServiceCommands />
    </div>
  </section>
}

function ModelForm({ busy, save, close }: { busy: boolean; save: (values: object) => void; close: () => void }) {
  const [error, fail] = useState('')
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const fields = new FormData(event.currentTarget)
    const contextWindow = Number(fields.get('contextWindow')), maxTokens = Number(fields.get('maxTokens'))
    const input = fields.get('input'), output = fields.get('output')
    if (maxTokens > contextWindow) return fail('输出上限不能超过上下文上限。')
    if (!!input !== !!output) return fail('请同时填写输入和输出单价，或将两项都留空。')
    fail('')
    save({ model: fields.get('model'), contextWindow, maxTokens,
      ...(input && output ? { input_rate: Number(input), output_rate: Number(output) } : {}) })
  }
  return <form className="add-model" onSubmit={submit} autoComplete="off">
    <fieldset disabled={busy}>
      <label>模型 ID<input required name="model" placeholder="gpt-…" pattern="gpt-[a-z0-9._\-]{1,60}" maxLength={64} /></label>
      <label>上下文上限<input required name="contextWindow" type="number" min={1} max={10000000} /></label>
      <label>输出上限<input required name="maxTokens" type="number" min={1} max={10000000} /></label>
      <label>输入单价<input name="input" type="number" min={0} max={100000} step="any" placeholder="选填" /></label>
      <label>输出单价<input name="output" type="number" min={0} max={100000} step="any" placeholder="选填" /></label>
    </fieldset>
    <p>复用桌面 GPT 凭据。上限按 Token 填写，单价为美元 / 百万 Token。请勿填写密钥。</p>
    {error && <p className="problem" role="alert">{error}</p>}
    <div className="settings-actions">
      <button type="button" className="quiet" disabled={busy} onClick={close}>取消</button>
      <button className="primary action" disabled={busy}>保存模型</button>
    </div>
  </form>
}

function ModelRow({ option, label, last, busy, act }: {
  option: ModelOption; label: string; last?: LastCheck; busy: string; act: (method: 'models/test' | 'models/remove') => void
}) {
  const { model, provider, source, mode, input_rate, output_rate } = option
  return <div className="model-row">
    <div>
      <strong>{label}</strong>
      <p>{provider} · {mode === 'desktop' ? '桌面 GPT' : '独立 DSH'} · {sources[source]}</p>
      {input_rate != null && output_rate != null && <p>输入 / 输出单价　{input_rate} / {output_rate} 美元 / 百万 Token</p>}
    </div>
    <div className="settings-actions">
      <button className="quiet" aria-label={'测试 ' + label} disabled={!!busy}
        onClick={() => {
          if (window.confirm('将向 ' + provider + ' / ' + model + ' 发送一条测试请求，可能产生费用。确认继续？')) act('models/test')
        }}>{busy === option.id ? '测试中…' : '测试连接'}</button>
      {source === 'user' && <button className="icon" aria-label={'移除 ' + label} disabled={!!busy}
        onClick={() => {
          if (window.confirm('确定从工作台移除 ' + label + '？')) act('models/remove')
        }}><Trash2 /></button>}
    </div>
    <p className={'model-check ' + (!last ? '' : last.ok ? 'good' : 'bad')}>
      {last ? <>{last.ok ? '上次成功' : '上次失败'} · {stamp(last.at)}　{last.detail}</> : '尚未验证'}
    </p>
  </div>
}

function AgentModels({ catalog, agents, busy, save }: {
  catalog: ModelCatalog; agents?: AgentCatalog; busy: boolean; save: (values: object) => void
}) {
  const [defaults, edit] = useState(catalog.defaults)
  const fields = agents?.items.filter(({ id }) => Object.hasOwn(defaults, id))
  if (!agents || !fields?.some(item => item.id === agents.default) || fields.length !== Object.keys(defaults).length) {
    return <section className="panel role-models">
      <h2>Agent 模型</h2><p className="caution">角色与模型配置未对齐，请重新连接工作台。</p>
    </section>
  }
  const available = (value: string | null) => catalog.models.some(item => item.id === value)
  const valid = fields.every(({ id }) => (id !== agents.default && defaults[id] === null) || available(defaults[id]))
  const dirty = fields.some(({ id }) => catalog.defaults[id] !== defaults[id])
  return <section className="panel role-models">
    <h2>Agent 模型</h2>
    <p>所有新对话由投研助手接收。子 Agent 默认跟随当前会话的模型，也可单独指定。已有会话保留原绑定。</p>
    <div className="agent-fields">
      {fields.map(({ id, label }) => <label key={id} className={id === agents.default ? 'lead-model' : undefined}>
        {label}{id === agents.default && ' · 主 Agent'}
        <select aria-label={label + '模型'} disabled={busy} value={defaults[id] ?? ''}
          onChange={e => edit({ ...defaults, [id]: e.target.value || null })}>
          {id !== agents.default && <option value="">跟随投研助手</option>}
          {(defaults[id] || id === agents.default) && !available(defaults[id]) &&
            <option disabled value={defaults[id] ?? ''}>{defaults[id] ? '模型不可用，请重新选择' : '请选择模型'}</option>}
          {catalog.models.map(m => <option key={m.id} value={m.id}>{modelLabel(m, catalog.models)}</option>)}
        </select>
      </label>)}
    </div>
    <p>指定其他提供方时，受派的子 Agent 会将相关会话内容发送给该提供方。</p>
    <button className="primary action" disabled={busy || !dirty || !valid}
      onClick={() => save({ defaults })}>保存 Agent 模型</button>
  </section>
}

function UsagePanel({ items, agents }: { items: Usage[]; agents?: AgentCatalog }) {
  function sum(field: 'input_tokens' | 'output_tokens' | 'cost_usd'
      | 'uncached_input_tokens' | 'cache_read_tokens' | 'cache_write_tokens' | 'non_hit_input_tokens') {
    const values = items.flatMap(item => item[field] == null ? [] : [item[field]])
    if (!values.length) return '—'
    const total = values.reduce((a, b) => a + b)
    return (field === 'cost_usd' ? dollars(total) : count(total)) + (values.length < items.length ? '（部分）' : '')
  }
  // Use the same set of turns for numerator and denominator. A missing reading is not a zero.
  const covered = items.filter(item => item.input_tokens != null && item.input_tokens > 0
    && item.cache_read_tokens != null && item.cache_read_tokens <= item.input_tokens)
  const inputs = covered.reduce((total, row) => total + row.input_tokens!, 0)
  const hits = covered.reduce((total, row) => total + row.cache_read_tokens!, 0)
  const estimatedRead = covered.some(row => row.cache_read_inferred)
  return <section className="panel model-usage">
    <h2>用量与费用</h2>
    {!items.length ? <p>尚无模型调用记录。</p> : <>
      <div className="settings-totals">
        <span>最近轮次 <b>{items.length}</b></span>
        <span>累计输入 Token <b>{sum('input_tokens')}</b></span>
        <span>输出 Token <b>{sum('output_tokens')}</b></span>
        <span>费用合计（美元） <b>{sum('cost_usd')}</b>{items.some(row => row.estimated) && ' 含估算'}</span>
      </div>
      <div className="settings-totals input-totals" aria-label="输入 Token 明细">
        <span>未缓存输入 <b>{sum('uncached_input_tokens')}</b></span>
        <span>缓存读取 <b>{sum('cache_read_tokens')}</b></span>
        <span>缓存写入 <b>{sum('cache_write_tokens')}</b></span>
      </div>
      <div className="settings-totals">
        <span>缓存读取占比 <b>{rate(inputs ? hits / inputs * 100 : null)}</b>
          （覆盖 {covered.length}/{items.length} 轮{estimatedRead && '，含差额推算'}）</span>
        <span>未命中输入 <b>{sum('non_hit_input_tokens')}</b></span>
      </div>
      <div className="usage-scroll"><table aria-label="模型调用明细">
        <thead><tr>{['时间（上海）', '用途', '模型 / 提供方', '结果', '总耗时', '首字延迟',
          '输入合计', '未缓存输入', '缓存读取', '缓存写入', '输出', '费用（美元）', '读取占比', '未命中输入'].map(s => <th key={s}>{s}</th>)}</tr></thead>
        <tbody>{items.map((row, i) => <tr key={row.at + i}>
          <td>{stamp(row.at)} <UsageDetails row={row} agents={agents} /></td><td>{usageRoles[row.role]}</td>
          <td>{usageModels(row, true)}</td>
          <td>{states[row.status]}</td><td>{row.duration_ms} ms</td>
          <td>{row.first_text_ms == null ? '—' : row.first_text_ms + ' ms'}</td>
          <td>{count(row.input_tokens)}</td><td>{count(row.uncached_input_tokens)}</td>
          <td>{cacheCount(row.cache_read_tokens, row.cache_read_inferred)}</td>
          <td>{cacheCount(row.cache_write_tokens, row.cache_write_inferred)}</td>
          <td>{count(row.output_tokens)}</td>
          <td>{row.cost_usd == null ? '—' : (row.estimated ? '估算 ' : '') + dollars(row.cost_usd)}</td>
          <td>{rate(row.cache_hit_pct)}</td><td>{count(row.non_hit_input_tokens)}</td>
        </tr>)}</tbody>
      </table></div>
      <p>首字延迟从本轮开始计至首段回复。输入合计已含缓存读取和写入。各项分别汇总已知值，缺失显示为 —。</p>
      <p>缓存读取占比按 Token 加权，仅纳入输入大于零且读取量已知的轮次。未命中输入含缓存写入。点击「逐次用量」核对来源及单次输入峰值。</p>
      <p>费用仅供参考，按输入、输出单价估算时未扣缓存折扣，实际费用以服务商账单为准。</p>
    </>}
  </section>
}

export function Settings({ token, catalog, agents, connected, refresh }: Props) {
  const [health, setHealth] = useState<Health>()
  const [usage, setUsage] = useState<Usage[]>()
  const [adding, add] = useState(false)
  const [busy, setBusy] = useState('refresh')
  const [notice, show] = useState<Probe>()
  async function load() {
    const [status, records] = await Promise.all([api<Health>('health', token), api<{ items: Usage[] }>('usage', token)])
    setHealth(status)
    setUsage(records.items)
  }
  useEffect(() => {
    if (connected) void act('refresh')
    else setHealth(undefined)
  }, [token, connected])

  async function act(path: string, values?: object) {
    setBusy(path === 'models/test' && values && 'id' in values ? String(values.id) : path)
    show(undefined)
    try {
      if (path === 'refresh') await Promise.all([load(), refresh()])
      else if (path === 'models/test' || path === 'health/market') {
        show(await api<Probe>(path, token, values))
        await load()
      } else {
        await api(path, token, { rev: catalog.rev, ...values })
        add(false)
        await refresh()
        show({ ok: true, detail: path === 'models/remove' ? '已移除模型' : '已保存模型设置' })
      }
    } catch (e) {
      show({ ok: false, detail: e instanceof Error && !(e instanceof TypeError) ? e.message : '连接中断，请检查状态后再试。' })
    } finally { setBusy('') }
  }

  return <div className="model-settings">
    <div className="page-heading">
      <h1>模型与服务</h1>
      <button className="quiet" disabled={!!busy} onClick={() => act('refresh')}><RefreshCw className={busy === 'refresh' ? 'spin' : ''} />刷新状态</button>
    </div>
    {notice && <div className={notice.partial ? 'settings-notice caution' : notice.ok ? 'settings-notice' : 'problem'}
      role={notice.ok ? 'status' : 'alert'}>
      {notice.ok && !notice.partial && <CircleCheck />}{notice.detail}</div>}
    <Services health={connected ? health : undefined} busy={connected ? busy : 'offline'} market={() => act('health/market', {})} />
    <div className="settings-columns">
      <section className="panel">
        <div className="settings-actions"><h2>模型列表</h2>
          {catalog.desktop && !catalog.disabled && !adding &&
            <button className="action primary" disabled={!!busy} onClick={() => add(true)}><Plus />添加 GPT</button>}
        </div>
        {catalog.disabled ? <p className="caution">模型调用已禁用。请检查工作台启动配置并重启后端。</p>
          : <p>其他 DSH 提供方在本机 <code>data/models.json</code> 配置，重启后端后生效。连接测试可能计费。</p>}
        {adding && catalog.desktop && !catalog.disabled &&
          <ModelForm busy={!!busy} close={() => add(false)} save={values => act('models/add', values)} />}
        {!catalog.models.length && !catalog.disabled && <div className="empty-block">
          <Cpu /><strong>尚未配置模型</strong><p>请先完成桌面 GPT 绑定或独立 DSH 配置，再重启后端。</p>
        </div>}
        {catalog.models.map(m => <ModelRow key={m.id} option={m} label={modelLabel(m, catalog.models)} last={health?.models[m.id]}
          busy={busy || (catalog.disabled ? 'disabled' : '')} act={path => act(path, { id: m.id })} />)}
      </section>
      {catalog.models.length > 0 && !catalog.disabled &&
        <AgentModels key={catalog.rev} catalog={catalog} agents={agents} busy={!!busy} save={values => act('models/defaults', values)} />}
    </div>
    {usage && <UsagePanel items={usage} agents={agents} />}
  </div>
}
