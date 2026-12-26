"""Turn an M1 disclosure index into follow-up questions, without fetching filings."""

import re
from datetime import date
from urllib.parse import urlencode

from ..market.common import DataError, parse_symbol
from ..market.disclosures import _MAX_PAGES, _PAGE_SIZE

# Order matters. A correction to a forecast and an inquiry about an annual
# report are not themselves a new forecast or the formal report.
_REPORT = r"(?:年度报告|年报|中期报告|中报|第?[一二三四1-4]季度报告|[一二三四1-4]季报)"
_RULES = (
    ("correction", r"更正|勘误|差错|业绩(?:预告|快报)(?:的)?修正|修正公告|"
                   + _REPORT + r"(?:摘要)?[（(]?修订",
     "若修订涉及财务数据，原有同比、因子或估值可能失效。",
     "逐项核对原稿与更正稿，记录受影响期间、金额及更正可得日。",
     "仅修改文字或排版且报表数字未变时，不支持重算盈利。"),
    ("regulatory", r"监管函|监管措施|监管工作函|问询函|关注函|警示函|立案调查|立案告知书|行政处罚|纪律处分|责令改正",
     "若监管结论要求整改或处罚，可能增加成本或改变业务条件。",
     "核对发函主体、对象、程序阶段、回复与最终决定。",
     "问询本身不能证明违规，后续回复或撤案决定可能消除疑点。"),
    ("litigation", r"诉讼|仲裁|起诉|判决|裁定",
     "若公司承担赔偿责任，可能形成预计负债或现金流出。",
     "核对诉讼角色、涉案金额、已计提金额、生效裁判及执行进度。",
     "若公司是原告、案件撤诉或损失已足额计提，新增损失可能有限。"),
    ("dividend", r"分红|派息|权益分派|利润分配|派发现金红利",
     "若分派实施，现金余额与除息参考价可能改变。",
     "区分预案、股东会决议与实施公告，核对每股金额、登记日和到账日。",
     "方案取消或尚未实施时，不能据此计入已收股息。"),
    ("preliminary", r"业绩快报",
     "初步核算结果可能改变对盈利的判断。",
     "比较同期间快报、修订稿与正式报表的归母净利润及扣非口径。",
     "审计调整或一次性损益可能使快报偏离持续经营表现。"),
    ("forecast", r"业绩(?:预告|预增|预减|预盈|预亏)",
     "预测区间可能影响盈利预期。",
     "核实预测区间、基数、归母及扣非口径，跟踪修正与正式披露。",
     "后续修正或正式报告可能推翻预告区间。"),
    ("report_summary", _REPORT + r"摘要$",
     "摘要可能提示经营变化，但细项披露有限。",
     "定位同报告期全文，检查三表、附注和更正版本。",
     "全文分部明细或会计口径变化可能改变摘要解读。"),
    ("report", _REPORT + r"(?:全文|正文)?$",
     "若经营变化伴随现金流变化，盈利质量判断可能改变。",
     "核对正式报告版本、合并范围、同口径三表及关键附注。",
     "一次性项目、合并范围改变或追溯调整可能解释变化。"),
    ("other", r".",
     "标题不足以判断对经营或估值的影响。",
     "查阅原件，核实涉及主体、事项进度和金额。",
     "若仅属程序性披露，经营假设可能无需调整。"),
)


def _day(value) -> date:
    try:
        day = date.fromisoformat(value)
        if value != day.isoformat():
            raise ValueError
        return day
    except (TypeError, ValueError):
        raise ValueError("公告日期应为有效的 YYYY-MM-DD") from None


def _check_link(url, code, org, identifier, day):
    if not isinstance(url, str):
        raise DataError("缺少公告链接")
    pdf = re.fullmatch(
        r"https://static\.cninfo\.com\.cn/finalpage/([0-9]{4}-[0-9]{2}-[0-9]{2})/([0-9]+)\.(?i:pdf)", url
    )
    if pdf and pdf[2] == identifier:
        # The attachment directory is not necessarily the disclosure date.
        _day(pdf[1])
        return
    query = urlencode({"stockCode": code, "announcementId": identifier,
                       "orgId": org, "announcementTime": day.isoformat()})
    if url != "https://www.cninfo.com.cn/new/disclosure/detail?" + query:
        raise ValueError("公告链接来源或标识与索引不符")


def analyze_events(payload: dict, *, symbol: str, start: str, end: str) -> dict:
    """Check the exact inclusive window and return only locators and tentative event categories."""
    security = parse_symbol(symbol)
    first, last = _day(start), _day(end)
    if (not isinstance(payload, dict) or payload.get("kind") != "announcements"
            or payload.get("symbol") != security.canonical or payload.get("market") != security.exchange
            or payload.get("currency") != "CNY" or payload.get("timezone") != "Asia/Shanghai"
            or payload.get("source") not in ("cninfo", "synthetic")):
        raise ValueError("公告索引的证券、市场、币种、时区或来源不匹配")
    if first > last or payload.get("start") != start or payload.get("end") != end:
        raise ValueError("公告索引与研究窗口不符")
    org, keyword = payload.get("org_id"), payload.get("keyword")
    pages, truncated, rows = payload.get("pages"), payload.get("truncated"), payload.get("data")
    if not isinstance(org, str) or not re.fullmatch(r"[A-Za-z0-9]+", org) or not isinstance(keyword, str):
        raise ValueError("公告机构编号或查询关键词无效")
    if (type(pages) is not int or not 1 <= pages <= _MAX_PAGES or not isinstance(truncated, bool)
            or not isinstance(rows, list) or len(rows) > pages * _PAGE_SIZE):
        raise ValueError("公告分页、截断标记或记录列表无效")

    gaps = []
    if truncated:
        gaps.append("公告索引已截断，请缩短查询区间逐段复核。")
    if keyword:
        gaps.append("公告索引经过关键词筛选，需补查同区间完整索引。")
    if not rows:
        gaps.append("区间内未查到匹配公告，不能据此认定没有披露或风险。")

    events, seen = [], set()
    for row in rows:
        if not isinstance(row, dict):
            raise DataError("公告记录格式无效")
        identifier, title = row.get("id"), row.get("title")
        if not isinstance(identifier, str) or not re.fullmatch(r"[0-9]+", identifier) or identifier in seen:
            raise ValueError("公告编号无效或重复")
        seen.add(identifier)
        day = _day(row.get("date"))
        if not first <= day <= last:
            raise ValueError("公告日期超出研究窗口")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("公告标题缺失")
        if keyword.casefold() not in title.casefold():
            raise ValueError("公告标题与检索条件不符")
        _check_link(row.get("url"), security.code, org, identifier, day)
        normalized = "".join(title.split())
        for category, pattern, impact, check, counter in _RULES:
            if re.search(pattern, normalized):
                events.append({"id": identifier, "date": day.isoformat(), "url": row["url"],
                               "category": category, "impact": impact, "check": check,
                               "counterevidence": counter})
                break

    events.sort(key=lambda item: (item["date"], item["id"]), reverse=True)
    conflicts = [f"公告 {e['id']} 提示可能有更正，原披露与修订内容待核。"
                 for e in events if e["category"] == "correction"]
    return {"source": payload["source"], "start": start, "end": end, "truncated": truncated,
            "events": events, "gaps": gaps, "conflicts": conflicts}
