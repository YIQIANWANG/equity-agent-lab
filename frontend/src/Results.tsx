import { useEffect, useState } from 'react'
import { ArrowUpRight, Blocks, Files, MessageCircle, Star } from 'lucide-react'
import { ValidationTraces, type ValidationResult } from './Validation'
import { api, type ChatEvent, type SessionContext } from './api'

export type Version = { name: string; version: number }
type RecordRow = { synthetic?: boolean; id: string; method: string; saved_at: string }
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
const methods: Record<string, string> = {
  'close-summary-v1': '区间统计',
  'daily-long-v1': '策略回测',
  'holdout-v1': '样本外验证',
  'screen-v1': '因子选股',
  'joint-review-v1': '联合研究',
  'failure-v1': '任务失败',
}
const method = (key: string) => methods[key] ?? '研究成果'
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
        <Files /><strong>{row.synthetic && '合成样本 · '}{method(row.method)}　{row.saved_at.slice(0, 10)}</strong>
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
  const title = method(data.method)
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
