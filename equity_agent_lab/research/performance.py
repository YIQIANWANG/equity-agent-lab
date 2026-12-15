"""Compare independent funded accounts with a benchmark on the same sessions."""

from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
from statistics import stdev


def _positive(value, field: str) -> Decimal:
    if type(value) not in (int, float, Decimal):
        raise ValueError(f"{field} 必须为数字")
    number = Decimal(str(value))
    if not number.is_finite() or number <= 0:
        raise ValueError(f"{field} 必须为有限正数")
    if len(number.as_tuple().digits) > 28 or not -16 <= number.adjusted() <= 18:
        raise ValueError(f"{field} 数值精度或数量级超出支持范围")
    return number


def _rounded(value: Decimal) -> float:
    return float(round(value, 6))


def _risk(daily: list[Decimal]):
    """Annualized sample volatility (%) and mean/volatility ratio at zero hurdle."""
    if len(daily) < 2:
        return None, None
    sigma = stdev(daily)
    scale = Decimal(252).sqrt()
    ratio = _rounded(sum(daily) / len(daily) * scale / sigma) if sigma else None
    return _rounded(sigma * scale * 100), ratio


def _metrics(levels: list[Decimal]):
    peak = levels[0]
    drawdown = Decimal(0)
    daily = []
    for previous, current in zip(levels, levels[1:]):
        daily.append((current - previous) / previous)
        peak = max(peak, current)
        drawdown = max(drawdown, (peak - current) / peak)
    volatility, sharpe = _risk(daily)
    total = (levels[-1] - levels[0]) / levels[0] * 100
    return {
        "return_pct": _rounded(total),
        "max_drawdown_pct": _rounded(drawdown * 100),
        "volatility_pct": volatility,
        "sharpe": sharpe,
    }, total, drawdown


def compare_performance(curves: dict[str, list[dict]], initial_cash: Decimal,
                        benchmark: list[dict]) -> dict:
    """Include the first evaluation day using per-account cash and the prior index close."""
    stats, _ = score_performance(curves, initial_cash, benchmark)
    return stats


def score_performance(curves, initial_cash, benchmark):
    """Return display metrics and a full-precision ascending sort key."""
    if not isinstance(curves, dict) or not curves:
        raise ValueError("至少需要一条子账户权益曲线")
    if not isinstance(benchmark, list) or len(benchmark) < 2:
        raise ValueError("基准需要评估前收盘及至少一个评估日")
    dates, closes = [], []
    for row in benchmark:
        day = row.get("date") if isinstance(row, dict) else None
        try:
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError("基准日期必须为有效的 YYYY-MM-DD") from None
        if dates and day <= dates[-1]:
            raise ValueError("基准日期必须严格递增，不能重复")
        dates.append(day)
        closes.append(_positive(row.get("close"), "基准收盘点位"))

    with localcontext() as context:
        context.prec = 40
        context.rounding = ROUND_HALF_UP
        # Sum account values directly. Averaging daily returns would rebalance each day.
        equity = [_positive(initial_cash, "子账户初始资金") * len(curves)]
        equity.extend([Decimal(0)] * (len(dates) - 1))
        for curve in curves.values():
            if not isinstance(curve, list) or len(curve) != len(dates) - 1:
                raise ValueError("子账户权益曲线与基准评估区间长度不一致")
            for index, row in enumerate(curve, 1):
                if not isinstance(row, dict) or row.get("date") != dates[index]:
                    raise ValueError(f"子账户第 {index} 项日期与基准评估日不一致")
                equity[index] += _positive(row.get("equity"), "子账户权益")

        portfolio, total, drawdown = _metrics(equity)
        portfolio.update(initial_equity=float(equity[0]), final_equity=float(equity[-1]))
        reference, index_total, _ = _metrics(closes)
        # Subtract returns before division so equal recurring fractions have zero variance.
        active = [
            (equity[i] * closes[i - 1] - closes[i] * equity[i - 1]) / (equity[i - 1] * closes[i - 1])
            for i in range(1, len(equity))
        ]
        tracking_error, information_ratio = _risk(active)
        stats = {
            "portfolio": portfolio,
            "benchmark": reference,
            "excess_return_pp": _rounded(total - index_total),
            "tracking_error_pct": tracking_error,
            "information_ratio": information_ratio,
        }
        return stats, (-total, drawdown)
