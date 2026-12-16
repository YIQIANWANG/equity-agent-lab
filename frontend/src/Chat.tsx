import { type ReactNode, useEffect, useRef, useState } from 'react'
import {
  Archive, ArrowUp, ChartCandlestick, Check, CircleAlert, FileChartColumn,
  FlaskConical, LoaderCircle, RotateCw,
  ShieldCheck, Square, Wrench, X,
} from 'lucide-react'
import { useChat } from './useChat'
import { ContextStrip } from './Results'
import { ArchiveDialog } from './Reports'
import type { ModelRole, ChatEvent } from './api'

const starters = [
  { icon: ChartCandlestick, label: '个股分析', text: '分析贵州茅台，结合行情、走势、财报、公告和新闻，解释估值与主要风险。请注明来源、时点和证据缺口。' },
  { icon: FlaskConical, label: '策略回测', text: '帮我设计一个连跌三天后买入、持有五个交易日的回测方案。' },
  { icon: FileChartColumn, label: '财报解读', text: '对比贵州茅台（600519.SH）最近两年年报的营收、净利润和净资产收益率。' },
]

export function Mark() {
  return <svg viewBox="0 0 32 32" className="mark" aria-hidden="true">
    <rect width="32" height="32" rx="9" fill="currentColor" />
    <g fill="white" transform="translate(4 0) skewX(-10)">
      <rect x="6" y="15" width="4" height="10" rx="1" opacity=".68" />
      <rect x="13" y="10" width="4" height="15" rx="1" opacity=".85" />
      <rect x="20" y="6" width="4" height="19" rx="1" />
    </g>
  </svg>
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

function TurnUsage({ event }: { event: ChatEvent }) {
  const u = event.usage
  if (event.usage_error) return <small className="turn-usage">用量暂未记录</small>
  if (!u) return null
  const cost = u.cost_usd == null ? '费用未知' : (u.estimated ? '估算 ' : '') +
    '$' + (u.cost_usd > 0 && u.cost_usd < 0.000001 ? '<0.000001' : Number(u.cost_usd.toFixed(6)))
  return <small className="turn-usage">
    <span>{u.model} · {(u.duration_ms / 1000).toFixed(1)} 秒</span>
    <span>输入 {u.input_tokens ?? '—'} / 输出 {u.output_tokens ?? '—'} Token</span>
    <span>{cost}</span>
  </small>
}

const toolLabels = new Map([
  ['mcp__equity-lab__strategies', '查询策略版本'],
  ['mcp__equity-lab__records', '查询研究记录'],
  ['mcp__equity-lab__sample', '预览合成回测样本'],
  ['mcp__equity-lab__replay', '复算合成组合样本'],
])

const evidenceHosts = new Set([
  'static.cninfo.com.cn', 'www.cninfo.com.cn',
  'finance.eastmoney.com', 'stock.eastmoney.com', 'data.eastmoney.com',
  'fund.eastmoney.com', 'bank.eastmoney.com', 'money.eastmoney.com', 'insurance.eastmoney.com',
])

function safeEvidenceUrl(raw: string) {
  if (!/^https:\/\//i.test(raw) || /[\s\\]/.test(raw)) return false
  try {
    const url = new URL(raw)
    return url.protocol === 'https:' && !url.username && !url.password && !url.port && evidenceHosts.has(url.hostname)
  } catch {
    return false
  }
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
            return <div className="turn-summary" key={key}><TurnUsage event={event} />
              <button className="archive-answer" onClick={() => setArchive({ turn, answer: last.text })}>
                <Archive />归档回答</button></div>
          }
          return <div key={key} className="notice"><Check />{text || '已完成'}<TurnUsage event={event} /></div>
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
          {type === 'tool' ? toolLabels.get(text) ?? text : text}<TurnUsage event={event} /></div>
      })}
      {chat.active && latest?.type !== 'approval' && latest?.type !== 'delta' &&
        <div role="status" className="notice"><LoaderCircle className="spin" />处理中…</div>}
    </div>
    {archive && chat.session && <ArchiveDialog token={chat.token} sessionId={chat.session.id}
      {...archive} close={() => setArchive(undefined)} />}
  </div>
}


export function ChatView({ chat, open }: { chat: Chat; open: (id: string) => void }) {
  const { active, busy, connection, session, observing } = chat
  const input = useRef<HTMLTextAreaElement>(null)
  const empty = !chat.rows.length && !active
  const locked = !!active || busy || observing || connection !== 'ready'
  useEffect(() => {
    const field = input.current!
    field.style.height = 'auto'
    field.style.height = field.scrollHeight + 'px'
  }, [chat.draft])

  return <>
      {session?.context && <ContextStrip key={session.id} context={session.context}
        token={chat.token} open={open} turn={chat.rows.at(-1)} />}
      <section className={empty ? 'welcome' : 'conversation'}>
        {empty ? <div className="intro"><Motif /><h1>{session?.context ? '想从哪里开始分析？' : '今天想研究什么？'}</h1></div>
          : <Transcript key={session?.id} chat={chat} />}
        <div className="column">
          {(chat.error || connection === 'offline') && <div role="alert" className="problem">
            <CircleAlert /><span>{connection === 'offline' ? '无法连接本地服务，请检查服务状态。' : chat.error}</span>
            {connection === 'offline'
              ? <button onClick={chat.connect}><RotateCw />重新连接</button>
              : <button aria-label="关闭提示" onClick={chat.dismissError}><X /></button>}
          </div>}
          {chat.catalog && !chat.model && <p className="model-hint">
            {session ? '此会话没有可用的模型绑定。请选择模型开启新会话。' : '请选择模型，或前往'}
            <a href="#settings">模型与服务</a></p>}
          <form className="composer" onSubmit={event => { event.preventDefault(); void chat.send() }}>
            <textarea ref={input} aria-label="消息" rows={1} value={chat.draft} readOnly={busy} disabled={observing}
              placeholder={observing ? '工作台接手后可继续提问…'
                : session?.context ? '围绕当前研究提问…' : empty ? '输入股票代码、研究问题或策略想法…' : '继续提问…'}
              onChange={event => chat.setDraft(event.target.value)}
              onKeyDown={event => {
                if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing || event.keyCode === 229) return
                event.preventDefault()
                if (!active) void chat.send()
              }} />
            <div className="composer-bottom">
              <div className="agent"><Mark />
                <select aria-label="研究角色" disabled={locked} value={chat.role}
                  onChange={e => chat.switchModel('', e.target.value as ModelRole)}>
                  <option value="chat">通用</option><option value="stock">股票分析</option>
                  <option value="strategy">策略研究</option>
                  {chat.role === 'job' && <option value="job" disabled>定时任务</option>}
                </select>
                <select aria-label="对话模型" value={chat.model?.id ?? ''}
                  disabled={locked || !chat.catalog?.models.length}
                  onChange={e => chat.switchModel(e.target.value)}>
                  {!chat.model && <option value="" disabled>选择模型</option>}
                  {chat.catalog?.models.map(m => <option key={m.id} value={m.id}>
                    {m.model} · {m.mode === 'desktop' ? '桌面 GPT' : m.provider}
                  </option>)}
                </select>
              </div>
              <span className="hint">Shift + Enter 换行</span>
              {active
                ? <button type="button" className="send stop" aria-label="停止生成" title="停止生成"
                    onClick={() => chat.control()} disabled={busy || observing}><Square fill="currentColor" /></button>
                : <button type="submit" className="send" aria-label="发送" title="发送"
                    disabled={busy || observing || !chat.model || !chat.draft.trim() || connection !== 'ready'}><ArrowUp /></button>}
            </div>
          </form>
          {empty && !session?.context && !observing && <div className="starters">
            {starters.map(({ icon: Icon, label, text }) => <button key={label} title={text} disabled={busy}
              onClick={() => { chat.setDraft(text); input.current?.focus() }}><Icon />{label}</button>)}
          </div>}
        </div>
      </section>
      <footer className="chat-footer">AI 生成的内容可能有误，请核实关键数据。</footer>
  </>
}
