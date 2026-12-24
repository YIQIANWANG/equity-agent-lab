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
    { hash: 'watch', name: '股票追踪', hint: '查行情，记录关注理由' },
    { hash: 'pools', name: '研究与观察池', hint: '管理候选股和策略触发条件' },
    { hash: 'events', name: '事件日历', hint: '跟踪关键事件和复核日期' },
    { hash: 'jobs', name: '定时任务', hint: '安排收盘后选股和分析' },
  ] },
  { id: 'research', name: '研究与复盘', icon: BookOpen, items: [
    { hash: 'reports', name: '研究报告', hint: '回看研究结论，比较版本' },
    { hash: 'chains', name: '产业链研究', hint: '梳理上下游和影响路径' },
    { hash: 'theses', name: '投资论点', hint: '记录假设、证据和失效条件' },
    { hash: 'reviews', name: '投研评审', hint: '让多个 AI 角色交叉核查' },
    { hash: 'retrospectives', name: '判断复盘', hint: '对照实际结果，找出偏差' },
  ] },
  { id: 'strategy', name: '策略与回测', icon: ChartLine, items: [
    { hash: 'strategies', name: '策略管理', hint: '定义交易规则，保存版本' },
    { hash: 'validation', name: '历史验证', hint: '回测单股或组合的历史表现' },
    { hash: 'lab', name: '策略实验室', hint: '比较多版本的样本外表现' },
    { hash: 'paper', name: '模拟收益', hint: '从启用日起模拟持仓和盈亏' },
  ] },
]
export const pages: Page[] = [...shortcuts, ...groups.flatMap(group => group.items), settings]

export function Navigation({ current, go }: { current?: string; go: (hash: string) => void }) {
  const selected = groups.find(group => group.items.some(item => item.hash === current))?.id
  const [expanded, setExpanded] = useState(selected)
  useLayoutEffect(() => setExpanded(selected), [current, selected])

  function link({ hash, name, hint, icon: Icon }: Page) {
    return <button key={hash} aria-current={current === hash} onClick={() => go(hash)}
      aria-label={name} aria-description={hint} title={Icon ? hint : undefined}>
      {Icon && <Icon />}
      <span>{name}{!Icon && <small>{hint}</small>}</span>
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
