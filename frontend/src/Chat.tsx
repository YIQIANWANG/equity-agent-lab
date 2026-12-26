import { type ReactNode, useEffect, useRef, useState } from 'react'
import {
  Archive, ArrowUp, ArrowUpRight, Blocks, Bot, ChartCandlestick, Check, CircleAlert, FileChartColumn,
  Files, FlaskConical, LoaderCircle, Network, RotateCw, Scale, ShieldCheck, Square, Star, Wrench, X,
} from 'lucide-react'
import { useChat } from './useChat'
import { Materials } from './Materials'
import { ResearchTask } from './ResearchTask'
import { dollars, UsageDetails, usageModels, UsageSummary } from './Usage'
import { modelLabel, safeEvidenceUrl, type ChatEvent, type Original, type SessionContext } from './api'
import { ArchiveDialog } from './ArchiveDialog'

const starters = [
  { id: 'investment-assistant', icon: Bot,
    text: '为贵州茅台（600519.SH）整理一份研究提纲，列出核心问题、待核假设和所需资料。' },
  { id: 'industry-research', icon: Network,
    text: '梳理白酒行业的竞争格局，说明渠道库存和终端需求如何影响企业定价。' },
  { id: 'financial-analysis', icon: FileChartColumn,
    text: '对比贵州茅台（600519.SH）最近两年年报的营收、净利润和净资产收益率。' },
  { id: 'risk-review', icon: ShieldCheck,
    text: '审视贵州茅台（600519.SH）的主要风险，列出反方证据和判断失效的条件。' },
  { id: 'valuation', icon: Scale,
    text: '评估贵州茅台（600519.SH）的估值水平，说明估值方法、关键假设和敏感性。' },
  { id: 'equity-research', icon: ChartCandlestick,
    text: '分析贵州茅台（600519.SH）近期的经营变化和股价走势，结合最新披露解释股价变动的主要驱动因素。请注明来源、时点和证据缺口。' },
  { id: 'strategy-research', icon: FlaskConical,
    text: '用已有策略 three-down v1 回测贵州茅台（600519.SH），区间为 2025-01-06 至 2025-02-28，核对成交和费用。' },
] as const

function ContextStrip({ context, open }: { context: SessionContext; open: (id: string) => void }) {
  if (['thesis', 'review', 'brief', 'retrospective'].includes(context.kind)) {
    return <div className="context-strip"><strong>{context.label}</strong></div>
  }
  if (context.kind === 'report' || context.kind === 'chain' || context.kind === 'lab' || context.kind === 'pool') {
    const [section, label] = { report: ['reports', '查看报告'], chain: ['chains', '查看产业链'],
      lab: ['lab', '查看实验'], pool: ['pools', '查看入池记录'] }[context.kind]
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
        <Files /><strong>{context.label}</strong><small>{context.id.slice(0, 12)}</small>
        <span>打开结果</span><ArrowUpRight />
      </button>
    </div>
  }
  return <div className="context-strip">
    <button onClick={() => { location.hash = 'strategies/' + encodeURIComponent(context.id) }}>
      <Blocks /><strong>{context.label}</strong><span>查看策略版本</span><ArrowUpRight />
    </button>
  </div>
}

// A decorative family of price curves. No simulated quotes or axis labels.
export function Motif() {
  return <svg className="motif" viewBox="0 0 300 104" fill="none" aria-hidden="true">
    <defs>
      <linearGradient id="wave" x1="0" x2="1" y1="0" y2="0">
        <stop stopColor="currentColor" stopOpacity="0"/><stop offset=".48" stopColor="currentColor"/>
        <stop offset="1" stopColor="currentColor" stopOpacity="0"/>
      </linearGradient>
    </defs>
    {Array.from({ length: 18 }, (_, i) => <path key={i} stroke="url(#wave)"
      strokeOpacity={0.15 + i / 34} strokeWidth={i === 17 ? 1.8 : .95}
      d={`M0 ${60 + i} C55 ${18 + i * 4}, 72 ${110 - i * 5}, 125 ${52 - i}
          S199 ${125 - i * 4.5}, 226 ${68 - i * 2.9} S263 ${26 + i * 2}, 300 ${48 - i}`} />)}
    <g stroke="currentColor" strokeWidth="1.5" fill="currentColor">
      <path d="M127 32v26m13-16v30m13-39v30m13-48v34m13-25v34"/>
      <rect x="124" y="38" width="6" height="14" rx="1.4" fill="white"/>
      <rect x="137" y="49" width="6" height="17" rx="1.4"/>
      <rect x="150" y="40" width="6" height="17" rx="1.4"/>
      <rect x="163" y="22" width="6" height="19" rx="1.4"/>
      <rect x="176" y="31" width="6" height="21" rx="1.4" fill="white"/>
    </g>
  </svg>
}

type Chat = ReturnType<typeof useChat>

function TurnUsage({ event, agents }: { event: ChatEvent; agents: Chat['agents'] }) {
  const u = event.usage
  if (event.usage_error) return <small className="turn-usage">用量暂未记录</small>
  if (!u) return null
  const cost = u.cost_usd == null ? '费用 —' : (u.estimated ? '估算 ' : '') + '$' + dollars(u.cost_usd)
  return <small className="turn-usage">
    <span>{usageModels(u)} · 总耗时 {(u.duration_ms / 1000).toFixed(1)} 秒</span>
    <span>首字 {u.first_text_ms == null ? '—' : u.first_text_ms + ' ms'}</span>
    <span>{cost}</span>
    <UsageDetails row={u} agents={agents} />
    <UsageSummary row={u} />
  </small>
}

const toolLabels = new Map([
  ['mcp__equity-lab__strategies', '查询策略版本'],
  ['mcp__equity-lab__records', '查询研究记录'],
])

// Match the runtime's PDF allowlist and require provenance on this specific event.
const filingPdf = /^https:\/\/static\.cninfo\.com\.cn\/finalpage\/\d{4}-\d{2}-\d{2}\/\d+\.[Pp][Dd][Ff]$/

function OriginalSource({ item, links }: { item: Original; links?: string[] }) {
  const url = links?.includes(item.url) && filingPdf.test(item.url) && safeEvidenceUrl(item.url) ? item.url : null
  const pages = [...new Set(item.pages.filter(n => Number.isSafeInteger(n) && n > 0 && n <= 5000))]
  const digest = url && item.sha256 && /^[\da-f]{64}$/i.test(item.sha256) ? item.sha256 : null
  const verified = item.state === 'verified' && url && digest && pages.length > 0
  const conflict = item.state === 'conflict'
  return <article className="original-source">
    <div className="original-heading">
      <time>{item.date}</time>
      <span className={conflict ? 'unavailable' : verified ? 'ok' : 'partial'}>
        {conflict ? '原件存在冲突，需复核' : verified ? '证券代码和主题词已定位' : item.state === 'index_only' ? '仅有索引，原件未核对' : '原件核对失败'}
      </span>
      {item.correction && <span className="partial">更正或修订线索</span>}
    </div>
    <div className="original-links">
      <span>{item.title}</span>
      {url && (pages.length > 0 && digest && item.state !== 'index_only'
        ? pages.map(page => <a key={page} href={url + '#page=' + page} target="_blank" rel="noopener noreferrer">
            第 {page} 页</a>)
        : <a href={url} target="_blank" rel="noopener noreferrer">查看 PDF</a>)}
    </div>
    {digest && <details>
      <summary>SHA-256　{digest.slice(0, 12)}…</summary><code>{digest}</code>
    </details>}
  </article>
}

// Keep the source text intact for archiving. HTML, images and unverified links remain text.
function reply(text: string, sources?: ReadonlySet<string>): ReactNode[] {
  const nodes: ReactNode[] = []
  let cursor = 0
  for (const match of text.matchAll(/(!?)\[([^\[\]\r\n]+)\]\(([^()\s]+)\)|\*\*([^*\r\n]+)\*\*|`([^`\r\n]+)`/g)) {
    const [raw, image, label, url, bold, code] = match
    nodes.push(text.slice(cursor, match.index))
    if (code) nodes.push(<code key={match.index}>{code}</code>)
    else if (bold) nodes.push(<strong key={match.index}>{reply(bold, sources)}</strong>)
    else if (!image && sources?.has(url)) {
      nodes.push(<a key={match.index} href={url} target="_blank" rel="noopener noreferrer">{reply(label)}</a>)
    } else nodes.push(raw)
    cursor = match.index + raw.length
  }
  nodes.push(text.slice(cursor))
  return nodes
}

// Only convert complete, rectangular tables. Keep incomplete stream fragments visible.
function researchAnswer(text: string, sources?: ReadonlySet<string>) {
  const lines = text.split(/\r?\n/)
  const blocks: ReactNode[] = []
  const row = /^\s*\|.*\|\s*$/
  const heading = /^#{1,4}\s+(.+)$/
  for (let at = 0; at < lines.length;) {
    const i = at++
    if (!lines[i].trim()) continue
    const title = lines[i].match(heading)
    if (title) {
      blocks.push(<h3 key={i}>{reply(title[1], sources)}</h3>)
      continue
    }
    const table = row.test(lines[i])
    while (at < lines.length && lines[at].trim() && !heading.test(lines[at])
      && row.test(lines[at]) === table) at++
    const group = lines.slice(i, at)
    if (table && group.length >= 3) {
      const [headers, separators, ...rows] = group.map(line =>
        line.trim().slice(1, -1).split('|').map(cell => cell.trim()))
      if (headers.length === separators.length && separators.every(cell => /^:?-{3,}:?$/.test(cell))
        && rows.every(row => row.length === headers.length)) {
        blocks.push(<div className="answer-table" key={i}><table>
          <thead><tr>{headers.map((cell, j) => <th scope="col" key={j}>{reply(cell, sources)}</th>)}</tr></thead>
          <tbody>{rows.map((row, k) => <tr key={k}>
            {row.map((cell, j) => <td key={j}>{reply(cell, sources)}</td>)}
          </tr>)}</tbody>
        </table></div>)
        continue
      }
    }
    blocks.push(<p key={i}>{reply(group.join('\n'), sources)}</p>)
  }
  return blocks
}

function Transcript({ chat }: { chat: Chat }) {
  const feed = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  const latest = chat.rows.at(-1)
  // Rebuild in event order so later evidence cannot activate an earlier answer.
  const sources = new Map<string, Set<string>>()
  const [archive, setArchive] = useState<{ turn: string; answer: string }>()
  useEffect(() => {
    if (feed.current && (follow.current || latest?.type === 'user')) {
      feed.current.scrollTop = feed.current.scrollHeight
    }
  }, [chat.rows, latest])

  return <div ref={feed} className="feed" onScroll={event => {
    const el = event.currentTarget
    follow.current = el.scrollHeight - el.clientHeight - el.scrollTop < 72
  }}>
    <div className="column messages" role="log" aria-label="会话消息">
      {chat.rows.map((event, i) => {
        const { seq, type, text, turn, approval_id } = event
        const key = turn + '-' + seq
        if (type === 'user') return <div className="user" key={key}>{text}</div>
        if (type === 'done') {
          const last = chat.rows[i - 1]
          if (last?.type === 'delta' && last.turn === turn && last.text.trim()) {
            return <div className="turn-summary" key={key}><TurnUsage event={event} agents={chat.agents} />
              <button className="archive-answer" onClick={() => setArchive({ turn, answer: last.text })}>
                <Archive />归档回答</button></div>
          }
          return <div key={key} className="notice"><Check />{text || '已完成'}<TurnUsage event={event} agents={chat.agents} /></div>
        }
        if (type === 'delta') return <div className="response" key={key}>{researchAnswer(text, sources.get(turn))}</div>
        if (type === 'evidence') {
          const urls = sources.get(turn) ?? new Set<string>()
          for (const url of event.links ?? []) if (safeEvidenceUrl(url)) urls.add(url)
          sources.set(turn, urls)
          return <section key={key} className="evidence" aria-label="数据查询结果">
            <strong><ChartCandlestick />{text} · 数据查询结果</strong>
            <ul>{event.rows?.map(row => <li key={row.label}>{row.label}
              <span className={row.state}>{row.text}</span></li>)}</ul>
            {!!event.originals?.length && <section aria-label="公告原件">
              <p>日期采用公告披露日，日内可得时刻未知。定位标记不代表已核实公告全文。</p>
              {event.originals.map((item, index) =>
                <OriginalSource key={index} item={item} links={event.links} />)}
            </section>}
          </section>
        }
        if (type === 'approval') {
          const waiting = chat.active === turn && latest === event && !!approval_id
          return <div className="approval" key={key}>
            <strong><ShieldCheck />{waiting ? '请求执行工具' : '工具审批'}</strong>
            <div>{text}</div>
            {waiting && chat.observing && <p className="approval-hint">请先由工作台接手，再处理审批。</p>}
            {waiting && <div className="actions">
              <button disabled={chat.busy || chat.observing} onClick={() => chat.control({ approval_id, allow: false })}>拒绝</button>
              <button disabled={chat.busy || chat.observing} className="primary"
                onClick={() => chat.control({ approval_id, allow: true })}>批准</button>
            </div>}
          </div>
        }
        const Icon = type === 'tool' ? Wrench : type === 'decision' ? ShieldCheck
          : type === 'error' ? CircleAlert : Square
        return <div key={key} className={'notice ' + type}><Icon />
          {type === 'tool' ? toolLabels.get(text) ?? text : text}<TurnUsage event={event} agents={chat.agents} /></div>
      })}
      {chat.active && latest?.type !== 'approval' && latest?.type !== 'delta' &&
        <div role="status" className="notice"><LoaderCircle className="spin" />处理中…</div>}
    </div>
    {archive && chat.session && <ArchiveDialog token={chat.token} sessionId={chat.session.id}
      {...archive} close={() => setArchive(undefined)} />}
  </div>
}


function SpecialistModels({ chat }: { chat: Chat }) {
  const { agents, catalog, session, autoDispatch } = chat
  if (!autoDispatch || !agents || !catalog) return null
  const bindings = session ? (session.agent_models ?? {}) : catalog.defaults
  const assigned = agents.items.filter(({ id }) => id !== agents.default && bindings[id])
  if (!assigned.length) return null
  return <details className="specialist-models">
    <summary>{assigned.length} 个子 Agent 已单独指定模型</summary>
    {assigned.map(({ id, label }) => {
      const option = catalog.models.find(m => m.id === bindings[id])
      return <span key={id}>{label} · {option ? modelLabel(option, catalog.models) + '（' + option.provider + '）' : '模型不可用'}</span>
    })}
    {assigned.length < agents.items.length - 1 && <span>其他子 Agent 跟随当前会话的模型。</span>}
  </details>
}

export function ChatView({ chat, open }: { chat: Chat; open: (id: string) => void }) {
  const { active, busy, connection, session, context, observing, agents, agent, legacyAgent } = chat
  const input = useRef<HTMLTextAreaElement>(null)
  const [archiveRevision, reloadArchive] = useState(0)
  const empty = !chat.rows.length && !active
  const locked = !!active || busy || observing || connection !== 'ready'
  const missingAgent = !agent && !legacyAgent
  const models = chat.catalog?.models ?? []
  useEffect(() => {
    const field = input.current!
    field.style.height = 'auto'
    field.style.height = field.scrollHeight + 'px'
  }, [chat.draft])

  return <>
      {context && <ContextStrip context={context} open={open} />}
      <section className={empty ? 'welcome' : 'conversation'}>
        {empty ? <div className="intro"><Motif />
          {session?.sent && !session.seq
            ? <p role="status">此会话已有发送记录。服务重启后无法显示此前的对话正文，已保存的材料仍可查看。</p>
            : <h1>{context ? '想从哪里开始分析？' : '今天想研究什么？'}</h1>}
        </div>
          : <Transcript key={session?.id} chat={chat} />}
        <div className="column">
          {(chat.error || connection === 'offline') && <div role="alert" className="problem">
            <CircleAlert /><span>{connection === 'offline' ? '无法连接本地服务，请检查服务状态。' : chat.error}</span>
            {connection === 'offline'
              ? <button onClick={chat.connect}><RotateCw />重新连接</button>
              : <button aria-label="关闭提示" onClick={chat.dismissError}><X /></button>}
          </div>}
          {connection === 'ready' && missingAgent && <div className="problem" role="alert">
            <CircleAlert /><span>{!agents ? '未能加载研究角色，请重新连接。'
              : chat.autoDispatch ? '投研助手不可用，请检查主 Agent 配置。' : '此会话绑定的角色已不可用，请新建会话。'}</span>
            {!agents && <button onClick={chat.connect}><RotateCw />重新连接</button>}
          </div>}
          {chat.catalog && !chat.model && <p className="model-hint">
            {session ? '此会话没有可用的模型绑定。请选择模型开启新会话。' : '请选择模型，或前往'}
            <a href="#settings">模型与服务</a></p>}
          {session && !active && <Materials key={`materials:${session.id}`} token={chat.token}
            session={session} refresh={() => reloadArchive(n => n+1)} />}
          <ResearchTask key={`task:${session?.id ?? 'new'}`} archiveRevision={archiveRevision} chat={chat} />
          <SpecialistModels key={session?.id} chat={chat} />
          <form className="composer" onSubmit={event => { event.preventDefault(); void chat.send() }}>
            <textarea ref={input} aria-label="消息" rows={1} value={chat.draft} readOnly={busy} disabled={observing}
              placeholder={observing ? '工作台接手后可继续提问…'
                : context ? '围绕当前研究提问…' : empty && !session ? '输入股票代码、研究问题或策略想法…' : '继续提问…'}
              onChange={event => chat.setDraft(event.target.value, (event.nativeEvent as InputEvent).data === event.target.value)}
              onKeyDown={event => {
                if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing || event.keyCode === 229) return
                event.preventDefault()
                if (!active) void chat.send()
              }} />
            <div className="composer-bottom">
              <div className="chat-controls">
                <select aria-label="对话模型" value={chat.model?.id ?? ''}
                  title={chat.model ? modelLabel(chat.model, models) + (session ? ' · 切换型号将新建会话' : '') : '选择模型'}
                  disabled={locked || !models.length}
                  onChange={e => chat.switchModel(e.target.value)}>
                  {!chat.model && <option value="" disabled>选择模型</option>}
                  {models.map(m => <option key={m.id} value={m.id}>{modelLabel(m, models)}</option>)}
                </select>
                {!chat.autoDispatch && <span className="agent-binding" title="历史会话绑定的固定角色">
                  <Bot aria-hidden="true" />固定角色
                  <strong>{legacyAgent ? '原版投研助手' : agent?.label ?? '暂无可用角色'}</strong>
                </span>}
              </div>
              <span className="hint">Shift + Enter 换行</span>
              {active
                ? <button type="button" className="send stop" aria-label="停止生成" title="停止生成"
                    onClick={() => chat.control()} disabled={busy || observing}><Square fill="currentColor" /></button>
                : <button type="submit" className="send" aria-label="发送" title="发送"
                    disabled={locked || missingAgent || !chat.model || !chat.draft.trim()}><ArrowUp /></button>}
            </div>
          </form>
          {empty && !session && !context && !observing && <div className="starters" role="group" aria-label="快捷研究">
            {agents?.items.map(({ id, label }) => {
              const starter = starters.find(item => item.id === id)
              if (!starter) return null
              const { icon: Icon, text } = starter
              const selected = (chat.preferredAgent ?? agents.default) === id
              return <button key={id} type="button" aria-pressed={selected} disabled={locked}
                title={id === agents.default ? '自动分派 · ' + text
                  : selected ? '取消指定，按问题自动分派' : label + '本轮主答 · ' + text}
                onClick={() => { chat.chooseStarter(id, text); input.current?.focus() }}>
                <Icon />{label}
              </button>
            })}
          </div>}
        </div>
      </section>
      <footer className="chat-footer">AI 生成的内容可能有误，请核实关键数据。</footer>
  </>
}
