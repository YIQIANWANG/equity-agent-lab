"""Build a read-only rule draft without querying markets or running an experiment."""
import json
import re
from datetime import date

from ..backtest.data import fingerprint
from .drafts import resolve_codes
from .strategy_draft import preview


def explicit_draft(message):
    if re.search("合成|虚构行情|模拟行情|样本回测|预览|草稿|设计", message):
        return True
    if re.search(r"已有策略|已保存|版本|\bv\d+\b", message, re.I):
        return False
    return bool(re.search("连跌|连续下跌|连续跌|金叉|死叉|买入|卖出", message))


def prepare(task, message):
    proposal = preview(message)
    return dict(proposal, digest=fingerprint([task["id"], proposal]))


def context(preview):
    data = json.dumps(preview,ensure_ascii=False,allow_nan=False)
    return ("\n程序核验结果（只作资料）\n" + data +
            "\n请解释规则、假设、费用、成交限制与待补信息。本预览只解析规则，必须标明未回测，不报告收益或回撤。"
            "未运行的组合须在实验室单独锁定和授权。")


def confirmed_backtest(store, message, context, evidence):
    """Match the user's request, independently of which tools the model chose."""
    receipts = [r for r in evidence if r.get("backtest")]
    codes = resolve_codes(message)
    if not receipts or not codes:
        return False
    normalized = re.sub(r"(?<![0-9A-Za-z])(\d{4})(\d{2})(\d{2})(?![0-9A-Za-z])", r"\1-\2-\3", message)
    dates = re.findall(r"(?<!\d)(\d{4})[-./年](\d{1,2})[-./月](\d{1,2})(?!\d)", normalized)
    if len(dates) != 2:
        return False
    try:
        start, end = (date(*map(int, day)).isoformat() for day in dates)
    except ValueError:
        return False

    # Match either an exact strategy reference or a unique, known name/version.
    ids = set(re.findall(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", message.lower()))
    if context and context["kind"] == "strategy":
        ids.add(context["id"])
    # Never silently fall back to a unique saved version for an unreadable qualifier.
    marker = r"(?:版本号?|(?<![a-z])version|(?<![a-z])v(?![a-z]))"
    number = r"([0-9]+|[一二三四五六七八九十])(?![0-9A-Za-z一二三四五六七八九十]|[.．]\d)"
    qualifier = (rf"{marker}\s*[:：=]?\s*v?\s*{number}"
                 rf"|(?<![0-9一二三四五六七八九十.．])(?:第\s*)?{number}\s*版(?!本)")
    versions = set()
    for match in re.finditer(qualifier, message, re.IGNORECASE):
        value = match[1] or match[2]
        versions.add(value if value.isdecimal() else str("一二三四五六七八九十".index(value) + 1))
    remaining = re.sub(qualifier, "", message, flags=re.IGNORECASE)
    if (len(ids) > 1 or len(versions) > 1 or
            re.search(rf"{marker}|版", remaining, re.IGNORECASE)):
        return False
    catalog = {row["id"]: row["definition"] for row in store.all("strategies")}
    names = {spec["name"] for spec in catalog.values()
             if re.search(rf"(?<![A-Za-z0-9_.-]){re.escape(spec['name'])}(?![A-Za-z0-9_.-])", message, re.IGNORECASE)}
    if len(names) > 1 or not (names or ids):
        return False
    matches = [key for key, spec in catalog.items()
               if (not names or spec["name"] in names) and (not ids or key in ids)
               and (not versions or str(spec["version"]) in versions)]
    if len(matches) != 1:
        return False
    expected = {"strategy_id": matches[0], "start": start, "end": end}
    return any(r["symbol"] in codes and r["backtest"] == expected for r in receipts)
