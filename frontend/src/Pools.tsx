import { useState, type FormEvent, type ReactNode } from 'react'
import { ArrowUpRight, History, Link2, ListChecks, MessageCircle, Plus, RefreshCw } from 'lucide-react'
import { api } from './api'
import { useResource, type Version } from './Results'
import './pools.css'

const titles = { research: '研究候选池', strategy: '策略观察池' }
const targets = { record: '验证记录', lab: '实验结果', paper: '模拟账户' }
type Pool = keyof typeof titles
type Strategy = Version & { id: string }
type Target = { kind: keyof typeof targets; id: string; label: string; synthetic: boolean }
type End = 'remove' | 'invalidate'
type Entry = {
  id: string; pool: Pool; symbol: string; version: number; entered_at: string
  reason: string | null; trigger: string | null; strategy: Strategy | null; source: string; invalid_if: string
  closed: { action: End; reason: string; updated: string } | null
  links: (Target & { updated: string })[]
}
type Snapshot = { as_of: string; items: Entry[] }
type Props = {
  token: string; route: string; connected: boolean; discuss: (kind: string, id: string) => void
}
type Controls = { token: string; cancel: () => void; saved: (id: string) => void }
const version = (s: Strategy) => s.name + ' · v' + s.version
const state = (entry: Entry) => !entry.closed ? '在池' : entry.closed.action === 'remove' ? '已移出' : '已失效'
const keyOf = (target: Target) => target.kind + '/' + target.id
const targetName = (t: Target) => targets[t.kind] + (t.synthetic ? ' · 合成样本' : '') + ' · ' + t.label
const shanghai = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})
const time = (stamp: string) => shanghai.format(new Date(stamp)) + (stamp.match(/\.\d+/)?.[0] ?? '')

function Switch({ pool, change }: { pool: Pool; change: (next: Pool) => void }) {
  return <div className="pool-switch">
    {(['research', 'strategy'] as const).map(p => <button key={p} aria-pressed={pool === p}
      onClick={() => change(p)}>{titles[p]}</button>)}
  </div>
}

function Confirm({ token, cancel, saved, path, check, submit, payload, children }: Controls & {
  path: string; check: string; submit: string; payload: (values: FormData) => object; children: ReactNode
}) {
  const [checked, setChecked] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !checked) return
    const form = event.currentTarget
    const from = location.hash
    const body = payload(new FormData(form))
    setBusy(true)
    setChecked(false)
    fail('')
    try {
      const response = await api<{ item: Entry }>(path, token, { ...body, authorized: true })
      if (form.isConnected && location.hash === from) saved(response.item.id)
    } catch (e) {
      fail(e instanceof Error && !(e instanceof TypeError) ? e.message : '连接中断，请刷新名单核对保存结果。')
      setBusy(false)
    }
  }

  return <form className="pool-form" onSubmit={send}>
    <fieldset disabled={busy} onChange={() => { setChecked(false); fail('') }}>{children}</fieldset>
    <label className="pool-check"><input type="checkbox" checked={checked} disabled={busy}
      onChange={event => setChecked(event.target.checked)} />{check}</label>
    {error && <div className="problem" role="alert">{error}</div>}
    <div className="pool-bar">
      <button className="action primary" disabled={busy || !checked}>{busy ? '保存中…' : submit}</button>
      <button type="button" className="quiet" disabled={busy} onClick={cancel}>取消</button>
    </div>
  </form>
}

function WithStrategies({ token, cancel, children }: Pick<Controls, 'token' | 'cancel'> & {
  children: (versions: Strategy[]) => ReactNode
}) {
  const { data, fallback } = useResource<Strategy[]>('strategies', token)
  return data?.length ? children(data) : <>
    {fallback || <p>请先在<a href="#strategies">策略管理</a>中创建版本。</p>}
    <button className="quiet" onClick={cancel}>取消</button>
  </>
}

function Admission({ initial, symbol, previous, ...controls }: Controls & {
  initial: Pool; symbol?: string; previous?: Entry
}) {
  const [pool, choose] = useState(initial)
  const research = pool === 'research'
  const form = (versions?: Strategy[]) =>
    <Confirm {...controls} path="pools" check="已核对入池依据" submit="确认入池"
      payload={f => ({
        pool, symbol: f.get('symbol'), previous_id: previous?.id ?? null,
        ...(research ? { reason: f.get('reason') } : {
          trigger: f.get('trigger'), strategy_id: previous?.strategy?.id ?? f.get('strategy_id'),
        }),
        source: f.get('source'), invalid_if: f.get('invalid_if'),
      })}>
      <div className="pool-fields">
        <label>证券代码<input name="symbol" required maxLength={16} readOnly={!!previous} pattern=".*\S.*" autoComplete="off"
          defaultValue={previous?.symbol ?? symbol} placeholder="例如 600036.SH" /></label>
        {previous?.strategy && <label>策略版本<input value={version(previous.strategy)} readOnly /></label>}
        {versions && <label>策略版本
          <select name="strategy_id" aria-label="策略版本" required defaultValue="">
            <option value="" disabled>请选择已保存的版本</option>
            {versions.map(s => <option key={s.id} value={s.id}>{version(s)}</option>)}
          </select>
        </label>}
      </div>
      <label>{research ? '研究价值' : '触发条件'}
        <textarea name={research ? 'reason' : 'trigger'} required maxLength={500}
          placeholder={research ? '值得跟踪的变化、待核实的假设' : '满足哪些具体条件时需要复核？'} /></label>
      <label>失效条件<textarea name="invalid_if" required maxLength={500}
        placeholder="哪些证据会推翻判断或使条件失效？" /></label>
      <label>来源定位<input name="source" required maxLength={300} placeholder="资料名称、日期与页码，或记录编号" /></label>
    </Confirm>
  return <div className="panel pool-admit">
    <div className="pool-bar">
      <h2>{previous ? '重新入池 · 第 ' + (previous.version + 1) + ' 轮' : '新增入池'}</h2>
      {previous ? <strong>{titles[pool]}</strong> : <Switch pool={pool} change={choose} />}
    </div>
    <p>{previous ? '保留上一轮依据和关联。请重新填写本轮入池依据。'
      : '首次入池请填写下列信息。再次入池请从已结束的最后一轮操作。'}</p>
    {research || previous ? form() : <WithStrategies {...controls}>{form}</WithStrategies>}
  </div>
}

function Associate({ item, ...controls }: Controls & { item: Entry }) {
  const path = 'pools/' + item.id
  const { data, fallback } = useResource<Target[]>(path + '/options', controls.token)
  return <>
    <p>仅列出与标的{item.strategy && '及策略版本'}匹配的未关联成果。可选入池前保存的成果，关联从本次确认时生效。</p>
    {data?.length ? <Confirm {...controls} path={path + '/links'} check="已核对关联目标" submit="确认关联"
      payload={f => {
        const [kind, id] = String(f.get('target')).split('/')
        return { kind, id }
      }}>
      <label>关联目标<select aria-label="关联目标" required name="target" defaultValue="">
        <option value="" disabled>选择一项已保存的成果</option>
        {data.map(t => <option key={keyOf(t)} value={keyOf(t)}>{targetName(t)} · {t.id.slice(0, 12)}</option>)}
      </select></label>
    </Confirm> : <>
      {fallback || <p role="status">暂无匹配的可关联成果。</p>}
      <button className="quiet" onClick={controls.cancel}>取消</button>
    </>}
  </>
}

function Detail({ item, rounds, select, readonly, connected, discuss, token, saved }: {
  item: Entry; rounds: Entry[]; select: (item: Entry) => void; readonly: boolean
} & Pick<Props, 'connected' | 'discuss' | 'token'> & Pick<Controls, 'saved'>) {
  const [action, change] = useState<End | 'link' | 'again' | null>(null)
  const controls = { token, saved, cancel: () => change(null) }
  const { closed } = item
  const editable = connected && !readonly
  return <section className="panel pool-detail">
    <div className="pool-bar">
      <h2>{item.symbol}</h2><span className="pool-state" data-action={closed?.action}>{state(item)}</span>
      {item.strategy && <strong>{version(item.strategy)}</strong>}
    </div>
    <div className="pool-rounds" aria-label="入池轮次">
      {rounds.map(r => <button key={r.id} aria-current={r.id === item.id}
        onClick={() => select(r)}>第 {r.version} 轮</button>)}
    </div>
    <p>入池于 {time(item.entered_at)} · 上海时间</p>
    <dl>
      <dt>{item.strategy ? '触发条件' : '研究价值'}</dt><dd>{item.trigger ?? item.reason}</dd>
      <dt>失效条件</dt><dd>{item.invalid_if}</dd>
      <dt>来源定位</dt><dd>{item.source}</dd>
      {closed && <><dt>结束原因</dt><dd>{closed.reason}<small>{time(closed.updated)} · {state(item)}</small></dd></>}
    </dl>
    {editable && !action && <div className="pool-bar">
      <button className="quiet" onClick={() => discuss('pool', item.id)}><MessageCircle />讨论入池依据</button>
      {closed ? item.id === rounds[0].id &&
        <button className="action primary" onClick={() => change('again')}>重新入池</button>
        : <>
          <button className="quiet" onClick={() => change('remove')}>移出</button>
          <button className="quiet" onClick={() => change('invalidate')}>标记失效</button>
        </>}
    </div>}
    {editable && action === 'again' && <Admission {...controls} initial={item.pool} previous={item} />}
    {editable && (action === 'remove' || action === 'invalidate') &&
      <Confirm {...controls} key={action} check="已核对结束原因" path={'pools/' + item.id + '/close'}
        submit={action === 'remove' ? '确认移出' : '确认失效'} payload={f => ({ action, reason: f.get('reason') })}>
        <p>{action === 'remove' ? '移出' : '标记失效'}将结束本轮，保留历史依据和关联，模拟账户不受影响。</p>
        <label>结束原因<textarea name="reason" required maxLength={500} /></label>
      </Confirm>}
    <div className="pool-bar pool-links">
      <h2>关联成果 · {item.links.length}</h2>
      {editable && !closed && !action &&
        <button className="quiet" onClick={() => change('link')}><Link2 />关联成果</button>}
    </div>
    {editable && action === 'link' && <Associate {...controls} item={item} />}
    {!item.links.length && action !== 'link' && <p>本轮暂无关联成果。</p>}
    {item.links.map(t => <div key={keyOf(t)}>
      {readonly ? <strong>{targetName(t)}</strong>
        : <a href={'#' + keyOf(t)}>{targetName(t)} <ArrowUpRight /></a>}
      <small title={t.id}>{t.id.slice(0, 12)} · 关联于 {time(t.updated)}</small>
    </div>)}
  </section>
}

const historyPath = /^pools\/history\/(research|strategy)\/([\dT:.-]+)(\/closed)?$/
const listPath = (pool: Pool, ended: boolean, cutoff?: string) => {
  const base = cutoff ? 'pools/history/' + pool + '/' + cutoff : 'pools/' + pool
  return ended ? base + '/closed' : base === 'pools/research' ? 'pools' : base
}

function Board({ token, route, connected, discuss, reload }: Props & { reload: () => void }) {
  const history = route.match(historyPath)
  const filter = route.match(/^pools(?:\/(research|strategy)(\/closed)?)?$/)
  const cutoff = history?.[2]
  const { data, fallback } = useResource<Snapshot>('pools' + (cutoff ? '?as_of=' + encodeURIComponent(cutoff) : ''), token)
  const [adding, create] = useState(false)
  const [selected, select] = useState<Entry>()
  const items = data?.items ?? []
  const pin = history || filter ? undefined : route.slice(6)
  const entry = selected ?? items.find(row => row.id === pin)
  const pool = entry?.pool ?? ((history ?? filter)?.[1] === 'strategy' ? 'strategy' : 'research')
  const ended = entry ? !!entry.closed : !!(history?.[3] || filter?.[2])
  const list = items.filter(row => row.pool === pool && !!row.closed === ended)
  const current = pin === undefined ? entry ?? list[0] : entry
  const rounds = current ? items.filter(row => row.symbol === current.symbol && row.pool === pool
    && row.strategy?.id === current.strategy?.id) : []

  function change(next: Pool, closed: boolean) {
    // Preserve the exact server cutoff when looking back at today's partial session.
    const at = history && data ? time(data.as_of).replace(' ', 'T') : undefined
    const target = listPath(next, closed, at)
    if (target === route) select(undefined)
    else location.hash = target
  }
  function open(row: Entry) {
    if (history || location.hash === '#pools/' + row.id) select(row)
    else location.hash = 'pools/' + row.id
  }
  function saved(id: string) {
    if (location.hash === '#pools/' + id) reload()
    else location.hash = 'pools/' + id
  }
  function review(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const stamp = String(form.get('date')) + (form.get('time') ? 'T' + form.get('time') : '')
    const next = listPath(pool, false, stamp)
    if (route === next) reload()
    else location.hash = next
  }

  if (adding && connected) return <Admission token={token} initial={pool} saved={saved} cancel={() => create(false)} />
  return <>
    <form className="panel pool-history" onSubmit={review}>
      <label>回看日期<input type="date" required name="date" defaultValue={cutoff?.split('T')[0]} /></label>
      <label>回看时间<input name="time" defaultValue={cutoff?.split('T')[1]} placeholder="可选 · 时:分:秒"
        pattern="([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9](\.[0-9]{1,6})?)?" title="例如 14:30 或 14:30:05.123456" /></label>
      <button className="quiet"><History />回看名单</button>
      {history && <button type="button" className="quiet"
        onClick={() => { location.hash = listPath(pool, false) }}>回到当前</button>}
      <p>上海时间 · 不填时间则回看到日末，今天截至当前。</p>
    </form>
    {fallback || (data && <>
      <div className="pool-bar pool-toolbar">
        <Switch pool={pool} change={next => change(next, false)} />
        {!history && <button className="action primary" disabled={!connected} onClick={() => create(true)}>
          <Plus />新增入池</button>}
      </div>
      <p className={history ? 'pool-readonly' : ''} role="status">
        {history ? '只读回看' : '当前名单'} · 截至 {time(data.as_of)}（上海时间）
      </p>
      <div className="pool-grid">
        <section className="panel pool-list">
          <div className="pool-bar">
            <button aria-pressed={!ended} onClick={() => change(pool, false)}>在池</button>
            <button aria-pressed={ended} onClick={() => change(pool, true)}>已结束</button>
            <small>{list.length} 条</small>
          </div>
          <div className="pool-rows">
            {list.map(row => <button key={row.id} aria-current={row.id === current?.id}
              onClick={() => open(row)}>
              <span>{row.symbol}<small>第 {row.version} 轮</small></span>
              {row.strategy && <span>{version(row.strategy)}</span>}
              <small>{time(row.entered_at).slice(0, 16)} · {state(row)}</small>
            </button>)}
          </div>
        </section>
        {pin !== undefined && !entry ? <div className="panel" role="alert">
          找不到指定的入池记录。<a href="#pools">返回名单</a>
        </div> : current ? <Detail key={current.id} item={current} rounds={rounds} select={open}
          readonly={!!history} connected={connected} discuss={discuss} token={token} saved={saved} />
          : <div className="panel empty-block"><ListChecks />
            <strong>{ended ? '暂无已结束的记录' : '暂无在池记录'}</strong>
            <p>{pool === 'research' ? '按股票记录研究价值和失效条件。' : '按股票和策略版本分别跟踪触发条件。'}</p>
          </div>}
      </div>
    </>)}
  </>
}

export function Pools(props: Props) {
  const [revision, refresh] = useState(0)
  const symbol = props.route.match(/^pools\/new\/([A-Za-z0-9.]+)$/)?.[1]
  const reload = () => refresh(n => n + 1)
  if (props.route.startsWith('pools/history') && !historyPath.test(props.route)) {
    return <div className="problem" role="alert">回看地址无效。<a href="#pools">返回名单</a></div>
  }
  return <div className="pools">
    <div className="page-heading">
      <h1>研究与观察池</h1>
      {!symbol && <button className="quiet" onClick={reload}><RefreshCw />刷新</button>}
    </div>
    {symbol ? props.connected && <Admission token={props.token} initial="research" symbol={symbol}
      saved={id => { location.hash = 'pools/' + id }} cancel={() => { location.hash = 'pools' }} />
      : <Board key={revision} {...props} reload={reload} />}
  </div>
}
