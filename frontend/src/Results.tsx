import { MessageCircle } from 'lucide-react'
import { ValidationTraces, type ValidationResult } from './Validation'
import { useResource } from './useResource'

export type Version = { name: string; version: number }
type Metrics = { return_pct?: number; max_drawdown_pct?: number; fills?: number }
type Summary = Metrics & {
  method: string; symbol?: string; start?: string; end?: string; as_of?: string; period?: string
  benchmark?: string; source?: string
  input_sha256?: string; run_sha256?: string; strategy?: Version; metrics?: Metrics
  training?: { winner: Version; benchmark_source?: string }; selected?: string[]; unavailable?: unknown[]
  out_of_sample?: { start: string; end: string; benchmark_source?: string; results: { portfolio: Metrics; excess_return_pp?: number }[] }
  companies?: { symbol: string; status: string }[]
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

function SavedChart({ token, id, benchmark }: { token: string; id: string; benchmark?: string }) {
  const { data, fallback } = useResource<Pick<ValidationResult, 'traces'>>('validation/' + id, token)
  if (!data || fallback) return fallback
  return <ValidationTraces traces={data.traces} benchmark={benchmark} />
}

export function RecordDetail({ token, id, discuss }: {
  token: string; id: string; discuss: (kind: string, id: string) => void
}) {
  const { data: view, fallback } = useResource<{record: Summary}>(
    'records/' + encodeURIComponent(id) + '?view=true', token)
  if (!view || fallback) return fallback
  const { record: data } = view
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
      <h1>{title}</h1>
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
