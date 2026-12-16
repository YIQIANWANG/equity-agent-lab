"""Forward-only paper accounts. A settlement replay never places a live order."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext

from .. import market
from ..backtest import _simulate, parse_strategy
from ..backtest.data import fingerprint, prepare_history
from .store import Conflict
from .strategies import strategy


_CLOSE = time(15, 30)


def _clock(now):
    if now is None:
        return datetime.now(market.SHANGHAI)
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("模拟时钟须包含时区")
    return now.astimezone(market.SHANGHAI)


def activate(store, strategy_id, symbol, *, now=None):
    """Registration starts a cash-only account. Never admit a caller-supplied start date."""
    code = market.parse_symbol(symbol).canonical
    spec = strategy(store, strategy_id)
    current = _clock(now)
    start = current.date() + timedelta(days=int(current.time() >= _CLOSE))
    key = fingerprint(["paper", strategy_id, code])
    cash = spec["initial_cash"]
    return store.put("paper", key, {
        "strategy_id": strategy_id, "name": spec["name"], "version": spec["version"],
        "strategy_sha256": fingerprint(spec), "symbol": code, "start": start.isoformat(),
        "activated_at": current.isoformat(), "as_of": None, "input_sha256": None, "source": None,
        "initial_cash": cash, "cash": cash, "shares": 0, "equity": cash, "return_pct": 0.0,
        "curve": [], "orders": [], "pending": None,
    })


def _settle(account, spec, sessions):
    code = account["symbol"]
    end = max(sessions).isoformat()
    history = market.get_history(code, account["start"], end, sessions=sessions)
    symbol, bars, digest = prepare_history(history, (), minimum_tradable=0)
    if symbol.canonical != code or [bar.day for bar in bars] != sorted(sessions):
        raise ValueError("日线标的或交易日期与模拟账户不一致")
    if history["source"] == "eastmoney":
        raise ValueError("备用源缺少公司行为信息，未结账，请在主数据源恢复后重试")
    if history["source"] not in ("tencent", "synthetic"):
        raise ValueError("未知的模拟行情来源")

    if account["as_of"] is not None:
        # Rehash the previously settled window with its own original last bar.
        # The M2 digest covers source, OHLC, volume, dividends and price limits.
        prefix = history["data"][:len(account["curve"])]
        _, _, prior = prepare_history({**history, "data": prefix}, (), minimum_tradable=0)
        if prior != account["input_sha256"]:
            raise Conflict("已结算日线或来源发生修订，停止推进")

    result = _simulate(spec, symbol, bars)
    curve = []
    for point in result["equity_curve"]:
        change = (Decimal(str(point["equity"])) - spec.initial_cash) / spec.initial_cash
        curve.append({**{k: point[k] for k in ("date", "cash", "shares", "equity", "signal")},
                      "nav": float(1 + round(change, 8))})
    orders = [{"symbol": code, **order} for order in result["orders"]]
    cutoff = account["as_of"]
    if cutoff:
        prior_curve = [p for p in curve if p["date"] <= cutoff]
        prior_orders = [o for o in orders if o["date"] <= cutoff]
        if (prior_curve != account["curve"] or prior_orders != account["orders"]
                or any(prior_curve[-1][k] != account[k] for k in ("cash", "shares", "equity"))):
            raise Conflict("复算与已结算的模拟记录不一致，停止推进")
        prior_state = result if end == cutoff else _simulate(spec, symbol, bars[:len(prior_curve)])
        if (account["pending"] != prior_state["pending"] or account["source"] != history["source"]
                or account["return_pct"] != prior_state["metrics"]["return_pct"]):
            raise Conflict("待执行信号、来源或收益不一致")
        if end == cutoff:
            return None
    metrics = result["metrics"]
    return {
        **account, "as_of": end, "input_sha256": digest, "source": history["source"],
        "cash": metrics["final_cash"], "shares": metrics["final_shares"],
        "equity": metrics["final_equity"], "return_pct": metrics["return_pct"],
        "curve": curve, "orders": orders, "pending": result["pending"],
    }


def advance(store, key, *, now=None):
    """Check the complete settled prefix before atomically publishing a catch-up."""
    account = store.get("paper", key)
    current = _clock(now)
    start = date.fromisoformat(account["start"])
    end = current.date() - timedelta(days=int(current.time() < _CLOSE))
    if (current < datetime.fromisoformat(account["activated_at"])
            or account["as_of"] is not None and end.isoformat() < account["as_of"]):
        raise Conflict("模拟账户不能回退")
    if end < start:
        return account
    spec = strategy(store, account["strategy_id"])
    if fingerprint(spec) != account["strategy_sha256"]:
        raise Conflict("模拟账户绑定的策略版本已变化")
    sessions = market.trading_days(start, end)
    if not isinstance(sessions, (set, frozenset)) or any(
            type(day) is not date or day.weekday() >= 5 or not start <= day <= end for day in sessions):
        raise ValueError("模拟交易日历无效")
    if account["as_of"] is not None:
        past = [day.isoformat() for day in sorted(sessions) if day.isoformat() <= account["as_of"]]
        if past != [point["date"] for point in account["curve"]]:
            raise Conflict("已结算交易日历发生变化，停止推进")
    if not sessions:
        return account
    with localcontext() as context:
        context.prec = 40
        context.rounding = ROUND_HALF_UP
        update = _settle(account, parse_strategy({k: v for k, v in spec.items() if k != "id"}), sessions)
    if update is None:
        return account
    return store.put("paper", key, update, rev=account["rev"])
