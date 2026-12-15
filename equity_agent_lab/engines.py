"""Pure price-series calculations. No trading or position assumptions."""

from dataclasses import dataclass
from decimal import Decimal

from .providers import CloseSeries


@dataclass(frozen=True)
class PriceSummary:
    symbol: str
    source: str
    currency: str
    adjustment: str
    start: str
    end: str
    observations: int
    return_pct: float
    max_drawdown_pct: float
    input_sha256: str
    method: str = "close-summary-v1"


def summarize(series: CloseSeries) -> PriceSummary:
    start, initial = series.points[0]
    end, final = series.points[-1]
    peak = initial
    max_drawdown = Decimal(0)
    for _, close in series.points:
        peak = max(peak, close)
        max_drawdown = max(max_drawdown, (peak - close) / peak)

    return PriceSummary(
        symbol=series.symbol, source=series.source, currency=series.currency,
        adjustment=series.adjustment, start=start, end=end, observations=len(series.points),
        return_pct=float(round((final - initial) / initial * 100, 6)),
        max_drawdown_pct=float(round(max_drawdown * 100, 6)),
        input_sha256=series.fingerprint(),
    )
