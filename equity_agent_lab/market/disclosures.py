"""Read current Eastmoney financial summaries and CNINFO disclosure metadata."""

import math
import re
from datetime import date, datetime
from html import unescape
from urllib.parse import urlencode

from .common import SHANGHAI, DataError, Symbol, fetch_json, parse_symbol

_FINANCE_URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
_CNINFO = "https://www.cninfo.com.cn/new/"
_PAGE_SIZE = 30
_MAX_PAGES = 10
_METRICS = {
    "revenue": ("TOTALOPERATEREVE", "营业总收入", "CNY"),
    "net_profit_parent": ("PARENTNETPROFIT", "归属于母公司股东的净利润", "CNY"),
    "weighted_roe_pct": ("ROEJQ", "加权平均净资产收益率", "%"),
    "basic_eps": ("EPSJB", "基本每股收益", "CNY/股"),
}


def _report_day(value) -> date:
    try:
        stamp = datetime.fromisoformat(value)
        return (stamp.astimezone(SHANGHAI) if stamp.tzinfo else stamp).date()
    except (TypeError, ValueError, OverflowError):
        raise DataError("东财报告期、披露日或更新日缺失或无效") from None


def financials(symbol: Symbol, period: date, as_of: date) -> dict:
    """Check disclosure and update dates against the end of the Shanghai calendar day."""
    symbol = parse_symbol(symbol.canonical)
    if (period.month, period.day) not in {(3, 31), (6, 30), (9, 30), (12, 31)}:
        raise DataError("财报报告期应为自然季度末")
    if period > as_of:
        raise DataError("报告期不能晚于资料截止日")

    params = {
        "reportName": "RPT_F10_FINANCE_MAINFINADATA", "columns": "ALL",
        "filter": f"""(SECUCODE="{symbol.canonical}")(REPORT_DATE='{period}')""",
        "pageNumber": 1, "pageSize": 2, "source": "HSF10", "client": "PC",
    }
    response = fetch_json(_FINANCE_URL, params=params, referer="https://data.eastmoney.com/")
    if not isinstance(response, dict):
        raise DataError("东财财务响应格式异常")
    if response.get("code") == 9201:
        raise DataError("东财未查到指定报告期，不能据此判断公司未披露")
    if response.get("success") is not True:
        raise DataError("东财财务查询失败")
    result = response.get("result")
    rows = result.get("data") if isinstance(result, dict) else None
    if rows == []:
        raise DataError("东财未查到指定报告期，不能据此判断公司未披露")
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise DataError("东财未返回唯一的单期财务记录")
    row = rows[0]
    if row.get("SECUCODE") != symbol.canonical or row.get("SECURITY_CODE") != symbol.code:
        raise DataError("东财财务记录与目标证券不符")
    if row.get("CURRENCY") != "CNY":
        raise DataError("东财报表币种缺失或非人民币")
    if _report_day(row.get("REPORT_DATE")) != period:
        raise DataError("东财返回了其他报告期")
    notice = _report_day(row.get("NOTICE_DATE"))
    updated = _report_day(row.get("UPDATE_DATE"))
    if notice < period or notice > as_of:
        raise DataError("财报披露日早于报告期末或晚于资料截止日")
    if updated < period:
        raise DataError("东财当前记录更新日早于报告期末")
    if updated > as_of:
        raise DataError("东财当前记录更新日晚于截止日，无法还原当时版本")

    warnings = [
        ("东财当前单源摘要，仅按上海自然日检查披露日和更新日，无法还原日内可得时点和历史修订。"
        "用于历史决策前须核对当时的正式报告与更正公告。")
    ]
    data = {}
    for key, (field, label, unit) in _METRICS.items():
        value = row.get(field)
        if value in (None, "", "-", "--"):
            value = None
            warnings.append(f"{label}缺失，保留为空。")
        elif type(value) not in (int, float) or (isinstance(value, float) and not math.isfinite(value)):
            raise DataError(f"东财{label}数值无效")
        data[key] = {"value": value, "label": label, "unit": unit, "field": field}
    if all(metric["value"] is None for metric in data.values()):
        raise DataError("东财该期关键财务指标均缺失")
    return {
        "source": "eastmoney", "report": params["reportName"], "period": period.isoformat(),
        "as_of": as_of.isoformat(), "notice_date": notice.isoformat(), "update_date": updated.isoformat(),
        "basis": "年初至报告期末累计，ROE 为当期加权百分数，未年化",
        "data": data, "warnings": warnings,
    }


def _org_id(symbol: Symbol, referer: str) -> str:
    matches = fetch_json(_CNINFO + "information/topSearch/query",
                         form={"keyWord": symbol.code, "maxNum": 10}, referer=referer)
    if not isinstance(matches, list) or not all(isinstance(item, dict) for item in matches):
        raise DataError("巨潮证券查询响应异常")
    ids = {str(item.get("orgId") or "") for item in matches if item.get("code") == symbol.code}
    if len(ids) != 1 or not re.fullmatch(r"[a-zA-Z0-9]+", next(iter(ids))):
        raise DataError("巨潮未能精确定位唯一的证券机构编号")
    return ids.pop()


def _announcement(row: dict, symbol: Symbol, org: str, start: date, end: date) -> dict:
    if not isinstance(row, dict) or row.get("secCode") != symbol.code or row.get("orgId") != org:
        raise DataError("巨潮公告与目标公司不符")
    millis = row.get("announcementTime")
    if type(millis) is not int:
        raise DataError("巨潮公告缺少有效的发布时间")
    try:
        day = datetime.fromtimestamp(millis / 1000, SHANGHAI).date()
    except (ValueError, OverflowError, OSError):
        raise DataError("巨潮公告发布时间无效") from None
    if not start <= day <= end:
        raise DataError("巨潮公告日期超出查询区间")
    title = row.get("announcementTitle")
    if not isinstance(title, str):
        raise DataError("巨潮公告标题缺失")
    title = " ".join(re.sub(r"<[^>]*>", "", unescape(title)).split())
    identifier = str(row.get("announcementId") or "")
    if not title or not re.fullmatch(r"[0-9]+", identifier):
        raise DataError("巨潮公告标题或编号无效")

    # Only allow a known static attachment path. Other records link to the official detail view.
    attachment = row.get("adjunctUrl")
    if isinstance(attachment, str) and re.fullmatch(
        rf"finalpage/[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}/{identifier}\.pdf", attachment, re.IGNORECASE
    ):
        url = "https://static.cninfo.com.cn/" + attachment
    else:
        url = _CNINFO + "disclosure/detail?" + urlencode({
            "stockCode": symbol.code, "announcementId": identifier, "orgId": org,
            "announcementTime": day.isoformat(),
        })
    return {"id": identifier, "date": day.isoformat(), "title": title, "url": url}


def announcements(symbol: Symbol, start: date, end: date, keyword: str = "") -> dict:
    """Return public index entries only, with inclusive local dates and literal title matching."""
    symbol = parse_symbol(symbol.canonical)
    if start > end:
        raise DataError("公告起始日不能晚于结束日")
    if not isinstance(keyword, str):
        raise DataError("公告关键词必须为字符串")
    keyword = keyword.strip()
    referer = _CNINFO + "disclosure/stock?stockCode=" + symbol.code
    org = _org_id(symbol, referer)
    form = {
        "stock": f"{symbol.code},{org}", "column": {"SH": "sse", "SZ": "szse"}[symbol.exchange],
        "seDate": f"{start}~{end}", "searchkey": keyword, "tabName": "fulltext",
        "pageSize": _PAGE_SIZE, "isHLtitle": "false",
    }
    records = {}
    expected = None
    warnings = []
    for page in range(1, _MAX_PAGES + 1):
        result = fetch_json(_CNINFO + "hisAnnouncement/query",
                            form=dict(form, pageNum=page), referer=referer)
        if not isinstance(result, dict):
            raise DataError("巨潮公告索引响应异常")
        total, more = result.get("totalAnnouncement"), result.get("hasMore")
        if type(total) is not int or total < 0 or not isinstance(more, bool):
            raise DataError("巨潮分页信息缺失或无效")
        if expected is None:
            expected = total
        elif expected != total:
            raise DataError("巨潮公告总数在翻页时发生变化，请重新查询")
        rows = result.get("announcements")
        if "announcements" in result and rows is None and total == 0:
            rows = []
        if not isinstance(rows, list) or bool(rows) != bool(total) or (more and not rows):
            raise DataError("巨潮公告分页结果缺失或与总数不符")
        previous = len(records)
        for row in rows:
            item = _announcement(row, symbol, org, start, end)
            if records.setdefault(item["id"], item) != item:
                raise DataError("巨潮同一公告编号对应冲突记录")
        # totalpages can be rounded down. Count unique IDs before local title filtering.
        if not more or len(records) == previous:
            break
    truncated = more or len(records) != total
    if truncated:
        warnings.append("公告分页达到上限、出现重复页或与总数不符，结果可能不完整，请缩短区间。")
    data = [r for r in records.values() if keyword.casefold() in r["title"].casefold()]
    data.sort(key=lambda r: (r["date"], r["id"]), reverse=True)
    if not data:
        warnings.append("本次未查到匹配公告，不能据此判断公司未披露。")
    return {
        "source": "cninfo", "org_id": org, "start": start.isoformat(), "end": end.isoformat(),
        "keyword": keyword, "pages": page, "truncated": truncated, "data": data, "warnings": warnings,
    }
