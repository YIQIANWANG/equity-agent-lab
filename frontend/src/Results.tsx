import { useEffect, useState } from 'react'
import {
  ArrowUpRight, Blocks, ChartNoAxesCombined, ChartSpline, ChevronRight, FileSearch,
  Files, FlaskConical, MessageCircle, Star, MessageSquarePlus, RefreshCw, ScanSearch, TriangleAlert,
} from 'lucide-react'
import { ValidationTraces, type ValidationResult } from './Validation'
import { api, type ChatEvent, type Session, type SessionContext } from './api'

export type Version = { name: string; version: number }
export type RecordRow = {
  synthetic?: boolean
  id: string; method: string; saved_at: string; return_pct?: number
  strategy?: Version; winner?: Version; symbol?: string; as_of?: string
  selected?: string[]; companies?: Record<string, string>; job?: string
}
type Index = { records: RecordRow[]; total: number; invalid: string[] }
type Open = (id: string) => void
type Metrics = { return_pct?: number; max_drawdown_pct?: number; fills?: number }
type Summary = Metrics & {
  method: string; symbol?: string; start?: string; end?: string; as_of?: string; period?: string
  benchmark?: string; source?: string
  input_sha256?: string; run_sha256?: string; strategy?: Version; metrics?: Metrics
  training?: { winner: Version; benchmark_source?: string }; selected?: string[]; unavailable?: unknown[]
  out_of_sample?: { start: string; end: string; benchmark_source?: string; results: { portfolio: Metrics; excess_return_pp?: number }[] }
  companies?: { symbol: string; status: string }[]; synthetic?: boolean
  job?: string; stage?: string; reason?: string; warnings?: string[]
}
const methods = {
  'close-summary-v1': ['区间统计', ChartSpline],
  'daily-long-v1': ['策略回测', ChartNoAxesCombined],
  'holdout-v1': ['样本外验证', FlaskConical],
  'screen-v1': ['因子选股', ScanSearch],
  'joint-review-v1': ['联合研究', FileSearch],
  'failure-v1': ['任务失败', TriangleAlert],
} as const
const method = (key: string) => methods[key as keyof typeof methods] ?? ['研究成果', Files] as const
const percent = (value?: number) => value == null ? '—' : (value > 0 ? '+' : '') + value.toFixed(2) + '%'
const version = (v: Version) => v.name + ' v' + v.version
const shortId = (id: string) => id.slice(0, 12)

export function useResource<T>(path: string, token: string, revision = 0) {
  const [data, setData] = useState<T>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let stale = false
    setError('')
    api<T>(path, token).then(value => {
      if (!stale) setData(value)
    }).catch(problem => {
      if (!stale) setError(problem instanceof TypeError ? '连接中断，暂时无法读取。' : problem.message)
    })
    return () => { stale = true }
  }, [path, token, revision, attempt])
  const fallback = error
    ? <div className="load-feedback" role="alert">{error}<button onClick={() => setAttempt(n => n + 1)}>重试</button></div>
    : !data && <p className="load-feedback">正在读取…</p>
  return { data, fallback }
}

function ResultList({ rows, open }: { rows: RecordRow[]; open: Open }) {
  return <div className="result-list">
    {rows.map(row => {
      const [label, Icon] = method(row.method)
      const strategy = row.strategy ?? row.winner
      const detail = strategy ? version(strategy) : row.symbol ?? row.job ?? row.as_of
      return <button key={row.id} onClick={() => open(row.id)} title={row.id}>
        <span className="row-icon"><Icon /></span>
        <span className="row-content">
          <strong>{row.synthetic && '合成样本 · '}{label}{detail && <span>{detail}</span>}</strong>
          <small>{row.saved_at.slice(0, 16).replace('T', ' ')}　{shortId(row.id)}</small>
        </span>
        {row.return_pct != null && <b className={row.return_pct > 0 ? 'rise' : 'fall'}>{percent(row.return_pct)}</b>}
        {row.selected && <b>{row.selected.length} 只入选</b>}
        {row.companies && <b>{Object.keys(row.companies).length} 家公司</b>}
        <ChevronRight />
      </button>
    })}
  </div>
}

export function Dashboard({ token, sessions, open, go, discuss }: {
  token: string; sessions: Session[]; open: Open; go: (target: string) => void
  discuss: (kind: string, id: string) => void
}) {
  const [revision, refresh] = useState(0)
  const records = useResource<Index>('records', token, revision)
  const strategies = useResource<(Version & { id: string })[]>('strategies', token, revision)
  const latest = new Map<string, Version & { id: string }>()
  for (const item of strategies.data ?? []) {
    if (item.version > (latest.get(item.name)?.version ?? 0)) latest.set(item.name, item)
  }
  const recent = Array.from(latest.values()).slice(0, 5)
  return <>
    <div className="page-heading">
      <h1>研究概览</h1>
      <button className="quiet" onClick={() => refresh(n => n + 1)}><RefreshCw />刷新</button>
    </div>
    <div className="overview">
      <div><span>策略数量</span><strong>{strategies.data ? latest.size : '—'}</strong></div>
      <div><span>策略版本</span><strong>{strategies.data?.length ?? '—'}</strong></div>
      <div><span>已存记录</span><strong>{records.data?.total ?? '—'}</strong></div>
      <div><span>研究会话</span><strong>{sessions.length}</strong></div>
      <svg viewBox="0 0 220 110" fill="none" aria-hidden="true">
        {Array.from({ length: 21 }, (_, i) => <path key={i} stroke="currentColor" strokeWidth=".9"
          strokeOpacity={.12 + i / 46}
          d={`M-5 ${94 - i} Q46 ${106 - i * 2}, 86 ${72 - i}
              T148 ${63 - i * 2} T226 ${17 - i * 2}`} />)}
      </svg>
    </div>
    <div className="home-grid">
      <div className="panel">
        <div className="panel-title"><h2>最近成果</h2>
          {!!records.data?.invalid.length && <small>{records.data.invalid.length} 条记录校验失败</small>}
        </div>
        {records.fallback || (records.data?.records.length
          ? <ResultList rows={records.data.records} open={open} />
          : <div className="empty-block"><Files /><strong>暂无研究成果</strong>
              <p>保存的研究报告、选股和回测结果会显示在这里。</p>
              <button className="action primary" onClick={() => go('chat')}><MessageSquarePlus />开始对话</button>
            </div>)}
      </div>
      <div className="panel">
        <div className="panel-title"><h2>我的策略</h2>
          <button onClick={() => go('strategies')}>管理策略<ArrowUpRight /></button>
        </div>
        {strategies.fallback || (recent?.length
          ? <div className="result-list">{recent.map(item => <button key={item.id}
              title={'讨论 ' + version(item)} onClick={() => discuss('strategy', item.id)}>
              <Blocks /><span className="row-content">{item.name}　<small>v{item.version}</small></span>
              <small>讨论</small><MessageCircle /></button>)}</div>
          : <div className="empty-block"><Blocks /><strong>还没有策略</strong>
              <p>从交易条件与持仓规则开始，创建第一个策略版本。</p>
              <button className="action" onClick={() => go('strategies')}>前往策略管理</button>
            </div>)}
      </div>
    </div>
  </>
}

export function ContextStrip({ context, token, open, turn }: {
  context: SessionContext; token: string; open: Open; turn?: ChatEvent
}) {
  if (context.kind === 'report' || context.kind === 'thesis' || context.kind === 'chain'
      || context.kind === 'brief' || context.kind === 'lab' || context.kind === 'pool' || context.kind === 'review'
      || context.kind === 'retrospective') {
    const [section, label] = { report: ['reports', '查看报告'], thesis: ['theses', '查看论点'],
      chain: ['chains', '查看产业链'], brief: ['events/brief', '查看简报'], lab: ['lab', '查看实验'],
      pool: ['pools', '查看入池记录'], review: ['reviews', '查看评审'],
      retrospective: ['retrospectives', '查看复盘'] }[context.kind]
    return <div className="context-strip">
      <button onClick={() => { location.hash = section + '/' + encodeURIComponent(context.id) }}>
        <Files /><strong>{context.label}</strong><span>{label}</span><ArrowUpRight />
      </button>
    </div>
  }
  if (context.kind === 'watch') {
    return <div className="context-strip">
      <button onClick={() => { location.hash = 'watch/' + encodeURIComponent(context.id) + '/' + (context.rev ?? 0) }}>
        <Star /><strong>{context.label}</strong><span>查看追踪</span><ArrowUpRight />
      </button>
    </div>
  }
  if (context.kind === 'record') {
    return <div className="context-strip">
      <button title={context.id} onClick={() => open(context.id)}>
        <Files /><strong>{context.label}</strong><small>{shortId(context.id)}</small>
        <span>打开结果</span><ArrowUpRight />
      </button>
    </div>
  }
  return <StrategyContext context={context} token={token} open={open} done={turn?.type === 'done'} />
}

function StrategyContext({ context, token, open, done }: {
  context: SessionContext; token: string; open: Open; done: boolean
}) {
  const { data, fallback } = useResource<RecordRow[]>(
    'strategies/' + encodeURIComponent(context.id) + '/records', token, Number(done))
  const [more, setMore] = useState(false)
  return <div className="context-strip">
    <div className="context-top"><Blocks /><strong>{context.label}</strong>
      {data && data.length > 1 && <button onClick={() => setMore(!more)}>{more ? '收起' : '全部 ' + data.length + ' 条'}</button>}
    </div>
    {fallback || (data?.length ? (more ? data : data.slice(0, 1)).map(row =>
      <button key={row.id} title={row.id} onClick={() => open(row.id)}>
        <Files /><strong>{row.synthetic && '合成样本 · '}{method(row.method)[0]}　{row.saved_at.slice(0, 10)}</strong>
        <small>{shortId(row.id)}</small><span>打开结果</span><ArrowUpRight />
      </button>) : <p>此版本暂无关联成果</p>)}
  </div>
}

function SavedChart({ token, id, benchmark }: { token: string; id: string; benchmark?: string }) {
  const { data, fallback } = useResource<Pick<ValidationResult, 'traces'>>('validation/' + id, token)
  if (!data || fallback) return fallback
  return <ValidationTraces traces={data.traces} benchmark={benchmark} />
}

export function RecordDetail({ token, id, discuss }: {
  token: string; id: string; discuss: (kind: string, id: string) => void
}) {
  const { data: view, fallback } = useResource<{record: Summary; synthetic: boolean}>(
    'records/' + encodeURIComponent(id) + '?view=true', token)
  if (!view || fallback) return fallback
  const { record: data, synthetic } = view
  const full = data.run_sha256 ?? data.input_sha256
  if (!full?.startsWith(id)) return <p role="alert">记录编号不一致，请返回首页重新打开。</p>
  const strategy = data.strategy ?? data.training?.winner
  const test = data.out_of_sample?.results[0]
  const metrics = data.metrics ?? test?.portfolio ?? data
  const range = data.out_of_sample ?? data
  const date = range.start ? range.start + ' 至 ' + range.end : data.as_of
  const title = method(data.method)[0]
  const status: Record<string, string> = { partial: '资料不全', incomplete: '资料不全', supported: '已有证据', review_required: '待复核', conflict: '存在冲突' }
  return <>
    <div className="page-heading">
      <h1>{title}{synthetic && <span className="sample-flag">合成样本</span>}</h1>
      <button className="action primary" onClick={() => discuss('record', full)}>
        <MessageCircle />讨论此结果
      </button>
    </div>
    {(data.method === 'daily-long-v1' || data.method === 'holdout-v1') &&
      <SavedChart token={token} id={full} benchmark={data.benchmark} />}
    <div className="panel report">
      <h2>结果摘要</h2>
      <dl>
        {data.symbol && <><dt>证券</dt><dd>{data.symbol}</dd></>}
        {strategy && <><dt>{test ? '胜出策略' : '策略版本'}</dt><dd>{version(strategy)}</dd></>}
        {date && <><dt>{test ? '样本外区间' : range.start ? '统计区间' : '研究日期'}</dt><dd>{date}</dd></>}
        {data.period && <><dt>报告期</dt><dd>{data.period}</dd></>}
        {metrics.return_pct != null && <><dt>{test ? '样本外收益' : '区间收益'}</dt><dd>{percent(metrics.return_pct)}</dd></>}
        {metrics.max_drawdown_pct != null && <><dt>最大回撤</dt><dd>{metrics.max_drawdown_pct.toFixed(2)}%</dd></>}
        {data.selected && <><dt>入选证券</dt><dd>{data.selected.join('、') || '无'}</dd></>}
        {!!data.unavailable?.length && <><dt>未能评估</dt><dd>{data.unavailable.length} 只股票</dd></>}
        {data.companies?.map(c => <div key={c.symbol}><dt>{c.symbol}</dt><dd>{status[c.status] ?? c.status}</dd></div>)}
        {data.job && <><dt>任务</dt><dd>{data.job}</dd><dt>失败原因</dt><dd>{data.reason}</dd></>}
        <dt>结果编号</dt><dd><code>{full}</code></dd>
      </dl>
      {data.warnings?.map((text, index) => <p key={index}>{text}</p>)}
      <details><summary>查看完整记录</summary><pre>{JSON.stringify(data, null, 2)}</pre></details>
    </div>
  </>
}
