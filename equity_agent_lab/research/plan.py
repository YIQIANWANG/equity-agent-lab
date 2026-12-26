"""Validate the point-in-time universe and deterministic cross-sectional ranking."""

import re
from decimal import Decimal

from ..market import _day
from ..market.common import DataError, parse_symbol
from .factors import FACTORS, FINANCIAL_FACTORS


def _keys(obj, required, optional=()):
    if not isinstance(obj, dict) or required - obj.keys() or obj.keys() - required - set(optional):
        raise ValueError(f"选股配置字段缺失或多余，必填 {', '.join(sorted(required))}")


def _positive(value, key):
    if type(value) is not int or value < 1:
        raise ValueError(f"{key} 必须为正整数")
    return value


def _threshold(value):
    if type(value) not in (int, float, Decimal):
        raise ValueError("因子阈值须为数字")
    n = Decimal(str(value))
    if not n.is_finite() or n.copy_abs() > 10**18 or Decimal(str(float(n))) != n:
        raise ValueError("因子阈值必须有限且可准确表示")
    return float(n)


def _universe(spec, cutoff):
    _keys(spec, {"source", "known_on", "expected_count", "members"})
    if not isinstance(spec["source"], str) or not re.fullmatch(r"[\w.-]{1,64}", spec["source"]):
        raise ValueError("股票池 source 必须是简短的来源版本标识")
    if _day(spec["known_on"]) > cutoff:
        raise ValueError("股票池资料晚于选股日，禁止使用未来成分")
    count = _positive(spec["expected_count"], "expected_count")
    if not isinstance(spec["members"], list):
        raise DataError("members 应为股票池成员数组")
    members = {}
    for item in spec["members"]:
        _keys(item, {"symbol", "since"}, ("until", "delisted_on"))
        code = parse_symbol(item["symbol"]).canonical
        if code in members:
            raise ValueError(f"{code} 股票池代码重复")
        since = _day(item["since"])
        for field in ("until", "delisted_on"):
            if field in item and _day(item[field]) <= since:
                raise ValueError(f"{code} 成员区间无效")
        members[code] = {**item, "symbol": code}
    active = [s for s, m in sorted(members.items()) if m["since"] <= cutoff.isoformat()
              < min(m.get("until", "9999-12-31"), m.get("delisted_on", "9999-12-31"))]
    if len(active) != count:
        raise ValueError(f"选股日有效成员 {len(active)} 只，与预期 {count} 不符，请核对历史调样与退市样本")
    return active, members


def parse_plan(config):
    _keys(config, {"schema_version", "history_start", "as_of", "universe", "lookback",
                   "filters", "rank_by", "top_n"}, ("report_period", "suspended_dates"))
    if _positive(config["schema_version"], "schema_version") != 1:
        raise ValueError("仅支持选股配置 schema_version 1")
    cutoff = _day(config["as_of"])
    if _day(config["history_start"]) >= cutoff:
        raise ValueError("因子历史窗口起点须早于选股日")
    active, members = _universe(config["universe"], cutoff)
    if _positive(config["lookback"], "lookback") < 2:
        raise ValueError("lookback 至少为 2")
    if _positive(config["top_n"], "top_n") > len(active):
        raise ValueError("top_n 超过有效股票池数量")

    filters = {}
    if not isinstance(config["filters"], dict) or not config["filters"].keys() <= FACTORS:
        raise ValueError("filters 包含未知因子或类型错误")
    for name, bounds in sorted(config["filters"].items()):
        _keys(bounds, set(), ("min", "max"))
        limits = {k: _threshold(v) for k, v in bounds.items()}
        if not limits or (len(limits) == 2 and limits["min"] > limits["max"]):
            raise ValueError(f"{name} 的 min、max 边界无效")
        filters[name] = limits
    ranking = config["rank_by"]
    if not isinstance(ranking, list) or not ranking:
        raise ValueError("至少需要一个排序因子")
    seen = set()
    for item in ranking:
        _keys(item, {"factor", "order"})
        name = item["factor"]
        if (not isinstance(name, str) or name not in FACTORS or name in seen
                or item["order"] not in ("asc", "desc")):
            raise ValueError("排序因子未知、重复或方向无效")
        seen.add(name)
    factors = seen | filters.keys()
    if factors & FINANCIAL_FACTORS:
        period = _day(config.get("report_period"))
        if (period >= cutoff or (period.month, period.day) not in {(3, 31), (6, 30), (9, 30), (12, 31)}
                or ("pe" in factors and period.month != 12)):
            raise ValueError("财务因子需指定选股日前的季末 report_period，pe 仅支持年末")
    elif "report_period" in config:
        raise ValueError("未选用财务因子，不能指定 report_period")

    suspended = config.get("suspended_dates", {})
    if not isinstance(suspended, dict):
        raise DataError("suspended_dates 须为按证券代码索引的日期列表")
    for code, dates in suspended.items():
        if code not in active or not isinstance(dates, list) or len({_day(d) for d in dates}) != len(dates):
            raise ValueError("停牌日期重复、格式错误或证券不在选股日股票池中")
    # Freeze only information available at selection. Future removals do not rank stocks.
    snapshot = {**config["universe"], "members": [
        {"symbol": s, "since": members[s]["since"]} for s in active
    ]}
    plan = {**config, "filters": filters, "universe": snapshot, "rank_by": [dict(r) for r in ranking]}
    plan.pop("suspended_dates", None)
    return plan, factors, members
