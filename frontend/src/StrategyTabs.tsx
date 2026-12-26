import { CalendarDays, ChartCandlestick } from 'lucide-react'
import './strategy-tabs.css'

export type StrategyPeriod = 'minute' | 'daily'

export function StrategyTabs({period, onChange}: {
  period: StrategyPeriod; onChange: (period: StrategyPeriod) => void
}) {
  return <div className="strategy-tabs" role="group" aria-label="策略周期">
    <button type="button" aria-pressed={period === 'minute'} onClick={() => onChange('minute')}>
      <ChartCandlestick />盘中策略
    </button>
    <button type="button" aria-pressed={period === 'daily'} onClick={() => onChange('daily')}>
      <CalendarDays />日线策略
    </button>
  </div>
}
