"""Replay a dated opinion from public evidence. Keep only the decision and its basis."""

import math
from calendar import monthrange
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from .. import market

_GRACE = timedelta(days=7)
_METRICS = {"revenue": "营业总收入", "net_profit_parent": "归母净利润"}
_FIELDS = {
    "ma": {"period", "horizon"},
    "breakout": {"threshold", "horizon"},
    "financial": {"period", "metric", "threshold"},
}


def _date(text):
    try:
        day = date.fromisoformat(text)
        if day.isoformat() == text:
            return day
    except (TypeError, ValueError):
        pass
    raise ValueError("日期须为有效的 YYYY-MM-DD")


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def normalize(rule: dict, start: str) -> dict:
    kind = rule.get("kind") if isinstance(rule, dict) else None
    if (not isinstance(kind, str) or kind not in _FIELDS
            or set(rule) != _FIELDS[kind] | {"kind", "direction", "trigger_by"}
            or rule["direction"] not in ("up", "down")):
        raise ValueError("观点规则种类、方向或字段无效")
    due = _date(rule["trigger_by"])
    first = _date(start)
    if first.year < 1990 or not 1 <= (due - first).days <= 365 or due.year > 9998:
        raise ValueError("触发截止日应在建档后 1 至 365 个自然日内")
    if kind != "financial" and (type(rule["horizon"]) is not int or not 1 <= rule["horizon"] <= 60):
        raise ValueError("复核窗口应为 1 至 60 个交易日")
    if kind == "ma":
        if type(rule["period"]) is not int or not 2 <= rule["period"] <= 120:
            raise ValueError("均线周期应为 2 至 120 个交易日")
    elif not _number(rule["threshold"]):
        raise ValueError("阈值须为有限数值")
    elif kind == "breakout":
        if rule["threshold"] <= 0:
            raise ValueError("突破价须大于零")
    else:
        period = _date(rule["period"])
        if ((period.month, period.day) not in {(3, 31), (6, 30), (9, 30), (12, 31)}
                or period > due or rule["metric"] not in tuple(_METRICS)):
            raise ValueError("财务规则须指定截止日前的季末报告期和有效财务指标")
    return dict(rule)


def describe(rule: dict) -> str:
    up = rule["direction"] == "up"
    operator = "高于" if up else "低于"
    limit = f"建档次日起至 {rule['trigger_by']}（含）"
    grace = "缺证可补至截止日后 7 个自然日。"
    if rule["kind"] == "financial":
        return (f"{limit}披露的 {rule['period']} 年初至期末累计{_METRICS[rule['metric']]}"
                f"{operator} {rule['threshold']} 元才通过。{grace}")
    line = f"{rule['period']} 日均线" if rule["kind"] == "ma" else f"{rule['threshold']} 元"
    cross, bias = ("上穿", "看多") if up else ("下穿", "看空")
    return (f"{limit}，不复权收盘价首次{cross} {line} 后{bias}。"
            f"触发后 {rule['horizon']} 个交易日内反穿则提前失效，"
            f"否则末日收盘价{operator}触发日收盘价才通过。{grace}")


def _result(status, due, reason, **facts):
    done = status not in ("观察中", "已触发", "待补证")
    return dict(status=status, done=done, due_on=due.isoformat(), reason=reason,
                closed_on=due.isoformat() if done else None, **facts)


def _missing(cutoff, due, reason, **facts):
    until = due + _GRACE
    status = "无法判定" if cutoff > until else "待补证"
    return _result(status, until, f"{reason}。补证截止日为 {until}。", evidence_due=due.isoformat(), **facts)


def _financial(symbol, start, rule, due, cutoff):
    # The source has no intraday disclosure timestamp. Use only completed calendar days.
    as_of = min(due, cutoff)
    if as_of >= _date(rule["period"]):
        try:
            report = market.get_financials(symbol, rule["period"], as_of.isoformat())
            notice = _date(report["notice_date"])
            updated = _date(report["update_date"])
            metric = report["data"][rule["metric"]]
            value = metric["value"]
            if (report["symbol"] == symbol and report["period"] == rule["period"]
                    and start < notice <= as_of and updated <= as_of
                    and metric["unit"] == "CNY" and _number(value)):
                passed = value > rule["threshold"] if rule["direction"] == "up" else value < rule["threshold"]
                reason = (f"东方财富单源摘要，{notice} 披露，{updated} 更新。"
                          f"{rule['period']} 累计{_METRICS[rule['metric']]}为 {value} 元，"
                          f"阈值为 {rule['threshold']} 元。")
                return _result("验证通过" if passed else "验证未通过", max(notice, updated),
                               reason, triggered_on=notice.isoformat())
        except (ValueError, OSError, KeyError, TypeError):
            pass
    if cutoff < due:
        return _result("观察中", due, "尚未核实建档后披露的指定报告期数据")
    return _missing(cutoff, due, "无法核实截止日前披露的指标及当时版本")


def _review_day(trigger, horizon, after, cutoff):
    # Stop once the review month is known. Later exchange calendars may be unpublished.
    first = cutoff + timedelta(days=1)
    end = trigger + timedelta(days=horizon * 2 + 31)
    while len(after) < horizon and first <= end:
        last = min(end, first.replace(day=monthrange(first.year, first.month)[1]))
        after.extend(sorted(market.trading_days(first, last)))
        first = last + timedelta(days=1)
    if len(after) < horizon:
        raise market.DataError("复核日历不完整")
    return after[horizon - 1]


def _price(symbol, start, rule, due, cutoff):
    width = rule.get("period", 1)
    horizon = rule["horizon"]
    end = min(cutoff, due + timedelta(days=horizon * 2 + 31))
    days = sorted(market.trading_days(start - timedelta(days=width * 2 + 31), end))
    warmup = [d for d in days if d <= start][-width:]
    observed = [d for d in days if start < d <= due]
    if not observed:
        if cutoff >= due:
            return _result("到期未触发", due, "触发窗口内没有交易日")
        return _result("观察中", due, "等待建档后的首个交易日收盘")
    if len(warmup) != width:
        return _missing(cutoff, due, "缺少建档前的均线或前收盘依据")
    days = warmup + observed + [d for d in days if d > due][:horizon]
    history = market.get_history(symbol, days[0].isoformat(), days[-1].isoformat(), sessions=set(days))
    if (history["symbol"] != symbol or history["adjustment"] != "none" or history.get("truncated")
            or history["source"] not in ("tencent", "eastmoney")):
        return _missing(cutoff, due, "日线标的、口径或范围无法确认")
    rows = {row["date"]: row for row in history["data"]}
    if len(rows) != len(history["data"]):
        return _missing(cutoff, due, "日线重复")
    source = "腾讯" if history["source"] == "tencent" else "东方财富"
    sign = 1 if rule["direction"] == "up" else -1
    prices = []
    trigger = None
    facts = {}
    previous = None
    gap = None
    for index, day in enumerate(days):
        if trigger is None and day > due:
            break
        row = rows.get(day.isoformat())
        if (not row or day.isoformat() in history.get("missing_dates", ())
                or not _number(row.get("close")) or row["close"] <= 0
                or not _number(row.get("volume_lots")) or row["volume_lots"] <= 0
                or row.get("unsupported_action") or row.get("cash_dividend")):
            gap = f"{day} 日线缺失、无成交或有除权除息影响"
            break
        price = Decimal(str(row["close"]))
        prices.append(price)
        if len(prices) < width:
            continue
        # Compare to the rolling sum without rounding the average before testing equality.
        distance = (price * width - sum(prices[-width:]) if rule["kind"] == "ma"
                    else price - Decimal(str(rule["threshold"])))
        side = sign * distance
        if trigger is None:
            if day > start and previous <= 0 < side:
                trigger = index
                facts = {"triggered_on": day.isoformat(), "trigger_price": float(price)}
            previous = side
            continue
        if side < 0 or index == trigger + horizon:
            passed = sign * (price - prices[trigger]) > 0
            status = "提前失效" if side < 0 else "验证通过" if passed else "验证未通过"
            cause = "反穿" if side < 0 else "复核到期"
            reason = (f"{source}不复权日线，{days[trigger]} 收盘 {prices[trigger]} 元触发，"
                      f"{day} 收盘 {price} 元，{cause}。")
            return _result(status, day, reason, **facts)
    if trigger is not None:
        try:
            due = _review_day(days[trigger], horizon, days[trigger + 1:], cutoff)
        except (ValueError, OSError):
            return _missing(cutoff, days[trigger] + timedelta(days=horizon * 2 + 31),
                            "已触发，交易日历不足以确定复核日", calendar_missing=True, **facts)
    if gap:
        return _missing(cutoff, due, gap, **facts)
    if trigger is not None:
        return _result("已触发", due, f"{days[trigger]} 收盘 {prices[trigger]} 元触发，等待复核", **facts)
    if cutoff >= due:
        return _result("到期未触发", due, f"{source}不复权日线，窗口内 {len(observed)} 个交易日均未触发")
    return _result("观察中", due, f"截至 {observed[-1]} 收盘尚未触发")


def evaluate(symbol: str, start: str, rule: dict, *, now=None, previous=None) -> dict:
    rule = normalize(rule, start)
    symbol = market.parse_symbol(symbol).canonical
    now = now or datetime.now(market.SHANGHAI)
    now = now.astimezone(market.SHANGHAI) if now.tzinfo else now.replace(tzinfo=market.SHANGHAI)
    first, due = _date(start), _date(rule["trigger_by"])
    financial = rule["kind"] == "financial"
    cutoff = now.date() - timedelta(days=int(financial or now.time() < time(15, 30)))
    if cutoff <= first:
        return _result("观察中", due, "等待建档后的完整证据")
    if financial:
        return _financial(symbol, first, rule, due, cutoff)
    try:
        result = _price(symbol, first, rule, due, cutoff)
    except (ValueError, OSError, KeyError, TypeError):
        result = _missing(cutoff, due, "交易日历或日线证据不可用")
    # A failed replay must not erase a known trigger or restart the evidence grace period.
    if previous and previous.get("triggered_on"):
        trigger = {key: previous[key] for key in ("triggered_on", "trigger_price")}
        if (any(result.get(key) != value for key, value in trigger.items())
                or result.get("calendar_missing") and not previous.get("calendar_missing")):
            review = _date(previous.get("evidence_due", previous["due_on"]))
            return _missing(cutoff, review, "无法重新核实原触发记录或复核日", **trigger)
    return result
