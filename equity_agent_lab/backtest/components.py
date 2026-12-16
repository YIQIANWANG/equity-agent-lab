"""Close-time filters and position risk for component strategies. No I/O."""
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from .data import _number, fingerprint


@dataclass(frozen=True)
class Market:
    index: Optional[str] = None
    above_sma: Optional[int] = None


@dataclass(frozen=True)
class Universe:
    source: Optional[str] = None
    known_on: Optional[str] = None
    symbols: Optional[tuple[str, ...]] = None


@dataclass(frozen=True)
class Factors:
    lookback: Optional[int] = None
    min_pct: Optional[Decimal] = None
    max_pct: Optional[Decimal] = None

    def allows(self, closes, raw):
        n = self.lookback
        if n is None:
            return True
        if len(closes) <= n:
            return False
        # Only dividends earned during the window belong in the return.
        gain = (closes[-1] - closes[-n - 1]) * 100
        initial = raw[-n - 1]
        return ((self.min_pct is None or gain >= initial * self.min_pct)
                and (self.max_pct is None or gain <= initial * self.max_pct))


@dataclass(frozen=True)
class Risk:
    max_position_pct: Optional[Decimal] = None
    stop_loss_pct: Optional[Decimal] = None
    take_profit_pct: Optional[Decimal] = None

    def trigger(self, gain, fill_price):
        if self.stop_loss_pct is not None and gain * 100 <= -fill_price * self.stop_loss_pct:
            return "stop_loss"
        if self.take_profit_pct is not None and gain * 100 >= fill_price * self.take_profit_pct:
            return "take_profit"
        return None


@dataclass(frozen=True)
class Execution:
    timing: str
    on_blocked: str


def market_gate(strategy, rows):
    """Each date sees only its own prefix, including the anchor of a holdout."""
    if not strategy.market_index:
        return None
    n = strategy.market.above_sma
    levels, allowed = [], {}
    total = Decimal(0)
    for row in rows:
        level = _number(row.get("close"), "指数收盘点位")
        if level <= 0:
            raise ValueError("指数收盘点位必须为正")
        levels.append(level)
        total += level
        if len(levels) > n:
            total -= levels[-n - 1]
        allowed[row["date"]] = len(levels) >= n and level * n > total
    return allowed


def market_inputs(strategy, bars, benchmark, digest, source):
    """Bind the exact index series to the stock input without storing either."""
    if not strategy.market_index:
        return None, digest
    if (not isinstance(benchmark, dict) or benchmark.get("kind") != "benchmark"
            or benchmark.get("symbol") != strategy.market_index
            or benchmark.get("currency") != "CNY" or benchmark.get("timezone") != "Asia/Shanghai"
            or benchmark.get("source") not in ("csindex", "synthetic")):
        raise ValueError("市场环境需要同代码、来源明确、时区与币种匹配的基准指数")
    if (source == "synthetic") != (benchmark["source"] == "synthetic"):
        raise ValueError("个股和指数不能混用合成数据与真实数据")
    rows = benchmark.get("data")
    if (not isinstance(rows, list) or len(rows) != len(bars)
            or any(not isinstance(row, dict) or row.get("date") != bar.day.isoformat()
                   for row, bar in zip(rows, bars))):
        raise ValueError("指数日期须与个股交易日逐日一致，包含停牌日")
    gate = market_gate(strategy, rows)
    levels = [[r["date"], str(Decimal(str(r["close"])).normalize())] for r in rows]
    return gate, fingerprint([digest, strategy.market_index, benchmark["source"], levels])
