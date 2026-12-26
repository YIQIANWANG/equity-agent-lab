"""Deterministic opening fills for one long position, without market data access."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .strategy import Strategy


_CENT = Decimal("0.01")
_ZERO = Decimal("0.00")


def _money(value: Decimal) -> Decimal:
    return value.quantize(_CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Fill:
    status: str
    reason: str | None
    cash_after: Decimal
    shares_after: int
    quantity: int = 0
    price: Decimal | None = None
    commission: Decimal = _ZERO
    transfer_fee: Decimal = _ZERO
    sell_tax: Decimal = _ZERO
    slippage: Decimal = _ZERO

    @property
    def fees(self) -> Decimal:
        return self.commission + self.transfer_fee + self.sell_tax


def execute(*, side: str, day: date, bought_on: date | None, cash: Decimal,
            shares: int, opening: Decimal, upper: Decimal | None,
            lower: Decimal | None, star: bool, strategy: Strategy) -> Fill:
    """Buy from flat or liquidate on an open session. Limits are supplied by the caller."""
    if side not in ("buy", "sell"):
        raise ValueError("仅支持 buy 或 sell")
    if not cash.is_finite() or cash < 0 or type(shares) is not int or shares < 0:
        raise ValueError("现金须为非负有限数，持仓须为非负整数")
    for value in (opening, upper, lower):
        if value is not None and (not value.is_finite() or value <= 0 or value != _money(value)):
            raise ValueError("开盘价和限价须为精确到分的正数")
    if upper is not None and lower is not None and upper < lower:
        raise ValueError("涨停价不得低于跌停价")

    def reject(reason: str) -> Fill:
        return Fill("rejected", reason, cash, shares)

    buying = side == "buy"
    if buying:
        if shares:
            return reject("already_in_position")
        if upper is not None and opening >= upper:
            return reject("limit_up")
    else:
        if not shares:
            return reject("no_position")
        if bought_on is None or bought_on >= day:
            return reject("t_plus_one")
        if lower is not None and opening <= lower:
            return reject("limit_down")

    costs = strategy.costs
    move = opening * costs.slippage_bps / 10_000
    price = _money(opening + move if buying else opening - move)
    if upper is not None:
        price = min(price, upper)
    if lower is not None:
        price = max(price, lower)
    if price <= 0:
        raise ValueError("滑点后的成交价必须为正")

    def charges(amount: Decimal) -> tuple[Decimal, Decimal, Decimal]:
        commission = max(costs.minimum_commission, amount * costs.commission_bps / 10_000)
        transfer = amount * costs.transfer_bps / 10_000
        tax = _ZERO if buying else amount * costs.sell_tax_bps / 10_000
        return _money(commission), _money(transfer), _money(tax)

    if buying:
        # Use the unrounded budget. The fee floor and separate cent rounding are
        # included in every candidate so a boundary order cannot overspend.
        budget = cash * strategy.position_pct / 100
        step = 1 if star else 100
        left, right = 0, int(budget // (price * step))
        while left < right:
            mid = (left + right + 1) // 2
            amount = price * step * mid
            if amount + sum(charges(amount)) <= budget:
                left = mid
            else:
                right = mid - 1
        quantity = left * step
        if quantity < (200 if star else 100):
            return reject("insufficient_cash")
    else:
        quantity = shares

    amount = price * quantity
    commission, transfer, tax = charges(amount)
    balance = cash + (-amount if buying else amount) - commission - transfer - tax
    if balance < 0:
        return reject("insufficient_cash")
    # Slippage is already in the execution price, so only report its magnitude.
    return Fill("filled", None, balance, quantity if buying else 0, quantity, price,
                commission, transfer, tax, abs(price - opening) * quantity)
