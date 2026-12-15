"""Versioned, declarative rules evaluated at the close of each valid trading day."""

import re
import sys
from dataclasses import asdict, dataclass, fields
from decimal import Decimal, localcontext
from typing import Optional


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
class Strategy:
    schema_version: int
    name: str
    version: int
    initial_cash: Decimal
    position_pct: Decimal
    costs: Costs
    entry: _Entry
    exit: _Exit

    def to_dict(self) -> dict:
        def encode(items):
            return {k: _json_number(v) if isinstance(v, Decimal) else v
                    for k, v in items if v is not None}

        return asdict(self, dict_factory=encode)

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


def parse_strategy(config: dict) -> Strategy:
    """Validate the complete v1 schema. No expressions or implicit cost defaults."""
    _check_fields(config, Strategy, "策略")
    if _integer(config["schema_version"], "schema_version") != 1:
        raise ValueError("仅支持 schema_version 为 1 的策略")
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
    return Strategy(1, name, version, cash, pct, costs,
                    _Entry(down, rsi, _cross(entry, "sma_cross_above")),
                    _Exit(hold, _cross(exit_rules, "sma_cross_below")))
