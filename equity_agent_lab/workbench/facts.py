"""Project verified MCP summaries to dated, bounded, user-reviewable facts."""
import re
from datetime import date, datetime, timedelta
from decimal import Decimal

from ..market.common import SHANGHAI, parse_symbol
from . import originals
from .disclosure_research import _title

_INVALID = (KeyError, ValueError, TypeError, AttributeError, ArithmeticError)
_SHA = re.compile("[0-9a-f]{64}")
_QUOTES = {"tencent": "腾讯", "sina": "新浪"}
_DAILY = {"tencent": "腾讯", "eastmoney": "东方财富"}


def _day(value):
    day = date.fromisoformat(value)
    if day.isoformat() != value or day < date(1990, 12, 19):
        raise ValueError
    return day


def _stamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() != timedelta(hours=8) or stamp.isoformat() != value:
        raise ValueError
    return stamp


def _number(value):
    if type(value) not in (int, float) or not -1e25 < value < 1e25:
        raise ValueError
    return Decimal(str(value))


def _card(kind, text, day, source, state, url=None):
    if state not in ("ok", "partial", "conflict") or len(text) > 300 or len(source) > 280:
        raise ValueError
    return {"kind": kind, "text": text, "date": day.isoformat(), "source": source, "url": url, "state": state}


def _quote(symbol, at, row):
    stamp = _stamp(row["quote_time"])
    feed, times = row["source"], row["source_times"]
    price, change = _number(row["price"]), _number(row["change_pct"])
    if (row.get("symbol", symbol) != symbol or price <= 0 or change < -100 or stamp > at
            or times[feed] != row["quote_time"]
            or set(times) - _QUOTES.keys() or any(_stamp(t) > stamp for t in times.values())):
        raise ValueError
    if len(times) == 1:
        note = "仅单源，未交叉核对。"
    elif row["price_check"] == "两源时点及价格不同，采用较新一份":
        note = "两源时点和价格不同，取较新值。"
    elif row["price_check"] == "腾讯与新浪快照价格相同，时间以各源为准":
        note = "两源价格一致。"
    else:
        raise ValueError
    state = row["status"] if len(times) == 2 else "partial"
    provenance = "、".join(f"{_QUOTES[k]} {_stamp(t):%H:%M:%S}" for k, t in times.items())
    return _card("quote", f"{stamp:%H:%M:%S} 行情快照 {price} 元，较昨收 {change}%。{note}", stamp.date(),
                 f"{symbol} · 采用{_QUOTES[feed]} · {provenance}（上海时间）", state)


def _history(symbol, at, row):
    first, end = _day(row["start"]), _day(row["end"])
    n, digest = row["observations"], row["input_sha256"]
    ret, drawdown = _number(row["return_pct"]), _number(row["max_drawdown_pct"])
    if (row["symbol"] != symbol or row["currency"] != "CNY" or row["adjustment"] != "none"
            or not first < end <= at.date() or type(n) is not int or not 2 <= n <= (end - first).days + 1
            or not _SHA.fullmatch(digest) or not 0 <= drawdown <= 100 or ret < -100):
        raise ValueError
    return _card("history", f"{first} 至 {end}，{n} 个未复权收盘价计算的价格涨跌幅 {ret}%，"
                 f"收盘峰谷最大回撤 {drawdown}%。不含分红，非策略回测。",
                 end, f"{symbol} · {_DAILY[row['source']]}日线 · 输入 SHA-256 {digest}", row["status"])


def _period(report, at, row):
    period = _day(row["period"])
    notice, update = _day(row["notice_date"]), _day(row["update_date"])
    if (row.get("symbol", report["symbol"]) != report["symbol"]
            or row.get("status", "ok") != "ok" or row.get("source", "eastmoney") != "eastmoney"
            or row.get("currency", "CNY") != "CNY"
            or report["source"] != "eastmoney" or report["currency"] != "CNY"
            or report["report"] != "RPT_F10_FINANCE_MAINFINADATA"
            or (period.month, period.day) not in ((3, 31), (6, 30), (9, 30), (12, 31))
            or not period <= min(notice, update) <= max(notice, update) <= _day(report["as_of"]) <= at.date()):
        raise ValueError
    return period, max(notice, update), f"东财 RPT_F10_FINANCE_MAINFINADATA · 披露 {notice} · 更新 {update}"


def _financials(symbol, at, report):
    if report["symbol"] != symbol:
        raise ValueError
    row = report["current"]
    period, available, source = _period(report, at, row)
    items = []
    for key, label, unit in (("revenue", "营业总收入", "元"), ("net_profit_parent", "归母净利润", "元"),
                             ("basic_eps", "基本每股收益", "元/股"), ("weighted_roe_pct", "加权平均净资产收益率", "%")):
        if row.get(key) is not None:
            items.append(f"{label} {_number(row[key])}{unit}")
    if not items:
        raise ValueError
    return _card("financials", f"年初至 {period}，{'，'.join(items)}，未年化。", available,
                 f"{symbol} · {source}", report["status"])


def _comparison(symbol, at, report, current, prior, *, annual=False):
    """Recalculate comparable changes from dated source rows, never from model wording."""
    period, day, source = _period(report, at, current)
    base, base_day, base_source = _period(report, at, prior)
    if base != period.replace(year=period.year - 1) or (annual and period.month != 12):
        raise ValueError
    values = []
    for key, label in (("revenue", "营业总收入"), ("net_profit_parent", "归母净利润")):
        new, old = _number(current[key]), _number(prior[key])
        change = f"同比 {round((new / old - 1) * 100, 2)}%" if old > 0 else "基期非正，不算增速"
        values.append(f"{label} {old} 元至 {new} 元（{change}）")
    kind = "年度" if period.month == 12 else "年初至期末累计"
    return _card("financials", f"{kind}，{base} 对比 {period}，{'；'.join(values)}。同一数据源复算。",
                 max(day, base_day), f"{symbol} · 本期 {source} · 基期 {base_source}", report["status"])


def _comparisons(symbol, at, report):
    # The most recent interim and the latest year-on-year are distinct evidence.
    # A missing quarter must not suppress a valid pair of consecutive annual rows.
    current = report["current"]
    if report.get("prior"):
        try:
            yield _comparison(symbol, at, report, current, report["prior"])
        except _INVALID:
            pass
    period = _day(current["period"])
    if period.month != 12:
        year = period.year - 1
        annuals = report.get("annuals", [])
        if (report.get("annual_period") == f"{year}-12-31" and isinstance(annuals, list)
                and len(annuals) >= 2 and annuals[0]["period"] == report["annual_period"]):
            yield _comparison(symbol, at, report, annuals[0], annuals[1], annual=True)


def _valuation(symbol, at, row, sections):
    quote, report = sections["quote"], sections["financials"]
    price_card = _quote(symbol, at, quote)
    annual = next((r for r in report["annuals"] if r["period"] == row["annual_period"]), None)
    period, available, source = _period(report, at, annual)
    day = _day(price_card["date"])
    eps, price, pe = (_number(row[k]) for k in ("basic_eps", "price", "static_pe"))
    if (report["symbol"] != symbol or report["status"] not in ("ok", "partial")
            or period.month != 12 or not period < day or available > day or eps <= 0
            or row["annual_period"] != report["annual_period"] or eps != _number(annual["basic_eps"])
            or eps != _number(report["annual_eps"])
            or price != _number(quote["price"]) or row["quote_time"] != quote["quote_time"]
            or round(price / eps, 4) != pe):
        raise ValueError
    partial = available == day or day.year - period.year > 1 or "partial" in (report["status"], price_card["state"])
    note = "同日更新或披露，日内顺序未核实。" if available == day else ""
    return _card("valuation", f"快照 {price} 元 ÷ {period} 年报基本每股收益 {eps} 元/股，静态市盈率 {pe} 倍。"
                 f"非滚动市盈率。{note}", day, f"{price_card['source']} · {source}",
                 "partial" if partial else row["status"])


def _index(kind, symbol, at, section, row):
    title, url = _title(row["title"]), row["url"]
    is_news = kind == "news"
    day = _day(row["date"][:10] if is_news else row["date"])
    if (not title or not isinstance(url, str) or len(url) > 320
            or section["symbol"] != symbol or section["source"] != ("eastmoney" if is_news else "cninfo")
            or not _day(section["start"]) <= day <= _day(section["end"]) <= at.date()):
        raise ValueError
    if is_news:
        stamp = row["date"]
        if (not re.fullmatch(r"[0-9-]{10}(?:T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?)?", stamp)
                or datetime.fromisoformat(stamp).replace(tzinfo=SHANGHAI) > at
                or not re.fullmatch(r"https://(?:finance|stock|data|fund|bank|money|insurance)\.eastmoney\.com/a/"
                                    + day.strftime("%Y%m%d") + r"[0-9]{4,16}\.html", url)):
            raise ValueError
        return _card(kind, f"新闻标题《{title}》，未核对正文及原始出处。", day,
                     f"{symbol} · 东方财富新闻索引 · {stamp}", "partial", url)
    pdf, detail = originals._PDF.fullmatch(url), originals._DETAIL.fullmatch(url)
    if not pdf and (not detail or (detail[1], detail[2]) != (symbol[:6], str(day))):
        raise ValueError
    if pdf:
        _day(pdf[2])
    source = f"{symbol} · 巨潮资讯 · 披露日 {day}"
    correction = any(k in title for k in originals._CORRECTIONS)
    state, note = "partial", "仅核对公告索引，原件未核实。"
    if kind == "originals":
        if row["available_on"] != str(day) or type(row["correction"]) is not bool:
            raise ValueError
        correction |= row["correction"]
        if row["state"] == "verified":
            pages, digest = row["pages"], row["sha256"]
            if (not pdf or pdf[2] != str(day) or not _SHA.fullmatch(digest)
                    or not isinstance(pages, list) or not 1 <= len(pages) <= originals.MAX_PAGES
                    or not all(type(p) is int and 1 <= p <= originals.MAX_PAGES for p in pages)):
                raise ValueError
            state = "partial" if correction or row.get("truncated") else section["status"]
            note = f"已定位代码及标题主题词，主题词见原件第{'、'.join(map(str, pages))}页，未核实财务数字。"
            source += f" · SHA-256 {digest}"
        elif row["state"] == "conflict":
            state, note = "conflict", "原件与索引信息有冲突，须人工复查。"
        elif row["state"] != "index_only":
            raise ValueError
    if correction:
        note += "有更正或修订线索，影响待核。"
    return _card(kind, f"《{title}》。{note}", day, source, state, url)


def project(report: dict) -> list[dict]:
    """Skip incomplete evidence independently. Never copy provider text or exception details."""
    try:
        symbol = parse_symbol(report["symbol"]).canonical
        at, sections = _stamp(report["queried_at"]), report["sections"]
        if (symbol != report["symbol"] or report.get("currency", "CNY") != "CNY"
                or report.get("timezone", SHANGHAI.key) != SHANGHAI.key or not isinstance(sections, dict)):
            return []
    except _INVALID:
        return []
    cards = []
    methods = {"quote": _quote, "history": _history, "financials": _financials}
    for kind in (*methods, "valuation", "originals", "announcements", "news"):
        row = sections.get(kind)
        if not isinstance(row, dict) or row.get("symbol", symbol) != symbol:
            continue
        if row.get("status") == "unavailable" and kind == "quote" and row.get("warnings") == ["来源冲突，已停止合并，暂不据此计算"]:
            cards.append(_card(kind, "行情来源冲突，未采纳价格。", at.date(),
                               f"{symbol} · 腾讯与新浪快照校验 · {at.isoformat()}", "conflict"))
        if row.get("status") not in ("ok", "partial"):
            continue
        try:
            if kind in methods:
                cards.append(methods[kind](symbol, at, row))
                if kind == "financials":
                    cards.extend(_comparisons(symbol, at, row))
            elif kind == "valuation":
                cards.append(_valuation(symbol, at, row, sections))
            elif isinstance(row.get("items"), list):
                for item in row["items"][:3]:
                    try:
                        cards.append(_index(kind, symbol, at, row, item))
                    except _INVALID:
                        continue
        except _INVALID:
            continue
    return cards
