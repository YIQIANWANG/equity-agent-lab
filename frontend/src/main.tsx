import { createRoot } from 'react-dom/client'
import { useEffect, useRef, useState } from 'react'
import {
  Archive, ArchiveRestore, History, Trash2, ArrowLeftRight, ChevronRight, CircleAlert, MessageSquare, PanelLeft, Plus, RotateCw, X,
} from 'lucide-react'
import { ChatView, Mark } from './Chat'
import { Navigation, pages } from './Navigation'
import { CalendarView } from './CalendarView'
import { Analysis } from './Analysis'
import { Dashboard } from './Dashboard'
import { RecordDetail } from './Results'
import { Watch } from './Watch'
import { Reports } from './Reports'
import { Theses } from './Theses'
import { Reviews } from './Reviews'
import { Retrospectives } from './Retrospectives'
import { Chains } from './Chains'
import { Events } from './Events'
import { Pools } from './Pools'
import { Jobs } from './Jobs'
import { Settings } from './Settings'
import { Paper } from './Paper'
import { Validation } from './Validation'
import { Lab } from './Lab'
import { Strategies } from './Strategies'
import { useChat } from './useChat'
import './style.css'
import './workspace.css'
import './select.css'

const statuses = { loading: '连接中', ready: '本地服务已连接', reconnecting: '重新连接中', offline: '连接已断开' }
const narrow = '(max-width: 760px)'

function App() {
  const chat = useChat()
  const { active, busy, connection, session, token } = chat
  const [sidebar, setSidebar] = useState(() => !matchMedia(narrow).matches)
  const [archived, setArchived] = useState(false)
  const historyDialog = useRef<HTMLDialogElement>(null)
  const [query, search] = useState('')
  const [hash, setHash] = useState(location.hash.slice(1))
  const record = hash.match(/^record\/([a-zA-Z0-9_-]{1,80})$/)?.[1]
  const watch = hash.match(/^watch\/([a-zA-Z0-9_.-]{1,80})(?:\/([0-9]+))?$/)
  const watchId = watch?.[1]
  const reportId = hash.match(/^reports\/([a-zA-Z0-9_-]{1,80})$/)?.[1]
  const strategyId = hash.match(/^strategies\/([a-f0-9]{64})$/)?.[1]
  const jobId = hash.match(/^jobs\/([a-f0-9]{64})$/)?.[1]
  const section = hash.startsWith('analysis/') ? 'analysis' : jobId ? 'jobs' : strategyId ? 'strategies' : hash.startsWith('chains/') ? 'chains' : hash.startsWith('theses/') ? 'theses'
    : hash.startsWith('reviews/') ? 'reviews'
    : hash.startsWith('retrospectives/') ? 'retrospectives'
    : hash.startsWith('events/') ? 'events' : hash.startsWith('lab/') ? 'lab'
    : hash.startsWith('pools/') ? 'pools' : hash.startsWith('paper/') ? 'paper'
    : reportId ? 'reports' : watchId ? 'watch' : hash
  const page = pages.find(view => view.hash === section) ?? pages[0]
  const inChat = !record && page.hash === 'chat'
  const approval = active && chat.rows.at(-1)?.type === 'approval'

  useEffect(() => {
    const small = matchMedia(narrow)
    const resize = () => setSidebar(!small.matches)
    const route = () => {
      setHash(location.hash.slice(1))
      if (small.matches) setSidebar(false)
    }
    small.addEventListener('change', resize)
    window.addEventListener('hashchange', route)
    return () => {
      small.removeEventListener('change', resize)
      window.removeEventListener('hashchange', route)
    }
  }, [])

  function go(target: string) {
    location.hash = target
    if (matchMedia(narrow).matches) setSidebar(false)
  }

  function choose(id: string) {
    setArchived(false)
    chat.select(id)
    go('chat')
  }

  const open = (id: string) => go('record/' + id)
  const { discuss } = chat
  const visibleSessions = chat.sessions.filter(item => !!item.archived === archived)
  const parent = ({lab: 'validation', pools: 'watch', chains: 'reports', reviews: 'theses',
    retrospectives: 'theses'} as Record<string,string>)[page.hash] ?? page.hash

  return <div className="workbench" onKeyDown={event => {
    if (event.key === 'Escape' && !(event.target as Element).closest('select')) setSidebar(false)
  }}>
    {sidebar && <button aria-label="关闭侧栏" className="shade" onClick={() => setSidebar(false)} />}
    {sidebar && <aside className="side">
      <button className="brand" onClick={() => go('home')}><Mark />Equity Agent Lab</button>
      <button className="new primary" onClick={() => choose('')} disabled={busy}><Plus />新建会话</button>
      <Navigation current={record ? undefined : parent} go={go} />
      <div className="session-tabs">
        <button aria-pressed={!archived} onClick={() => setArchived(false)}>最近会话</button>
        <button aria-pressed={archived} onClick={() => setArchived(true)}>已归档</button>
      </div>
      <nav className="recent" aria-label="会话列表">
        {!visibleSessions.length && <p>{archived ? '暂无归档会话。' : '发送第一条消息后，会话将显示在这里。'}</p>}
        {visibleSessions.map(item => {
          const title = item.context?.label ?? item.title
          const locked = busy || !!item.active || item.owner !== 'web'
          return <div className="session-row" key={item.id}>
            <button className="session" disabled={busy || archived} title={title}
              aria-current={inChat && item.id === session?.id} onClick={() => choose(item.id)}>
              <MessageSquare /><span>{title}</span>{item.active && <i />}
            </button>
            <button className="icon" disabled={locked} aria-label={archived ? '恢复会话' : '归档会话'}
              title={archived ? '恢复至最近会话' : '移至已归档'}
              onClick={() => void chat.changeStatus(item.id, archived ? 'restore' : 'archive')}>
              {archived ? <ArchiveRestore /> : <Archive />}</button>
            <button className="icon" disabled={locked} title="删除会话" aria-label="删除会话"
              onClick={() => { if (window.confirm('从工作台删除「' + title + '」？无法从列表恢复。已存研究成果和 DSH 日志会保留。'))
                void chat.changeStatus(item.id, 'delete') }}><Trash2 /></button>
          </div>
        })}
      </nav>
      <div className="aside-note">对话内容仅在本次服务运行期间可见。</div>
    </aside>}
    <main className="main">
      <header className="topbar">
        <button className="icon" aria-label="切换侧栏" aria-expanded={sidebar}
          onClick={() => setSidebar(!sidebar)}><PanelLeft /></button>
        <strong>{record ? '成果详情' : page.name}</strong>
        {session && inChat && <><ChevronRight className="separator" /><span className="title">{session.title}</span></>}
        {inChat && <button className="history-open" aria-label="历史会话" title="历史会话"
          onClick={() => { search(''); historyDialog.current?.showModal() }}><History /><span>历史会话</span></button>}
        {!inChat && approval && <button className="pending" onClick={() => go('chat')}>待审批</button>}
        <button title="查看模型与服务状态" className={'connection ' + connection} onClick={() => go('settings')}>
          <i />{statuses[connection]}</button>
      </header>
      {inChat && <dialog ref={historyDialog} className="history-dialog" aria-label="历史会话"
        onKeyDown={e => e.stopPropagation()}>
        <div className="panel-title"><h2>历史会话</h2>
          <button className="icon" aria-label="关闭历史会话" onClick={() => historyDialog.current?.close()}><X /></button>
        </div>
        <input type="search" aria-label="搜索会话" placeholder="搜索会话标题或关联材料" value={query}
          onChange={e => search(e.target.value)} />
        <div className="history-list">
          {chat.sessions.filter(item => [item.title, item.context?.label].some(value =>
            value?.toLowerCase().includes(query.trim().toLowerCase()))).map(item =>
            <button key={item.id} disabled={busy || (item.archived && (!!item.active || item.owner !== 'web'))}
              onClick={() => {
                if (item.archived) void chat.changeStatus(item.id, 'restore')
                else { historyDialog.current?.close(); choose(item.id) }
              }}>
              <MessageSquare /><span>{item.context?.label || item.title}
                {item.context?.label && <small>{item.title}</small>}</span>
              <span>{item.archived ? '已归档 · 恢复' : '打开'}</span>
            </button>)}
          <p>没有匹配的会话</p>
        </div>
        <p>服务重启后仍可查找会话和已保存的材料。聊天正文仅在本次服务运行期间可见。</p>
      </dialog>}
      {inChat && session && chat.desktop && <div className="column handoff">
        <span role="status">{chat.observing ? '桌面端控制 · 工作台只读' : '工作台控制'}</span>
        <button className={chat.observing ? 'primary' : 'quiet'} disabled={busy || connection !== 'ready'}
          onClick={chat.handoff}><ArrowLeftRight />{chat.observing ? '工作台接手' : '交给桌面端'}</button>
      </div>}
      {!inChat && (connection === 'offline' || chat.error) && <div role="alert" className="problem">
        <CircleAlert /><span>{chat.error || '本地服务连接中断，请重新连接。'}</span>
        {connection === 'offline' ? <button onClick={chat.connect}><RotateCw />重新连接</button>
          : <button aria-label="关闭提示" onClick={chat.dismissError}><X /></button>}
      </div>}
      {inChat ? <ChatView chat={chat} open={open} /> : token &&
        <div className="page-scroll" key={hash}>
          <div className="page">
            {record ? <RecordDetail token={token} id={record} discuss={discuss} />
              : page.hash === 'settings' && chat.catalog ? <Settings token={token} catalog={chat.catalog} agents={chat.agents}
                connected={connection === 'ready'} refresh={chat.refreshModels} />
              : page.hash === 'jobs' && chat.catalog ? <Jobs token={token} open={open} choose={choose} catalog={chat.catalog} initialId={jobId} />
              : page.hash === 'reports' ? <Reports token={token} id={reportId} discuss={discuss} />
              : page.hash === 'theses' ? <Theses token={token} route={hash} discuss={discuss} />
              : page.hash === 'reviews' && chat.catalog ? <Reviews key={token} token={token} route={hash}
                  connected={connection === 'ready'} catalog={chat.catalog} discuss={discuss} />
              : page.hash === 'retrospectives' ? <Retrospectives key={token} token={token} route={hash}
                  connected={connection === 'ready'} discuss={discuss} />
              : page.hash === 'chains' ? <Chains token={token} route={hash} discuss={discuss} />
              : page.hash === 'analysis' ? <Analysis token={token} catalog={chat.catalog} symbol={hash.split('/')[1]} />
              : page.hash === 'tracking-calendar' ? <CalendarView token={token} scope="stock" />
              : hash === 'events' ? <CalendarView token={token} scope="research" />
              : page.hash === 'events' ? <Events key={token} token={token} route={hash === 'events/all' ? 'events' : hash} discuss={discuss} />
              : page.hash === 'watch' ? <Watch token={token} id={watchId}
                  revision={watch?.[2] ? Number(watch[2]) : undefined} discuss={discuss} />
              : page.hash === 'pools' ? <Pools key={token} token={token} route={hash}
                  connected={connection === 'ready'} discuss={discuss} />
              : page.hash === 'paper' ? <Paper token={token} id={hash === 'paper' ? undefined : hash.slice(6)} />
              : page.hash === 'validation' ? <Validation token={token} open={open} />
              : page.hash === 'lab' ? <Lab key={token} token={token} route={hash}
                  connected={connection === 'ready'} discuss={discuss} />
              : page.hash === 'strategies' ? <Strategies token={token} discuss={discuss} open={open} initialId={strategyId} />
              : <Dashboard key={token} token={token} />}
          </div>
        </div>}
    </main>
  </div>
}

createRoot(document.getElementById('root')!).render(<App />)
