import { useLayoutEffect, useState } from 'react'
import { BookOpen, ChartLine, ChevronRight, LayoutDashboard, MessageCircle, Radar, Settings2, type LucideIcon } from 'lucide-react'

type Page = { hash: string; name: string; hint: string; icon?: LucideIcon }

const shortcuts: Page[] = [
  { hash: 'home', name: '首页', icon: LayoutDashboard, hint: '查看研究进展、待复核事项和风险' },
  { hash: 'chat', name: '研究对话', icon: MessageCircle, hint: '向 AI 提问，分析股票或设计策略' },
]
const settings: Page = { hash: 'settings', name: '模型与服务', icon: Settings2, hint: '选择模型、检查连接和查看用量' }
const groups = [
  { id: 'tracking', name: '选股与跟踪', icon: Radar, items: [
    { hash: 'watch', name: '自选股', hint: '管理分组，查看行情与快照' },
    { hash: 'analysis', name: '个股分析', hint: '分析个股基本面和技术面' },
    { hash: 'jobs', name: '定时任务', hint: '配置和检查自动执行的任务' },
    { hash: 'tracking-calendar', name: '事件日历', hint: '跟踪个股观察条件和截止日期' },
  ] },
  { id: 'research', name: '研究与复盘', icon: BookOpen, items: [
    { hash: 'reports', name: '研究文档', hint: '查看研究报告与来源' },
    { hash: 'theses', name: '论点分析', hint: '查看判断、评审和复盘' },
    { hash: 'events', name: '事件日历', hint: '跟踪观点和复核日期' },
  ] },
  { id: 'strategy', name: '策略与回测', icon: ChartLine, items: [
    { hash: 'strategies', name: '策略管理', hint: '定义交易规则，保存版本' },
    { hash: 'validation', name: '历史验证', hint: '回测单股或组合的历史表现' },
    { hash: 'paper', name: '模拟收益', hint: '从启用日起模拟持仓和盈亏' },
  ] },
]
export const pages: Page[] = [...shortcuts, ...groups.flatMap(group => group.items), settings,
  {hash:'pools', name:'研究与观察池', hint:''}, {hash:'chains', name:'产业链研究', hint:''},
  {hash:'lab', name:'策略实验室', hint:''}, {hash:'reviews', name:'投研评审', hint:''},
  {hash:'retrospectives', name:'判断复盘', hint:''},
]

export function Navigation({ current, go }: { current?: string; go: (hash: string) => void }) {
  const selected = groups.find(group => group.items.some(item => item.hash === current))?.id
  const [expanded, setExpanded] = useState(selected)
  useLayoutEffect(() => setExpanded(selected), [current, selected])

  function link({ hash, name, hint, icon: Icon }: Page) {
    return <button key={hash} aria-current={current === hash} onClick={() => go(hash)}
      aria-label={name} aria-description={hint} title={Icon ? hint : undefined}>
      {Icon && <Icon />}
      <span>{name}</span>
    </button>
  }

  return <nav className="menu" aria-label="工作台导航">
    {shortcuts.map(link)}
    <div className="menu-groups">
      {groups.map(({ id, name, icon: Icon, items }) => {
        const open = expanded === id
        return <div key={id}>
          <button aria-expanded={open} aria-controls={'menu-' + id} data-current={selected === id}
            onClick={() => setExpanded(open ? undefined : id)}>
            <Icon />{name}<ChevronRight className="menu-chevron" />
          </button>
          <div className="menu-items" id={'menu-' + id} hidden={!open}>
            {items.map(link)}
          </div>
        </div>
      })}
    </div>
    {link(settings)}
  </nav>
}
