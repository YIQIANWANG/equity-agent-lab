"""In-memory daily bars. The caller checks coverage against the exchange calendar."""

import math
import re
from datetime import date, timedelta
from decimal import Decimal

from .common import DataError, HTTPStatusError, Symbol, fetch_json, parse_symbol

_TENCENT = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
_EASTMONEY = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
_SUFFIX = {"none": "", "forward": "qfq", "backward": "hfq"}
_FQT = {"none": 0, "forward": 1, "backward": 2}


class _Unavailable(DataError):
    """Only an unavailable source or missing adjustment label allows failover."""


def _bars(rows: list, start: date, end: date) -> list[dict]:
    if not isinstance(rows, list) or not rows:
        raise DataError(f"{start} 至 {end} 日线为空，无法确认覆盖")
    result = {}
    for i, row in enumerate(rows, 1):
        # Both feeds use date, open, close, high, low, volume in lots.
        if not isinstance(row, list) or len(row) < 6:
            raise DataError(f"日线第 {i} 行字段缺失")
        try:
            day = date.fromisoformat(row[0])
            if row[0] != day.isoformat() or not start <= day <= end or day.weekday() >= 5:
                raise ValueError
        except (TypeError, ValueError):
            raise DataError(f"日线第 {i} 行日期无效、越界或为周末") from None
        if day in result:
            raise DataError(f"{day} 日线重复")
        try:
            if any(isinstance(x, bool) for x in row[1:6]):
                raise ValueError
            values = [float(x) for x in row[1:6]]
            if not all(math.isfinite(x) for x in values):
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            raise DataError(f"{day} 日线含无效数值") from None
        opening, close, high, low, lots = values
        if not (0 < low <= opening <= high and low <= close <= high) or lots < 0:
            raise DataError(f"{day} 日线需正价、高低价包围开收盘价、成交量非负")
        result[day] = {"date": day.isoformat(), "open": opening, "high": high, "low": low,
                       "close": close, "volume_lots": lots}
        # Tencent sometimes attaches ex-date information after the six OHLCV fields.
        # Preserve only a normalized cash amount, never the announcement text.
        if (len(row) > 6 and isinstance(row[6], dict)
                and row[6].keys() & {"FHcontent", "cqr", "djr", "fh_sh"}):
            action = row[6]
            cash = re.fullmatch(r"10派([0-9]{1,10}(?:\.[0-9]{1,10})?)元", str(action.get("FHcontent")))
            if cash and action.get("cqr") == day.isoformat():
                result[day]["cash_dividend"] = float(Decimal(cash[1]) / 10)
            else:
                result[day]["unsupported_action"] = True
    return [result[day] for day in sorted(result)]


def _tencent_window(symbol, left, right, suffix):
    def request(limit):
        param = f"{symbol.vendor},day,{left},{right},{limit},{suffix}"
        return fetch_json(_TENCENT, params={"param": param})

    try:
        return request(640)
    except HTTPStatusError as error:
        # Some short ranges return HTTP 501 at the maximum limit. Keep both dates fixed.
        days = (right - left).days + 1
        if error.status != 501 or days >= 640:
            raise
        return request(days)


def tencent_daily(symbol: Symbol, start: date, end: date, adjustment: str = "none") -> list[dict]:
    """Fetch non-overlapping windows below Tencent's 640-bar limit, including indices."""
    if start > end or not isinstance(adjustment, str) or adjustment not in _SUFFIX:
        raise DataError("日线起止日期或复权参数无效")
    suffix = _SUFFIX[adjustment]
    key = suffix + "day"
    # Balance windows to avoid a weekend-only remainder on a long query.
    days = (end - start).days + 1
    parts = math.ceil(days / 730)
    bars = []
    for i in range(parts):
        left = start + timedelta(days=days * i // parts)
        right = start + timedelta(days=days * (i + 1) // parts - 1)
        try:
            response = _tencent_window(symbol, left, right, suffix)
        except DataError as error:
            raise _Unavailable(str(error)) from None
        if not isinstance(response, dict) or response.get("code") != 0:
            raise DataError("腾讯日线返回状态异常")
        data = response.get("data")
        stock = data.get(symbol.vendor) if isinstance(data, dict) else None
        if not isinstance(stock, dict):
            raise DataError("腾讯日线缺少目标代码")
        qt = stock.get("qt")
        quote = qt.get(symbol.vendor) if isinstance(qt, dict) else None
        if not isinstance(quote, list) or len(quote) < 3 or quote[2] != symbol.code:
            raise DataError("腾讯日线附带的行情代码不匹配")
        if "CNY" not in quote or stock.get("currency", "CNY") != "CNY":
            raise DataError("腾讯日线币种无法确认为 CNY")
        labels = stock.keys() & {"day", "qfqday", "hfqday"}
        if suffix and labels == {"day"}:
            _bars(stock["day"], left, right)  # Do not hide an empty or corrupt segment.
            raise _Unavailable(f"腾讯只返回 day，未确认 {key} 复权口径")
        if labels != {key}:
            raise DataError("腾讯日线复权标记与请求不一致")
        bars.extend(_bars(stock[key], left, right))
    return bars


def _eastmoney(symbol: Symbol, start: date, end: date, fqt: int) -> list[dict]:
    market = 1 if symbol.exchange == "SH" else 0
    params = {
        "secid": f"{market}.{symbol.code}", "klt": 101, "fqt": fqt,
        "beg": start.strftime("%Y%m%d"), "end": end.strftime("%Y%m%d"),
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
    }
    response = fetch_json(_EASTMONEY, params=params, referer="https://quote.eastmoney.com/")
    if not isinstance(response, dict) or response.get("rc") != 0:
        raise DataError("东方财富日线返回状态异常")
    data = response.get("data")
    if not isinstance(data, dict) or data.get("code") != symbol.code or data.get("market") != market:
        raise DataError("东方财富日线缺失或代码与交易所不匹配")
    if data.get("currency", "CNY") != "CNY" or data.get("fqt", fqt) != fqt:
        raise DataError("东方财富日线币种或复权标记冲突")
    lines = data.get("klines")
    if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
        raise DataError("东方财富日线格式异常")
    return _bars([line.split(",") for line in lines], start, end)


def history(symbol: Symbol, start: date, end: date, adjustment: str) -> dict:
    """Fail over the entire series, never relabel unadjusted bars as adjusted."""
    symbol = parse_symbol(symbol.canonical)
    warnings = []
    try:
        bars = tencent_daily(symbol, start, end, adjustment)
        source = "tencent"
        evidence = _SUFFIX[adjustment] + "day"
    except _Unavailable as error:
        fqt = _FQT[adjustment]
        try:
            bars = _eastmoney(symbol, start, end, fqt)
        except DataError as fallback:
            raise DataError(f"腾讯不可用（{error}），东方财富取数失败（{fallback}）") from None
        source = "eastmoney"
        evidence = f"fqt={fqt}"
        warnings.append(f"{error}，全区间改用东方财富。复权按请求参数 {evidence}，"
                        "响应通常不回显口径，币种按沪深 A 股推定。")
    if adjustment == "forward":
        warnings.append("前复权按供应商当前基准回溯，历史价格可能随后续分红送转改变。")
    return {"source": source, "adjustment": adjustment, "adjustment_evidence": evidence,
            "warnings": warnings, "data": bars}
