"""Versioned, declarative rules evaluated at the close of each valid trading day."""

import re
import sys
from dataclasses import asdict, dataclass, fields
from datetime import date
from decimal import Decimal, localcontext
from typing import Optional

from ..market.benchmark import BENCHMARKS
from ..market.common import parse_symbol
from .components import Execution, Factors, Market, Risk, Universe
from .data import fingerprint


def strategy_key(name, version):
    """All competing edits targeting a version share its immutable identifier."""
    return fingerprint(["strategy", name, version])


@dataclass(frozen=True)
class Costs:
    commission_bps: Decimal
    minimum_commission: Decimal
    sell_tax_bps: Decimal
    transfer_bps: Decimal
    slippage_bps: Decimal


@dataclass(frozen=True)
class _Cross:
    fast: int
    slow: int

    def triggered(self, closes: list[Decimal], *, above: bool) -> bool:
        """A tie is allowed yesterday. Today the fast SMA must be strictly across."""
        if len(closes) <= self.slow:
            return False

        def gap(end):
            fast_sum = sum(closes[end - self.fast:end])
            slow_sum = sum(closes[end - self.slow:end])
            return fast_sum * self.slow - slow_sum * self.fast

        previous, current = gap(len(closes) - 1), gap(len(closes))
        return previous <= 0 < current if above else previous >= 0 > current


@dataclass(frozen=True)
class _RSI:
    period: int
    threshold: Decimal

    def triggered(self, closes: list[Decimal]) -> bool:
        """Simple-window RSI, with a flat window defined as neutral (50)."""
        if len(closes) <= self.period:
            return False
        gains = losses = Decimal(0)
        for i in range(len(closes) - self.period, len(closes)):
            change = closes[i] - closes[i - 1]
            if change > 0:
                gains += change
            else:
                losses -= change
        movement = gains + losses
        return 100 * gains < self.threshold * movement if movement else 50 < self.threshold


@dataclass(frozen=True)
class _Entry:
    consecutive_down: Optional[int]
    rsi_below: Optional[_RSI]
    sma_cross_above: Optional[_Cross]


@dataclass(frozen=True)
class _Exit:
    holding_days: Optional[int]
    sma_cross_below: Optional[_Cross]


def _json_number(value: Decimal):
    return int(value) if value == value.to_integral_value() else float(value)


@dataclass(frozen=True)
class _Legacy:
    schema_version: int
    name: str
    version: int
    initial_cash: Decimal
    position_pct: Decimal
    costs: Costs
    entry: _Entry
    exit: _Exit


@dataclass(frozen=True)
class Strategy(_Legacy):
    market: Optional[Market] = None
    universe: Optional[Universe] = None
    factors: Optional[Factors] = None
    risk: Optional[Risk] = None
    execution: Optional[Execution] = None

    def to_dict(self) -> dict:
        def encode(items):
            return {k: _json_number(v) if isinstance(v, Decimal) else list(v) if isinstance(v, tuple) else v
                    for k, v in items if v is not None}

        return asdict(self, dict_factory=encode)

    @property
    def market_index(self):
        return self.market.index if self.market else None

    def check_universe(self, code, day):
        if self.universe and self.universe.symbols:
            if self.universe.known_on > day:
                raise ValueError("股票池名单可得日晚于研究起点，不能使用未来名单")
            if code not in self.universe.symbols:
                raise ValueError(f"{code} 不在策略股票池内，请核对所选版本及历史名单")

    def entry_signal(self, closes: list[Decimal]) -> bool:
        """All configured entry conditions must pass on this close."""
        rule = self.entry
        n = rule.consecutive_down
        if n is not None:
            if len(closes) <= n or any(closes[i] >= closes[i - 1] for i in range(-n, 0)):
                return False
        if rule.rsi_below and not rule.rsi_below.triggered(closes):
            return False
        return rule.sma_cross_above is None or rule.sma_cross_above.triggered(closes, above=True)

    def exit_signal(self, closes: list[Decimal], holding_days: int) -> bool:
        """Any configured exit suffices. The entry fill day's close counts as day one."""
        if not closes or holding_days < 1:
            return False
        if self.exit.holding_days and holding_days >= self.exit.holding_days:
            return True
        cross = self.exit.sma_cross_below
        return cross is not None and cross.triggered(closes, above=False)


def _check_fields(obj, model, path: str, *, subset: bool = False) -> None:
    names = {f.name for f in fields(model)}
    keys = set(obj) if isinstance(obj, dict) else set()
    if not keys or not (keys <= names if subset else keys == names):
        mode = "至少指定一项，仅支持" if subset else "必须且只能包含"
        raise ValueError(f"{path} {mode} {', '.join(sorted(names))}")


def _integer(value, path: str) -> int:
    if isinstance(value, Decimal) and value.is_finite() and 0 < value <= sys.maxsize:
        if value == value.to_integral_value():
            value = int(value)
    if type(value) is not int or not 0 < value <= sys.maxsize:
        raise ValueError(f"{path} 必须是正整数")
    return value


def _number(value, path: str, maximum: int, places: int = 6) -> Decimal:
    if type(value) not in (int, float, Decimal):
        raise ValueError(f"{path} 必须是数字")
    number = Decimal(str(value)) if isinstance(value, float) else Decimal(value)
    if not number.is_finite() or not 0 <= number <= maximum:
        raise ValueError(f"{path} 必须是 0 至 {maximum} 之间的有限数")
    with localcontext() as ctx:
        ctx.prec = 28
        if number != number.quantize(Decimal(1).scaleb(-places)):
            raise ValueError(f"{path} 最多支持 {places} 位小数")
    if Decimal(str(_json_number(number))) != number:
        raise ValueError(f"{path} 超出 JSON 可往返精度")
    return number


def _cross(section: dict, name: str) -> Optional[_Cross]:
    if name not in section:
        return None
    rule = section[name]
    _check_fields(rule, _Cross, name)
    fast, slow = _integer(rule["fast"], name + ".fast"), _integer(rule["slow"], name + ".slow")
    if fast >= slow:
        raise ValueError(f"{name} 的 fast 必须小于 slow")
    return _Cross(fast, slow)


def _market(spec):
    if spec == {}:
        return Market()
    _check_fields(spec, Market, "市场环境")
    index = spec["index"]
    if not isinstance(index, str) or index not in BENCHMARKS:
        raise ValueError("市场指数仅支持 " + "、".join(BENCHMARKS))
    n = _integer(spec["above_sma"], "指数均线天数")
    if n < 2:
        raise ValueError("指数均线天数至少为 2")
    return Market(index, n)


def _universe(spec):
    if spec == {}:
        return Universe()
    _check_fields(spec, Universe, "股票池")
    source, known, symbols = spec["source"], spec["known_on"], spec["symbols"]
    if not isinstance(source, str) or not re.fullmatch(r"[\w.-]{1,64}", source):
        raise ValueError("名单来源须为 1 至 64 位字母、数字、汉字或 ._- 组成的版本标识")
    try:
        if date.fromisoformat(known).isoformat() != known:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("名单可得日须为有效日期 YYYY-MM-DD") from None
    if not isinstance(symbols, list) or not symbols:
        raise ValueError("股票池需要非空的股票代码列表")
    codes = tuple(sorted(parse_symbol(s).canonical for s in symbols))
    if len(codes) != len(set(codes)):
        raise ValueError("股票池包含重复代码")
    return Universe(source, known, codes)


def _momentum(value, path):
    if type(value) not in (int, float, Decimal):
        raise ValueError(f"{path} 必须是数字")
    number = Decimal(str(value))
    if not number.is_finite() or number < -100:
        raise ValueError(f"{path} 须为不小于 -100 的有限数")
    _number(number.copy_abs(), path, 10**12)
    return number


def _factors(spec, entry):
    if spec == {}:
        return Factors()
    _check_fields(spec, Factors, "动量因子", subset=True)
    n = _integer(spec.get("lookback"), "动量天数")
    lower = _momentum(spec["min_pct"], "动量下限") if "min_pct" in spec else None
    upper = _momentum(spec["max_pct"], "动量上限") if "max_pct" in spec else None
    if lower is None and upper is None:
        raise ValueError("动量因子至少指定一个上下限")
    if lower is not None and upper is not None and lower > upper:
        raise ValueError("动量下限不能高于上限")
    if upper == -100:
        raise ValueError("收盘价为正，含息动量上限必须高于 -100%")
    if lower is not None and lower >= 0:
        if entry.consecutive_down and n <= entry.consecutive_down:
            raise ValueError("动量下限与连续下跌条件冲突，请调整动量天数或下限")
        rsi = entry.rsi_below
        if rsi and n == rsi.period and rsi.threshold <= 50:
            raise ValueError("同一窗口内，非负动量与 RSI 低于 50 或更低阈值冲突")
    return Factors(n, lower, upper)


def _risk(spec, pct):
    if spec == {}:
        return Risk()
    _check_fields(spec, Risk, "风控", subset=True)
    values = {k: _number(v, k, 10000 if k == "take_profit_pct" else 100) for k, v in spec.items()}
    if not all(values.values()):
        raise ValueError("止损、止盈和仓位上限必须为正数")
    risk = Risk(**values)
    if risk.max_position_pct is not None and pct > risk.max_position_pct:
        raise ValueError("目标仓位不能高于仓位上限")
    return risk


def parse_strategy(config: dict) -> Strategy:
    """Both schemas are closed. Never infer components or costs from a later edition."""
    schema = _integer(config.get("schema_version") if isinstance(config, dict) else None, "schema_version")
    if schema not in (1, 2):
        raise ValueError("策略仅支持 schema_version 1 或 2")
    _check_fields(config, _Legacy if schema == 1 else Strategy, "策略")
    name = config["name"]
    if not isinstance(name, str) or not re.fullmatch(r"[\w.-]{1,64}", name):
        raise ValueError("策略名应由 1 至 64 位字母、数字、汉字或 ._- 组成")
    version = _integer(config["version"], "version")
    cash = _number(config["initial_cash"], "initial_cash", 10**12, 2)
    pct = _number(config["position_pct"], "position_pct", 100)
    if not cash or not pct:
        raise ValueError("initial_cash 和 position_pct 必须大于 0")

    rates = config["costs"]
    _check_fields(rates, Costs, "costs")
    costs = Costs(**{
        k: _number(v, k, 10**12, 2) if k == "minimum_commission" else _number(v, k, 10000)
        for k, v in rates.items()
    })
    sell_bps = costs.commission_bps + costs.sell_tax_bps + costs.transfer_bps
    if costs.slippage_bps >= 10000 or sell_bps >= 10000:
        raise ValueError("滑点和卖出总费率均须小于 10000 个基点")

    entry, exit_rules = config["entry"], config["exit"]
    _check_fields(entry, _Entry, "entry", subset=True)
    _check_fields(exit_rules, _Exit, "exit", subset=True)
    rsi = None
    if "rsi_below" in entry:
        rule = entry["rsi_below"]
        _check_fields(rule, _RSI, "rsi_below")
        rsi = _RSI(_integer(rule["period"], "rsi_below.period"),
                   _number(rule["threshold"], "rsi_below.threshold", 100))
    down = hold = None
    if "consecutive_down" in entry:
        down = _integer(entry["consecutive_down"], "consecutive_down")
    if "holding_days" in exit_rules:
        hold = _integer(exit_rules["holding_days"], "holding_days")
    buy = _Entry(down, rsi, _cross(entry, "sma_cross_above"))
    common = (schema, name, version, cash, pct, costs, buy,
              _Exit(hold, _cross(exit_rules, "sma_cross_below")))
    if schema == 1:
        return Strategy(*common)
    if rsi and not rsi.threshold:
        raise ValueError("RSI 低于 0 永远无法触发，请设置正阈值")
    if down and buy.sma_cross_above and down >= buy.sma_cross_above.slow - 1:
        raise ValueError("连续下跌覆盖慢均线窗口，快均线无法同时上穿")
    execution = config["execution"]
    _check_fields(execution, Execution, "成交规则")
    if execution["timing"] != "next_open" or execution["on_blocked"] not in ("defer", "cancel"):
        raise ValueError("只支持次日开盘成交，停牌或零量时须选择顺延或取消")
    return Strategy(*common, _market(config["market"]), _universe(config["universe"]),
                    _factors(config["factors"], buy), _risk(config["risk"], pct), Execution(**execution))
