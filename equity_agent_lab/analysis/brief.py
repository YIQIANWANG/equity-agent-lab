"""Scope a joint review before making any requests."""

from datetime import timedelta
from decimal import Decimal

from ..market import DataError, _day, parse_symbol
from ..market.disclosures import _METRICS


def _fields(obj, required, optional=()):
    if not isinstance(obj, dict) or required - obj.keys() or obj.keys() - required - set(optional):
        raise ValueError(f"研究配置字段缺失或多余，必填 {', '.join(sorted(required))}")


def _text(value):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= 256 or not value.isprintable():
        raise ValueError("研究口径和来源定位应为简短的非空文本")
    return value.strip()


def _source(record, cutoff, earliest=None):
    _fields(record, {"date", "locator"})
    day = _day(record["date"])
    if day >= cutoff or (earliest and day < earliest):
        raise ValueError("证据版本须早于研究日，财务证据不得早于报告期末")
    return {"date": day.isoformat(), "locator": _text(record["locator"])}


def _groups(items, cutoff, selected):
    if not isinstance(items, list):
        raise DataError("industries 应为行业组列表")
    groups = {}
    for item in items:
        _fields(item, {"name", "scope", "company_type", "members", "source"})
        members = item["members"]
        if (item["company_type"] not in ("financial", "non_financial")
                or not isinstance(members, list) or not members):
            raise ValueError("需明确行业组的企业类型与成员")
        codes = sorted(parse_symbol(s).canonical for s in members)
        if len(codes) != len(set(codes)) or groups.keys() & set(codes):
            raise ValueError("同业分组成员不能重复或交叉")
        group = {"name": _text(item["name"]), "scope": _text(item["scope"]),
                 "company_type": item["company_type"], "members": codes,
                 "source": _source(item["source"], cutoff)}
        groups.update(dict.fromkeys(codes, group))
    # Unrelated industry groups do not expand the set of requested companies.
    return {code: groups[code] for code in selected if code in groups}


def _checks(rows, symbols, periods, cutoff):
    if not isinstance(rows, list):
        raise DataError("checks 应为数值复核列表")
    checks = {}
    for row in rows:
        _fields(row, {"symbol", "period", "metric", "value", "unit", "source"})
        symbol = parse_symbol(row["symbol"]).canonical
        period, metric = row["period"], row["metric"]
        if symbol not in symbols or period not in periods:
            raise ValueError("复核项不属于本次研究的证券与报告期")
        if not isinstance(metric, str) or metric not in _METRICS or row["unit"] != _METRICS[metric][2]:
            raise ValueError("复核财务字段或单位不符")
        if type(row["value"]) not in (int, float, Decimal):
            raise ValueError("复核数值格式错误")
        number = Decimal(str(row["value"]))
        if (not number.is_finite() or len(number.as_tuple().digits) > 28
                or (number and not -16 <= number.adjusted() <= 18)):
            raise ValueError("复核数值必须有限且在支持范围内")
        source = _source(row["source"], cutoff, _day(period))
        key = (symbol, period, metric)
        if key in checks:
            raise ValueError("每个证券、报告期、指标只接受一项外部复核数")
        checks[key] = (number, source)
    return checks


def parse_brief(brief, selection):
    _fields(brief, {"schema_version", "period", "event_start"},
            {"as_of", "industries", "checks", "valuations", "synthetic"})
    if type(brief["schema_version"]) is not int or brief["schema_version"] != 1:
        raise ValueError("仅支持联合研究配置 schema_version 1")
    as_of = _day(brief.get("as_of", selection["as_of"]))
    if as_of < _day(selection["as_of"]) or _day(brief["event_start"]) >= as_of:
        raise ValueError("研究日不能早于选股日，公告窗口必须始于研究日之前")
    period = _day(brief["period"])
    if (period >= as_of or period.year < 2
            or (period.month, period.day) not in {(3, 31), (6, 30), (9, 30), (12, 31)}):
        raise ValueError("财报需指定研究日之前的自然季末")
    periods = (period.isoformat(), period.replace(year=period.year - 1).isoformat())
    selected = selection["selected"]
    groups = _groups(brief.get("industries", []), as_of, selected)
    symbols = set(selected)
    for group in groups.values():
        symbols.update(group["members"])
    valuations = brief.get("valuations", {})
    if not isinstance(valuations, dict) or not valuations.keys() <= set(selected):
        raise ValueError("valuations 必须由入选证券标准代码索引")
    synthetic = brief.get("synthetic", False)
    if type(synthetic) is not bool or any((s == "synthetic") != synthetic for s in selection["sources"].values()):
        raise ValueError("研究计划与入选行情的合成数据标记不一致")
    return {
        "as_of": as_of, "through": (as_of - timedelta(days=1)).isoformat(),
        "event_start": brief["event_start"], "periods": periods, "symbols": sorted(symbols),
        "groups": groups, "valuations": valuations, "synthetic": synthetic,
        "checks": _checks(brief.get("checks", []), symbols, periods, as_of),
    }
