"""Translate a closed set of Chinese rules and preview only explicitly requested synthetic runs."""
import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from ..backtest import parse_strategy, run_backtest
from ..market.benchmark import BENCHMARKS
from ..market.common import SHANGHAI, parse_symbol
from ..providers import read_json

_ROOT = Path(__file__).resolve().parents[2]
_NUM = r"[0-9]{1,13}(?:\.[0-9]{1,6})?"
_DAYS = r"(?:[0-9]{1,5}|[一二两三四五六七八九十]{1,3})"
_DATE = r"([0-9]{4})[-/年]([0-9]{1,2})[-/月]([0-9]{1,2})日?"
_MA = rf"(?:MA\s*({_DAYS})|({_DAYS})\s*日(?:均线|线))"
_FEES = {"佣金": "commission_bps", "印花税": "sell_tax_bps", "卖出税": "sell_tax_bps",
         "过户费": "transfer_bps", "滑点": "slippage_bps"}


def _count(text):
    if text.isascii():
        return int(text)
    text = text.replace("两", "二")
    digits = "零一二三四五六七八九"
    if re.fullmatch("[一二三四五六七八九]", text):
        return digits.index(text)
    if re.fullmatch("[一二三四五六七八九]?十[一二三四五六七八九]?", text):
        a, b = text.split("十")
        return (digits.index(a) if a else 1) * 10 + (digits.index(b) if b else 0)
    raise ValueError


def _rules(text, draft):
    # Remove only complete, understood tokens. Every leftover condition is a
    # blocker, even when a runnable strategy could be made from the rest.
    def take(pattern):
        nonlocal text
        matches = list(re.finditer(pattern, text))
        if len(matches) > 1:
            raise ValueError
        if matches:
            m = matches[0]
            text = text[:m.start()] + " " + text[m.end():]
            return m

    spec = read_json(_ROOT / "strategies/three-down.json")
    spec["entry"], spec["exit"] = {}, {}
    label = []
    down = take(rf"(?:连续下跌|连续跌|连跌)\s*({_DAYS})\s*(?:个交易日|交易日|天|日)(?:之后|后)?\s*(?:买入|买进|开仓|建仓)")
    cross = take(rf"{_MA}\s*(?:上穿|金叉)\s*{_MA}(?:后|时)?\s*(?:买入|买进|开仓|建仓)")
    hold = take(rf"(?:持有|持仓)(?:期)?\s*({_DAYS})\s*(?:个交易日|交易日|天|日)(?:(?:之后|后|时)?\s*(?:卖出|平仓|清仓))?")
    below = take(rf"{_MA}\s*(?:下穿|死叉)\s*{_MA}(?:后|时)?\s*(?:卖出|平仓|清仓)")
    if bool(down) == bool(cross) or bool(hold) == bool(below):
        draft["gaps"].append("请分别指定一条买卖规则，例如连跌3天买入，持有5天卖出。")
        return
    if down:
        n = _count(down[1])
        spec["entry"]["consecutive_down"] = n
        label.append(f"连跌{n}日买入")
    if hold:
        n = _count(hold[1])
        spec["exit"]["holding_days"] = n
        label.append(f"持有{n}日卖出")
    for match, side, key, action in ((cross, "entry", "sma_cross_above", "上穿"),
                                     (below, "exit", "sma_cross_below", "下穿")):
        if match:
            fast, slow = _count(match[1] or match[2]), _count(match[3] or match[4])
            spec[side][key] = dict(fast=fast, slow=slow)
            label.insert(0 if match is cross else 1, f"MA{fast}{action}MA{slow}")
    spec["name"] = "-".join(label)
    version = take(r"(?:版本\s*V?|V)\s*([0-9]{1,6})(?![0-9])")
    if version:
        spec["version"] = int(version[1])
    cash = take(rf"(?:初始资金|初始本金|本金|资金)\s*[为:=]?\s*({_NUM})\s*(万?)元?(?![0-9])")
    if cash:
        spec["initial_cash"] = Decimal(cash[1]) * (10000 if cash[2] else 1)
    position = take(rf"(?:(?:目标)?仓位\s*[为:=]?\s*({_NUM})%|({_NUM})%仓位|满仓|全仓|半仓)")
    if position:
        spec["position_pct"] = (Decimal(position[1] or position[2]) if position[1] or position[2]
                                else 50 if position[0] == "半仓" else 100)
    rates = spec["costs"]
    if take(r"零成本|无交易成本"):
        rates = spec["costs"] = dict.fromkeys(rates, 0)
        if re.search(r"佣金|印花税|卖出税|过户费|滑点", text):
            raise ValueError
    minimum = take(rf"(?:最低佣金|最低手续费)\s*[为:=]?\s*({_NUM})元")
    if minimum:
        rates["minimum_commission"] = Decimal(minimum[1])
    used = set()
    for key, field in _FEES.items():
        rate = take(rf"{key}(?:率)?\s*[为:=]?\s*(?:({_NUM})\s*(BPS?|个?基点|%)|万(?:分之)?({_NUM}|{_DAYS}))")
        if not rate:
            continue
        if field in used:
            raise ValueError
        used.add(field)
        if rate[3]:
            value = Decimal(rate[3]) if rate[3].isascii() else _count(rate[3])
        else:
            value = Decimal(rate[1]) * (100 if rate[2] == "%" else 1)
        rates[field] = value

    target = take(r"(?<![0-9A-Z])(?:SH|SZ)?[0-9]{6}(?:\.(?:SH|SZ))?(?![0-9A-Z])")
    if target:
        draft["symbol"] = parse_symbol(target[0]).canonical
    period = take(rf"{_DATE}\s*(?:到|至|~|—|-)\s*{_DATE}")
    if period:
        start, end = date(*map(int, period.groups()[:3])), date(*map(int, period.groups()[3:]))
        if not date(1990, 12, 19) <= start < end <= datetime.now(SHANGHAI).date() or (end - start).days >= 1830:
            raise ValueError
        draft.update(start=str(start), end=str(end))

    unused = re.sub(r"请|帮我|使用|用|采用|基于|做一下|做|一下|进行|运行|执行|一个|策略|回测|验证|设计|生成|仅预览|只预览|预览|"
                    r"单股|多股|组合|选股|合成(?:样本|数据)|真实(?:数据|行情)?|在线|历史数据|股票代码|标的|沪深A股|"
                    r"区间|日期|从|参数|规则|草稿|[ \t\n,。:;、]", "", text)
    if unused:
        draft["gaps"].append("含未识别的条件或证券名称，请用六位代码并明确买卖规则、区间及费用单位。")
        return
    return parse_strategy(spec)


def preview(message: str) -> dict:
    data = dict(title="策略预览", definition=None, source="unspecified", symbol=None, start=None, end=None,
                benchmark=None, mode="single", assumptions=[], gaps=[], summary=None, executed=False)
    gaps, assumptions = data["gaps"], data["assumptions"]
    if not isinstance(message, str) or not 0 < len(message) <= 2048:
        gaps.append("未回测，请用简短文字说明买卖规则及验证数据。")
        return data
    text = unicodedata.normalize("NFKC", message).upper()
    sample = bool(re.search(r"合成(?:样本|数据)", text))
    explicit = "回测" in text and not re.search(r"仅|只|预览|草稿|不执行|不运行|不回测", text)
    if re.search("组合|多股|选股", text):
        data["mode"] = "portfolio"
    for code, name in BENCHMARKS.items():
        text, n = re.subn(rf"(?:基准(?:指数)?|对照)\s*[为:=]?\s*(?:{name}|{re.escape(code)})(?![0-9])", " ", text)
        if n:
            if data["benchmark"] or n > 1:
                gaps.append("请明确唯一基准。")
            data["benchmark"] = code
    if gaps:
        return data
    try:
        parsed = _rules(text, data)
    except (ValueError, ArithmeticError):
        gaps.append("规则、数值或日期不合法，或相同参数重复。请核对交易所、区间、周期及费用。")
        parsed = None
    real = data["symbol"] or data["start"] or re.search("真实|在线|历史数据", text)
    data["source"] = "online" if real else "sample" if sample else "unspecified"
    if sample and real:
        gaps.append("合成样本不能与真实标的、指定日期或在线数据混用。")
    if data["mode"] == "portfolio":
        gaps.append("组合须进入策略实验室确认历史股票池、基准、训练截止日和样本外窗口，锁定后单独执行。")
    elif data["source"] != "sample":
        if not data["symbol"] or not data["start"]:
            gaps.append("真实验证请给出沪深 A 股代码及 YYYY-MM-DD 至 YYYY-MM-DD 区间，或明确要求合成样本。")
    if data["benchmark"]:
        assumptions.append("基准仅作对照参数，单股合成样本没有基准比较。")
    if parsed:
        spec = parsed.to_dict()
        data.update(title=spec["name"], definition=spec)
        rates = spec["costs"]
        assumptions += [f"版本 {spec['version']}，初始资金 {spec['initial_cash']} 元，仓位 {spec['position_pct']}%。",
                        f"双向佣金 {rates['commission_bps']} bp，最低 {rates['minimum_commission']} 元/笔，"
                        f"卖出税 {rates['sell_tax_bps']} bp，双向过户费 {rates['transfer_bps']} bp，"
                        f"滑点 {rates['slippage_bps']} bp。未指定的数值沿用 three-down 示例。",
                        "未复权收盘判断，下一交易日开盘尝试成交，买入成交日计持有第 1 日。"]
    if parsed and sample and explicit and not gaps and not data["benchmark"]:
        history = read_json(_ROOT / "examples/backtest.json")
        if history["source"] != "synthetic":
            raise ValueError("离线样本来源异常")
        result = run_backtest(parsed, history)
        metrics = result["metrics"]
        assumptions.append("仅用 examples/backtest.json 合成日线演算，代码是样本标识，未查询真实行情。")
        if not metrics["fills"]:
            assumptions.append("样本内没有成交。请检查信号、指标预热期、限价或资金约束。")
        if result["pending"]:
            assumptions.append("期末有待成交信号。")
        data.update(executed=True, symbol=result["symbol"], start=result["start"], end=result["end"],
                    summary={k: metrics[k] for k in ("return_pct", "max_drawdown_pct")},
                    pending=bool(result["pending"]), fills=metrics["fills"], run_sha256=result["run_sha256"])
    else:
        assumptions.append("未回测。这里只预览参数，不联网、不保存、不执行交易。")
    return data
