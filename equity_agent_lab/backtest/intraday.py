"""Synchronous portfolio replay. Only reduced state is carried across calls.

The caller verifies the trading-day calendar, corporate actions and that each
frame is complete. Pending orders are matched before this bar's close is read.
"""
from copy import deepcopy
from dataclasses import fields
from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
from types import SimpleNamespace

from ..market.common import parse_symbol
from ..market.minutes import INTERVALS, bar_ends
from .broker import execute
from .data import _number, fingerprint
from .strategy import Costs


def initial(symbols, cash):
    names = sorted(parse_symbol(code).canonical for code in symbols)
    if not names or len(names) != len(set(names)):
        raise ValueError("股票名单为空或包含重复代码")
    capital = _number(cash, "本金", price=True)
    if capital > 10 ** 12:
        raise ValueError("本金超出支持范围")
    positions = {name: {"shares": 0, "bought_on": None, "value": 0, "fast": None, "slow": None,
                        "count": 0, "pending": None, "signal_time": None} for name in names}
    return {"initial_cash": float(capital), "cash": float(capital), "equity": float(capital),
            "last_time": None, "positions": positions, "fees": 0, "fills": 0, "peak": float(capital),
            "max_drawdown_pct": 0, "strategy_digest": None}


def _rules(spec):
    if (any(type(spec.get(k)) is not int for k in ("interval", "fast", "slow"))
            or spec["interval"] not in INTERVALS or not 1 <= spec["fast"] < spec["slow"]):
        raise ValueError("盘中策略周期或快慢线窗口无效")
    costs = Costs(**{f.name: _number(spec.get(f.name), f.name) for f in fields(Costs)})
    if costs.slippage_bps >= 10000:
        raise ValueError("滑点超出范围")
    # The buyer's slice is set in currency before invoking the shared daily broker.
    return SimpleNamespace(costs=costs, position_pct=Decimal(100))


def _stamp(text):
    try:
        stamp = datetime.fromisoformat(text)
        if stamp.utcoffset() == timedelta(hours=8) and stamp.weekday() < 5:
            return stamp
    except (TypeError, ValueError):
        pass
    raise ValueError("分钟时间应为上海时间的工作日")


def _frames(frames, interval, previous, positions):
    prior = _stamp(previous) if previous else None
    # Carry no raw candles in checkpoints. Holdings already encode their last mark.
    closes = {code: Decimal(str(p["value"])) / p["shares"]
              for code, p in positions.items() if p["shares"]}
    day, grid = None, {}
    for frame in frames:
        stamp = _stamp(frame.get("time"))
        if day != stamp.date():
            day = stamp.date()
            grid = {end: i for i, end in enumerate(bar_ends(day, interval))}
        if stamp not in grid:
            raise ValueError("分钟时间不在指定交易时段或周期边界")
        if prior:
            if prior.date() == day:
                valid = prior in grid and grid[stamp] == grid[prior] + 1
            else:
                valid = (prior.date() < day and prior == prior.replace(hour=15, minute=0, second=0, microsecond=0)
                         and grid[stamp] == 0)
            if not valid:
                raise ValueError("分钟行情缺口、重复或逆序")
        bars = frame.get("bars")
        if not isinstance(bars, dict) or bars.keys() != positions.keys():
            raise ValueError("分钟行情与组合名单不一致")
        checked = {code: _bar(bars[code], stamp, closes.get(code)) for code in positions}
        closes = {code: bar["close"] for code, bar in checked.items()}
        yield stamp, checked
        prior = stamp


def check_zero_volume(row, previous_close):
    """A no-trade interval can only carry forward a single unchanged price."""
    if row["volume_lots"] != 0:
        return
    prices = {Decimal(str(row[key])) for key in ("open", "high", "low", "close")}
    if previous_close is not None:
        prices.add(Decimal(str(previous_close)))
    if len(prices) != 1:
        raise ValueError("零成交量周期出现变价，请核对分钟行情")


def _bar(row, stamp, previous_close):
    if not isinstance(row, dict) or ("time" in row and _stamp(row["time"]) != stamp):
        raise ValueError("分钟行情时间不一致")
    if row.get("unsupported_action") or row.get("cash_dividend"):
        raise ValueError("分钟行情包含未处理的公司行为")
    suspended = row.get("suspended", False)
    if type(suspended) is not bool:
        raise ValueError("停牌标记无效")
    volume = _number(row.get("volume_lots"), "成交量")
    if suspended and volume:
        raise ValueError("停牌与成交量冲突")
    opening, high, low, close = (_number(row.get(k), k, price=True) for k in ("open", "high", "low", "close"))
    upper, lower = (None if row.get(k) is None else _number(row[k], k, price=True)
                    for k in ("limit_up", "limit_down"))
    if (not low <= opening <= high or not low <= close <= high
            or (upper and high > upper) or (lower and low < lower)):
        raise ValueError("分钟价格范围或涨跌停价异常")
    check_zero_volume(row, previous_close)
    return {"opening": opening, "upper": upper, "lower": lower, "close": close, "active": bool(volume)}


def _match(state, bars, stamp, rules, orders):
    positions = state["positions"]
    budget = Decimal(str(state["initial_cash"])) / len(positions)
    cash = Decimal(str(state["cash"]))
    for side in ("sell", "buy"):
        for symbol in sorted(positions):
            p, bar = positions[symbol], bars[symbol]
            if p["pending"] != side:
                continue
            order = {"time": stamp.isoformat(), "symbol": symbol, "side": side, "signal_time": p["signal_time"],
                     "status": "deferred", "reason": "suspended", "shares": 0, "price": None, "fees": 0}
            orders.append(order)
            if not bar["active"]:
                continue
            available = min(cash, budget) if side == "buy" else cash
            fill = execute(side=side, day=stamp.date(), cash=available, shares=p["shares"],
                           bought_on=date.fromisoformat(p["bought_on"]) if p["bought_on"] else None,
                           opening=bar["opening"], upper=bar["upper"], lower=bar["lower"],
                           star=symbol.startswith("688"), strategy=rules)
            order["reason"] = fill.reason
            if fill.reason in ("t_plus_one", "limit_up", "limit_down"):
                continue
            p.update(pending=None, signal_time=None)
            order["status"] = fill.status
            if fill.status == "filled":
                cash += fill.cash_after - available
                p.update(shares=fill.shares_after, bought_on=stamp.date().isoformat() if side == "buy" else None)
                order.update(shares=fill.quantity, price=float(fill.price), fees=float(fill.fees))
                state["fills"] += 1
                state["fees"] = float(Decimal(str(state["fees"])) + fill.fees)
    state["cash"] = float(cash)


def _close(p, bar, stamp, spec):
    if not bar["active"]:
        return
    value = bar["close"]
    p["value"] = float(p["shares"] * value)
    was_above = p["count"] >= spec["slow"] and Decimal(p["fast"]) > Decimal(p["slow"])
    for key in ("fast", "slow"):
        prev = Decimal(p[key]) if p["count"] else value
        p[key] = str(prev + (value - prev) * 2 / (spec[key] + 1))
    p["count"] += 1
    if p["count"] < spec["slow"]:
        return
    above = Decimal(p["fast"]) > Decimal(p["slow"])
    # An exit already required by T+1 stays queued. A blocked entry can expire.
    if p["pending"] == "buy" and not above:
        p.update(pending=None, signal_time=None)
    if p["pending"]:
        return
    if not p["shares"] and above and not was_above:
        p.update(pending="buy", signal_time=stamp.isoformat())
    elif p["shares"] and not above:
        p.update(pending="sell", signal_time=stamp.isoformat())


def advance(state, spec, frames):
    """Return the new checkpoint and just this batch's curve and order attempts."""
    state = deepcopy(state)
    rules = _rules(spec)
    digest = fingerprint(spec)
    if state["strategy_digest"] not in (None, digest):
        raise ValueError("盘中检查点与策略版本不一致")
    state["strategy_digest"] = digest
    positions = state["positions"]
    curve, orders = [], []
    with localcontext() as ctx:
        ctx.prec = 28
        for stamp, bars in _frames(frames, spec["interval"], state["last_time"], positions):
            _match(state, bars, stamp, rules, orders)
            equity = Decimal(str(state["cash"]))
            for code, p in positions.items():
                _close(p, bars[code], stamp, spec)
                equity += Decimal(str(p["value"]))
            peak = max(equity, Decimal(str(state["peak"])))
            drawdown = float((peak - equity) * 100 / peak)
            state.update(equity=float(equity), peak=float(peak), last_time=stamp.isoformat(),
                         max_drawdown_pct=max(state["max_drawdown_pct"], drawdown))
            curve.append({"time": state["last_time"], "equity": state["equity"]})
    return {"state": state, "curve": curve, "orders": orders}
