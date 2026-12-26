"""Point-in-time factors on validated unadjusted daily bars. No data fetching."""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext
from statistics import variance

from ..backtest.data import Bar
from ..market.common import DataError
from ..market.disclosures import _METRICS

_WINDOW = frozenset({"momentum_pct", "max_drawdown_pct", "volatility_pct"})
FINANCIAL_FACTORS = frozenset({"weighted_roe_pct", "basic_eps", "pe",
                               "net_profit_parent", "revenue"})
FACTORS = _WINDOW | FINANCIAL_FACTORS | {"dividend_yield_pct"}


class NonPositiveEarnings(ValueError):
    """A verified, ineligible denominator for PE, distinct from missing evidence."""

    def __init__(self, eps):
        super().__init__("pe 要求年报基本每股收益为正")
        self.eps = eps


def _window(bars: list[Bar], n: int) -> dict[str, Decimal]:
    """Mark one share plus cash from ex-dates strictly after the starting close."""
    if len(bars) <= n:
        raise ValueError(f"计算 {n} 段收益至少需要 {n + 1} 个交易日")
    # A blocked starting session needs a valid mark from before the window.
    initial = next((bars[i].close for i in range(len(bars) - n - 1, -1, -1)
                    if not bars[i].blocked), None)
    if initial is None:
        raise ValueError("窗口起点停牌或零量，缺少此前有效收盘价")
    cash = drawdown = Decimal(0)
    peak = previous = initial
    returns = []
    for bar in bars[-n:]:
        equity = previous
        if not bar.blocked:
            cash += bar.dividend
            equity = bar.close + cash
        returns.append((equity - previous) / previous)
        peak = max(peak, equity)
        drawdown = max(drawdown, (peak - equity) / peak)
        previous = equity
    return {
        "momentum_pct": (previous - initial) * 100 / initial,
        "max_drawdown_pct": drawdown * 100,
        # Keep the two Decimal rounding steps used in the original factor fingerprints.
        "volatility_pct": variance(returns).sqrt() * Decimal(252).sqrt() * 100,
    }


def _report_date(report: dict, key: str) -> date:
    try:
        day = date.fromisoformat(report[key])
        if day.isoformat() != report[key]:
            raise ValueError
        return day
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"财报 {key} 日期缺失或无效") from None


def reported_metrics(report: dict | None, as_of: date, names: set[str]) -> dict[str, Decimal]:
    """Read disclosed M1 fields without requiring a price for financial analysis."""
    if not isinstance(report, dict) or report.get("kind") != "financials":
        raise ValueError("缺少指定报告期的财务摘要")
    if (report.get("source") not in ("eastmoney", "synthetic")
            or report.get("report") != "RPT_F10_FINANCE_MAINFINADATA"
            or report.get("currency") != "CNY" or report.get("timezone") != "Asia/Shanghai"):
        raise ValueError("财报来源、表名、币种或时区不符")
    period = _report_date(report, "period")
    if (period.month, period.day) not in {(3, 31), (6, 30), (9, 30), (12, 31)}:
        raise ValueError("财报报告期必须为自然季末")
    cutoff = _report_date(report, "as_of")
    if cutoff > as_of:
        raise ValueError("财报资料截止日晚于研究日")
    for key in ("notice_date", "update_date"):
        day = _report_date(report, key)
        if not period <= day <= cutoff or day >= as_of:
            raise ValueError(f"财报 {key} 须在报告期末至资料截止日之间且严格早于研究日")

    metrics = report.get("data")
    if not isinstance(metrics, dict):
        raise DataError("缺少财务指标")
    if not names or not names <= _METRICS.keys():
        raise ValueError("需要指定有效的财报字段")
    result = {}
    for name in sorted(names):
        metric = metrics.get(name)
        field, _, unit = _METRICS[name]
        if not isinstance(metric, dict) or metric.get("field") != field or metric.get("unit") != unit:
            raise ValueError(f"财务指标 {name} 缺失或原字段、单位不符")
        value = metric.get("value")
        if type(value) not in (int, float, Decimal):
            raise ValueError(f"财务指标 {name} 缺失或数值无效")
        number = Decimal(str(value))
        if not number.is_finite() or (number and not -16 <= number.adjusted() <= 18):
            raise ValueError(f"财务指标 {name} 非有限数或数量级超出支持范围")
        result[name] = number
    return result


def _financials(report: dict | None, last: Bar, names: set[str]) -> dict[str, Decimal]:
    required = names - {"pe"}
    if "pe" in names:
        required = required | {"basic_eps"}
    result = reported_metrics(report, last.day, required)
    if "pe" in names:
        if _report_date(report, "period").month != 12:
            raise ValueError("pe 仅适用于 12 月 31 日年报")
        if result["basic_eps"] <= 0:
            raise NonPositiveEarnings(result["basic_eps"])
        result["pe"] = last.close / result["basic_eps"]
    return result


def calculate_factors(bars: list[Bar], lookback: int, names: set[str],
                      report: dict | None = None) -> dict[str, Decimal]:
    """Use the last close as the decision date. Keep 40 significant digits for ranking."""
    if not isinstance(names, (set, frozenset)) or not names or not names <= FACTORS:
        raise ValueError("需要指定已支持的因子")
    if type(lookback) is not int or lookback < 2:
        raise ValueError("收益窗口至少需要两个交易日间隔")
    if not isinstance(bars, list) or not bars:
        raise ValueError("缺少有效日线")
    for i, bar in enumerate(bars):
        if not isinstance(bar, Bar) or type(bar.day) is not date:
            raise ValueError("缺少有效日线")
        if i and bar.day <= bars[i - 1].day:
            raise ValueError("交易日期必须严格递增")
        if (not isinstance(bar.dividend, Decimal) or not bar.dividend.is_finite()
                or bar.dividend < 0):
            raise ValueError("缺少有效每股分红")
        if bar.blocked is not None:
            if bar.blocked not in ("suspended", "no_volume") or bar.dividend:
                raise ValueError("停牌或零成交量数据异常")
        elif not isinstance(bar.close, Decimal) or not bar.close.is_finite() or bar.close <= 0:
            raise ValueError("缺少有效收盘价")
    last = bars[-1]
    if last.blocked:
        raise ValueError("选股日停牌或零成交量")
    with localcontext() as context:
        context.prec = 40
        context.rounding = ROUND_HALF_UP
        values = _window(bars, lookback) if names & _WINDOW else {}
        if "dividend_yield_pct" in names:
            # Both endpoints count. Do not include a dividend exactly 365 days ago.
            if (last.day - bars[0].day).days < 364:
                raise ValueError("股息率需要覆盖最近 365 个自然日的分红历史")
            cash = sum(b.dividend for b in bars if (last.day - b.day).days < 365)
            values["dividend_yield_pct"] = cash * 100 / last.close
        financial = names & FINANCIAL_FACTORS
        if financial:
            values.update(_financials(report, last, financial))
        return {name: values[name] for name in sorted(names)}
