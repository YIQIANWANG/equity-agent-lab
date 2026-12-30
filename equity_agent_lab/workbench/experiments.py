"""Build a read-only rule draft without querying markets or running an experiment."""
import json
import re
from datetime import date

from ..backtest.data import fingerprint
from .drafts import resolve_codes
from .strategies import strategies
from .strategy_draft import preview


def explicit_draft(message):
    if re.search("合成|虚构行情|模拟行情|样本回测|预览|草稿|设计", message):
        return True
    if re.search(r"已有策略|已保存|版本|\bv\d+\b", message, re.IGNORECASE):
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


def _single_reference(text):
    """Validate the strategy operand without parsing stock names or output requests."""
    # Resolve action count and extra operands before splitting presentation
    # clauses. A comma must never hide a second or substituted strategy.
    action = r"(?:回测|验证)(?!结果|报告|收益|费用|明细)"
    if (len(re.findall(action, text)) > 1
            or re.search(r"分别\s*(?:进行|执行|做|跑)?\s*(?:回测|验证)|另一(?:条|个|套|种)|其他策略|其余策略"
                         r"|(?:并|再|同时|[，,、；;])\s*(?:以及|和|与|及|对比|比较)", text)):
        return False
    # NUL marks a resolved name, ID or deictic phrase. The action, ticker and
    # dates delimit the operand. Separate instructions can describe any output.
    parts = re.split(r"回测|验证|[\n，,。；;]", text)
    if "\0" in text:
        if text.count("\0") > 1:
            return False
        part = next(p for p in parts if "\0" in p)
        before, _, after = part.partition("\0")
        # Require a complete name. For example, neither 双均线 nor 均线金叉
        # should be treated as the saved strategy 均线.
        if not re.search(r"(?:^|使用|用|按|以|拿|策略|通过|选择|依据|基于)\s*[「“《【]?\s*$", before):
            return False
        if not re.match(r"\s*[」”》】]?\s*(?:的?策略)?\s*"
                        r"(?:$|对(?!比)|在|于|做|跑|进行|执行|从|历史|的|来)", after):
            return False
        # A selection verb with a separate operand belongs to another
        # strategy, regardless of its introductory words. 费用 is a noun.
        return not any(re.search(r"(?:换成|改成|改为|切换到|(?<!费)用)\s*[\w「“《【]", p)
                       for p in parts if p != part)
    # An implicit binding alone may serve a bare command, never an unknown name.
    wording = re.sub(r"请|帮我|使用|用|拿|按|对|从|至|到|的|在|日|策略|进行|一下|再|回测|验证|历史", "", text)
    return not re.search(r"\w", wording)


def confirmed_backtest(store, message, context, evidence):
    """Match the user's request, independently of which tools the model chose."""
    receipts = [r for r in evidence if r.get("backtest")]
    codes = resolve_codes(message)
    if not receipts or not codes or "\0" in message:
        return False
    normalized = re.sub(r"(?<![0-9A-Za-z])(\d{4})(\d{2})(\d{2})(?![0-9A-Za-z])", r"\1-\2-\3", message)
    date_pattern = r"(?<!\d)(\d{4})[-./年](\d{1,2})[-./月](\d{1,2})(?!\d)"
    dates = re.findall(date_pattern, normalized)
    if len(dates) != 2:
        return False
    try:
        start, end = (date(*map(int, day)).isoformat() for day in dates)
    except ValueError:
        return False

    # Match either an exact strategy reference or a unique, known name/version.
    id_pattern = r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])"
    ids = set(re.findall(id_pattern, message.lower()))
    remaining = re.sub(id_pattern, "\0", normalized, flags=re.IGNORECASE)
    remaining = re.sub(date_pattern, "\n", remaining)
    ticker = r"(?<![a-z0-9])(?:sh|sz)?[0-9]{6}(?:\.(?:sh|sz))?(?![a-z0-9])"
    remaining = re.sub(r"(?:A股|标的|股票)\s*[\u4e00-\u9fff]{2,8}\s*[(（]?(?=" + ticker + ")",
                       " ", remaining, flags=re.IGNORECASE)
    remaining = re.sub(ticker, "\n", remaining, flags=re.IGNORECASE)
    # The read-only CLI can use a bundled version before the UI has seeded the database.
    catalog = {row["id"]: row for row in strategies(store, read_only=True)}
    names = set()
    # Prefer complete names when both a substring and its extension are stored.
    for name in sorted({spec["name"] for spec in catalog.values()}, key=len, reverse=True):
        pattern = rf"(?<![A-Za-z0-9_.-]){re.escape(name)}(?![A-Za-z0-9_.-])"
        remaining, count = re.subn(pattern, "\0", remaining, flags=re.IGNORECASE)
        if count:
            names.add(name.casefold())
    if len(names) > 1:
        return False
    implicit = not names and not ids
    if context and context["kind"] == "strategy":
        ids.add(context["id"])
        # A pronoun refers to the version bound by the material, never the latest one.
        remaining = re.sub(
            r"(?:当前|这(?:一)?[个条份]?|此|本)(?:策略的?)?(?:版本|版|策略)"
            r"(?!号|\s*[:：=0-9一二三四五六七八九十])", "\0", remaining)
    elif implicit:
        return False
    # Never silently fall back to a unique saved version for an unreadable qualifier.
    marker = r"(?:版本号?|(?<![a-z])version|(?<![a-z])v(?![a-z]))"
    number = r"([0-9]+|[一二三四五六七八九十])(?![0-9A-Za-z一二三四五六七八九十]|[.．]\d)"
    qualifier = (rf"{marker}\s*[:：=]?\s*v?\s*{number}"
                 rf"|(?<![0-9一二三四五六七八九十.．])(?:第\s*)?{number}\s*版(?!本)")
    versions = []
    for match in re.finditer(qualifier, remaining, re.IGNORECASE):
        value = match[1] or match[2]
        versions.append(value if value.isdecimal() else str("一二三四五六七八九十".index(value) + 1))
    remaining = re.sub(qualifier, " ", remaining, flags=re.IGNORECASE)
    if len(ids) > 1 or len(versions) > 1 or not _single_reference(remaining):
        return False
    matches = [key for key, spec in catalog.items()
               if (not names or spec["name"].casefold() in names) and (not ids or key in ids)
               and (not versions or str(spec["version"]) in versions)]
    if len(matches) != 1:
        return False
    expected = {"strategy_id": matches[0], "start": start, "end": end}
    return any(r["symbol"] in codes and r["backtest"] == expected for r in receipts)
