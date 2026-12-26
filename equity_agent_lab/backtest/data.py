"""Validate and normalize an M1 daily history response for cash equity simulation."""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from ..market.common import DataError, Symbol, parse_symbol

CENT = Decimal("0.01")


def fingerprint(value) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _day(text) -> date:
    try:
        day = date.fromisoformat(text)
        if day.isoformat() != text or day.weekday() >= 5:
            raise ValueError
        return day
    except (ValueError, TypeError):
        raise ValueError("日线交易日期必须为有效工作日 YYYY-MM-DD") from None


def _number(value, key, *, price=False) -> Decimal:
    if type(value) not in (int, float, Decimal):
        raise ValueError(f"{key} 必须为数字")
    n = Decimal(str(value))
    if not n.is_finite() or n < 0:
        raise ValueError(f"{key} 必须是非负有限数")
    if len(n.as_tuple().digits) > 28 or (n and not -16 <= n.adjusted() <= 18):
        raise ValueError(f"{key} 数值精度或数量级超出支持范围")
    if price and (n <= 0 or n != n.quantize(CENT)):
        raise ValueError(f"{key} 必须为精确到分的正数")
    return n


@dataclass(frozen=True)
class Bar:
    day: date
    opening: Decimal | None = None
    close: Decimal | None = None
    upper: Decimal | None = None
    lower: Decimal | None = None
    dividend: Decimal = Decimal(0)
    blocked: str | None = None


def price_limits(symbol: Symbol, day: date, reference: Decimal) -> tuple[Decimal, Decimal]:
    """Model ordinary sessions only. Special trading days need supplied limits."""
    growth = symbol.code.startswith(("300", "301")) and day >= date(2020, 8, 24)
    rate = Decimal("0.20") if growth or symbol.code.startswith("688") else Decimal("0.10")
    upper = (reference * (1 + rate)).quantize(CENT, rounding=ROUND_HALF_UP)
    lower = (reference * (1 - rate)).quantize(CENT, rounding=ROUND_HALF_UP)
    return max(reference + CENT, upper), max(CENT, min(reference - CENT, lower))


def prepare_history(history: dict, suspended_dates: Iterable[str], *, minimum_tradable=2):
    if not isinstance(history, dict) or history.get("kind") != "history":
        raise ValueError("需要 query history 默认格式的完整日线")
    symbol = parse_symbol(history.get("symbol"))
    if (history.get("market") != symbol.exchange or history.get("currency") != "CNY"
            or history.get("timezone") != "Asia/Shanghai"):
        raise ValueError("行情交易所、币种或时区不符")
    if history.get("adjustment") != "none":
        raise ValueError("成交模拟只接受不复权日线（none）")
    source = history.get("source")
    if not isinstance(source, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", source):
        raise ValueError("行情来源标识无效")
    rows = history.get("data")
    missing = history.get("missing_dates")
    if not isinstance(rows, list) or not rows or not isinstance(missing, list):
        raise ValueError("缺少日线或交易日完整性标记")
    gaps = {_day(d) for d in missing}
    if len(gaps) != len(missing) or gaps != {_day(d) for d in suspended_dates}:
        raise ValueError("缺行与已确认停牌日不完全匹配，请先核实全部缺口")

    bars = []
    inputs = []
    previous = None
    for row in rows:
        if not isinstance(row, dict):
            raise DataError("日线格式无效")
        day = _day(row.get("date"))
        if day in gaps or (bars and day <= bars[-1].day):
            raise ValueError("交易日期重复、逆序或与缺口冲突")
        if row.get("unsupported_action"):
            raise ValueError(f"{day} 存在未支持的除权息事件，不能按常规日模拟")
        opening, high, low, close = (
            _number(row.get(key), key, price=True) for key in ("open", "high", "low", "close")
        )
        if not (low <= opening <= high and low <= close <= high):
            raise ValueError(f"{day} 行情高低价与开收盘价不符")
        volume = _number(row.get("volume_lots"), "volume_lots")
        dividend = _number(row.get("cash_dividend", 0), "cash_dividend")
        upper = lower = None
        if previous is not None:
            reference = (previous - dividend).quantize(CENT, rounding=ROUND_HALF_UP)
            if reference <= 0:
                raise ValueError(f"{day} 除息参考价无效")
        if "limit_up" in row or "limit_down" in row:
            upper = _number(row.get("limit_up"), "limit_up", price=True)
            lower = _number(row.get("limit_down"), "limit_down", price=True)
            if upper <= lower:
                raise ValueError(f"{day} 涨跌停价格无效")
        elif previous is not None:
            upper, lower = price_limits(symbol, day, reference)
        if upper is not None and (high > upper or low < lower):
            raise ValueError(f"{day} 超出涨跌停范围，请核实公司行为或特殊交易规则")
        if not volume:
            if dividend or high != low or (previous is not None and close != previous):
                raise ValueError(f"{day} 零成交量与价格变化或分红冲突")
            bars.append(Bar(day, blocked="no_volume"))
        else:
            bars.append(Bar(day, opening, close, upper, lower, dividend))
            previous = close
        values = (opening, high, low, close, volume, dividend, upper, lower)
        inputs.append([day.isoformat(), *(str(v.normalize()) if v is not None else None for v in values)])
    # A forward account can be marked from its first day, even on a suspension.
    if sum(not bar.blocked for bar in bars) < minimum_tradable:
        raise ValueError("回测至少需要两个有效交易日")
    bars.extend(Bar(day, blocked="suspended") for day in gaps)
    bars.sort(key=lambda b: b.day)
    if "start" in history or "end" in history:
        try:
            start, end = date.fromisoformat(history["start"]), date.fromisoformat(history["end"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("日线查询区间无效") from None
        if not start <= bars[0].day <= bars[-1].day <= end:
            raise ValueError("日线或停牌日期超出查询区间")
    digest = fingerprint([symbol.canonical, source, inputs, sorted(missing)])
    return symbol, bars, digest
