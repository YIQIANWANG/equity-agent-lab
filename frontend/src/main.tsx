import { createRoot } from 'react-dom/client'
import { useEffect, useState } from 'react'
import {
  ArrowLeftRight, Blocks, BookOpen, CalendarClock, CalendarDays, ChartLine, ChevronRight, CircleAlert, LayoutDashboard, MessageCircle,
  FlaskConical, History, ListChecks, MessageSquare, Network, NotebookPen, PanelLeft, Plus, RotateCw, Settings2, Star, Users, WalletCards, X,
} from 'lucide-react'
import { ChatView, Mark } from './Chat'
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

const pages = [
  { hash: 'home', name: '首页', icon: LayoutDashboard },
  { hash: 'chat', name: '研究对话', icon: MessageCircle },
  { hash: 'strategies', name: '策略管理', icon: Blocks },
  { hash: 'validation', name: '历史验证', icon: ChartLine },
  { hash: 'lab', name: '策略实验室', icon: FlaskConical },
  { hash: 'paper', name: '模拟收益', icon: WalletCards },
  { hash: 'watch', name: '股票追踪', icon: Star },
  { hash: 'pools', name: '研究与观察池', icon: ListChecks },
  { hash: 'reports', name: '研究报告', icon: BookOpen },
  { hash: 'theses', name: '投资论点', icon: NotebookPen },
  { hash: 'reviews', name: '投研评审', icon: Users },
  { hash: 'retrospectives', name: '判断复盘', icon: History },
  { hash: 'chains', name: '产业链研究', icon: Network },
  { hash: 'events', name: '事件日历', icon: CalendarDays },
  { hash: 'jobs', name: '定时任务', icon: CalendarClock },
  { hash: 'settings', name: '模型与服务', icon: Settings2 },
]
const statuses = { loading: '连接中', ready: '本地服务已连接', reconnecting: '重新连接中', offline: '连接已断开' }
const narrow = '(max-width: 760px)'

function App() {
  const chat = useChat()
  const { active, busy, connection, session, token } = chat
  const [sidebar, setSidebar] = useState(() => !matchMedia(narrow).matches)
  const [hash, setHash] = useState(location.hash.slice(1))
  const record = hash.match(/^record\/([a-zA-Z0-9_-]{1,80})$/)?.[1]
  const watch = hash.match(/^watch\/([a-zA-Z0-9_.-]{1,80})(?:\/([0-9]+))?$/)
  const watchId = watch?.[1]
  const reportId = hash.match(/^reports\/([a-zA-Z0-9_-]{1,80})$/)?.[1]
  const strategyId = hash.match(/^strategies\/([a-f0-9]{64})$/)?.[1]
  const jobId = hash.match(/^jobs\/([a-f0-9]{64})$/)?.[1]
  const section = jobId ? 'jobs' : strategyId ? 'strategies' : hash.startsWith('chains/') ? 'chains' : hash.startsWith('theses/') ? 'theses'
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
    chat.select(id)
    go('chat')
  }

  const open = (id: string) => go('record/' + id)
  const { discuss } = chat

  return <div className="workbench" onKeyDown={event => { if (event.key === 'Escape') setSidebar(false) }}>
    {sidebar && <button aria-label="关闭侧栏" className="shade" onClick={() => setSidebar(false)} />}
    {sidebar && <aside className="side">
      <button className="brand" onClick={() => go('home')}><Mark />Equity Agent Lab</button>
      <nav className="menu" aria-label="工作台导航">
        {pages.map(({ hash: route, name, icon: Icon }) =>
          <button key={route} aria-current={!record && page.hash === route} onClick={() => go(route)}>
            <Icon />{name}
          </button>)}
      </nav>
      <button className="new primary" onClick={() => choose('')} disabled={busy}><Plus />新建会话</button>
      <div className="label">最近会话</div>
      <nav className="recent" aria-label="会话列表">
        {chat.sessions.length === 0 && <p>发送第一条消息后，会话将显示在这里。</p>}
        {chat.sessions.map(item => <button key={item.id} className="session" disabled={busy}
          title={item.context?.label ?? item.title} aria-current={inChat && item.id === session?.id}
          onClick={() => choose(item.id)}>
          <MessageSquare /><span>{item.context?.label ?? item.title}</span>{item.active && <i />}
        </button>)}
      </nav>
      <div className="aside-note">对话内容仅在本次服务运行期间可见。</div>
    </aside>}
    <main className="main">
      <header className="topbar">
        <button className="icon" aria-label="切换侧栏" aria-expanded={sidebar}
          onClick={() => setSidebar(!sidebar)}><PanelLeft /></button>
        <strong>{record ? '成果详情' : page.name}</strong>
        {session && inChat && <><ChevronRight className="separator" /><span className="title">{session.title}</span></>}
        {!inChat && approval && <button className="pending" onClick={() => go('chat')}>待审批</button>}
        <button title="查看模型与服务状态" className={'connection ' + connection} onClick={() => go('settings')}>
          <i />{statuses[connection]}</button>
      </header>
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
              : page.hash === 'settings' && chat.catalog ? <Settings token={token} catalog={chat.catalog}
                connected={connection === 'ready'} refresh={chat.refreshModels} />
              : page.hash === 'jobs' && chat.catalog ? <Jobs token={token} open={open} choose={choose} catalog={chat.catalog} initialId={jobId} />
              : page.hash === 'reports' ? <Reports token={token} id={reportId} discuss={discuss} />
              : page.hash === 'theses' ? <Theses token={token} route={hash} discuss={discuss} />
              : page.hash === 'reviews' && chat.catalog ? <Reviews key={token} token={token} route={hash}
                  connected={connection === 'ready'} catalog={chat.catalog} discuss={discuss} />
              : page.hash === 'retrospectives' ? <Retrospectives key={token} token={token} route={hash}
                  connected={connection === 'ready'} discuss={discuss} />
              : page.hash === 'chains' ? <Chains token={token} route={hash} discuss={discuss} />
              : page.hash === 'events' ? <Events key={token} token={token} route={hash} discuss={discuss} />
              : page.hash === 'watch' ? <Watch token={token} id={watchId}
                  revision={watch?.[2] ? Number(watch[2]) : undefined} discuss={discuss} />
              : page.hash === 'pools' ? <Pools key={token} token={token} route={hash}
                  connected={connection === 'ready'} discuss={discuss} />
              : page.hash === 'paper' ? <Paper token={token} id={hash === 'paper' ? undefined : hash.slice(6)} />
              : page.hash === 'validation' ? <Validation token={token} open={open} />
              : page.hash === 'lab' ? <Lab key={token} token={token} route={hash}
                  connected={connection === 'ready'} discuss={discuss} />
              : page.hash === 'strategies' ? <Strategies token={token} discuss={discuss} open={open} initialId={strategyId} />
              : <Dashboard key={token} token={token} sessions={chat.sessions.length} catalog={chat.catalog}
                  connected={connection === 'ready'} discuss={discuss} />}
          </div>
        </div>}
    </main>
  </div>
}

createRoot(document.getElementById('root')!).render(<App />)
