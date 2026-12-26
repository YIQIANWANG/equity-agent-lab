"""Single-security, long-only daily backtesting. No data fetching or order routing."""

from collections import Counter
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal, localcontext

from .broker import Fill, execute
from .components import market_inputs
from .data import CENT, fingerprint, prepare_history
from .strategy import Strategy, parse_strategy

__all__ = ["Strategy", "parse_strategy", "run_backtest"]
METHOD = "daily-long-v1"


def _order(intent, day, fill):
    return {
        **intent, "date": day.isoformat(), "status": fill.status, "reason": fill.reason,
        "quantity": fill.quantity, "price": float(fill.price) if fill.price is not None else None,
        "commission": float(fill.commission), "transfer_fee": float(fill.transfer_fee),
        "sell_tax": float(fill.sell_tax), "fees": float(fill.fees), "slippage": float(fill.slippage),
        "cash_after": float(fill.cash_after), "shares_after": fill.shares_after,
    }


def _percent(ratio):
    return float(round(ratio * 100, 6))


def run_backtest(config, history: dict, *, suspended_dates: Iterable[str] = (), benchmark=None) -> dict:
    """Use an M1 unadjusted daily response. Only confirmed missing sessions can be skipped."""
    with localcontext() as context:
        context.prec = 40
        context.rounding = ROUND_HALF_UP
        strategy = parse_strategy(config.to_dict() if isinstance(config, Strategy) else config)
        symbol, bars, digest = prepare_history(history, suspended_dates)
        strategy.check_universe(symbol.canonical, bars[0].day.isoformat())
        if benchmark is not None and "benchmark" in history:
            raise ValueError("请只指定一份市场指数")
        index = history.get("benchmark") if benchmark is None else benchmark
        source = history["source"]
        gate, digest = market_inputs(strategy, bars, index, digest, source)
        spec = strategy.to_dict()
        result = _simulate(strategy, symbol, bars, market_gate=gate)
        warnings = [
            "模拟采用普通交易日限价和固定费率，未模拟盘口排队、冲击容量和历史特殊证券状态。",
            "仅识别输入标注的现金分红，按除息日税前入账。请复核分红、送转、配股及限价资料。",
        ]
        if source == "eastmoney":
            warnings.append("东方财富备用日线未附带公司行为信息，跨除权息区间的结果可能失真。")
        return {
            "method": METHOD, "symbol": symbol.canonical, "currency": "CNY", "source": source,
            "start": bars[0].day.isoformat(), "end": bars[-1].day.isoformat(),
            "strategy": spec, "input_sha256": digest,
            "run_sha256": fingerprint([METHOD, spec, digest]),
            "suspended_dates": sorted(history["missing_dates"]),
            "warnings": warnings,
            **result,
        }


def _simulate(strategy, symbol, bars, *, warmup=(), market_gate=None):
    cash = peak = equity = strategy.initial_cash
    shares = held_days = wins = round_trips = 0
    fees = slippage = dividends = cumulative_dividend = drawdown = Decimal(0)
    bought_on = pending = None
    entry_cash = cash
    closes, raw, orders, curve = [], [], [], []
    fill_price = entry_mark = None

    def entry(bar):
        if strategy.market_index:
            day = bar.day.isoformat()
            if market_gate is None or day not in market_gate:
                raise ValueError("信号日缺少市场指数")
            if not market_gate[day]:
                return False
        if strategy.factors and not strategy.factors.allows(closes, raw):
            return False
        return strategy.entry_signal(closes)

    def intent(side, day, trigger):
        order = {"side": side, "signal_date": day.isoformat()}
        if strategy.schema_version == 2:
            order["trigger"] = trigger
        return order

    # Start a fresh account. Earlier bars can prepare indicators, never positions or P&L.
    for bar in warmup:
        if not bar.blocked:
            cumulative_dividend += bar.dividend
            closes.append(bar.close + cumulative_dividend)
            raw.append(bar.close)
    if warmup and not warmup[-1].blocked and entry(warmup[-1]):
        pending = intent("buy", warmup[-1].day, "entry")

    for bar in bars:
        signal = None
        dividend = Decimal(0)
        if bar.blocked:
            # Freeze the mark and holding period. Only the pending order can change.
            if pending:
                cancel = strategy.execution and strategy.execution.on_blocked == "cancel"
                status = "cancelled" if cancel else "deferred"
                orders.append(_order(pending, bar.day, Fill(status, bar.blocked, cash, shares)))
                if cancel:
                    pending = None
        else:
            # Only overnight holders receive the modeled ex-date cash payment.
            if bar.dividend:
                dividend = (bar.dividend * shares).quantize(CENT)
                cash += dividend
                dividends += dividend
                cumulative_dividend += bar.dividend

            # Open: only yesterday's intent, current open and known limits may affect the fill.
            if pending:
                fill = execute(side=pending["side"], day=bar.day, bought_on=bought_on,
                               cash=cash, shares=shares, opening=bar.opening, upper=bar.upper,
                               lower=bar.lower, star=symbol.code.startswith("688"), strategy=strategy)
                event = _order(pending, bar.day, fill)
                if fill.status == "filled":
                    if pending["side"] == "buy":
                        entry_cash, bought_on = cash, bar.day
                        fill_price = fill.price
                        # Exclude the ex-date payment on the purchase day.
                        entry_mark = fill_price + cumulative_dividend
                    else:
                        profit = fill.cash_after - entry_cash
                        event["net_profit"] = float(profit)
                        round_trips += 1
                        wins += int(profit > 0)
                        bought_on = None
                        held_days = 0
                    cash, shares = fill.cash_after, fill.shares_after
                    fees += fill.fees
                    slippage += fill.slippage
                orders.append(event)
                pending = None

            # Close: cumulative dividends avoid a mechanical ex-date drop in the signal.
            equity = cash + shares * bar.close
            closes.append(bar.close + cumulative_dividend)
            raw.append(bar.close)
            if shares:
                held_days += 1
                trigger = strategy.risk.trigger(closes[-1] - entry_mark, fill_price) if strategy.risk else None
                if trigger or strategy.exit_signal(closes, held_days):
                    signal = "sell"
                    pending = intent(signal, bar.day, trigger or "exit")
            elif entry(bar):
                signal = "buy"
                pending = intent(signal, bar.day, "entry")

        peak = max(peak, equity)
        decline = (peak - equity) / peak
        drawdown = max(drawdown, decline)
        curve.append({
            "date": bar.day.isoformat(), "blocked": bar.blocked, "signal": signal,
            "cash": float(cash), "shares": shares, "held_days": held_days,
            "dividend": float(dividend), "equity": float(equity), "drawdown_pct": _percent(decline),
        })

    profit = equity - strategy.initial_cash
    rejections = Counter(o["reason"] for o in orders if o["status"] == "rejected")
    return {
        "metrics": {
            "sessions": len(curve), "tradable_days": sum(not bar.blocked for bar in bars),
            "final_cash": float(cash), "final_shares": shares, "final_equity": float(equity),
            "net_profit": float(profit), "return_pct": _percent(profit / strategy.initial_cash),
            "max_drawdown_pct": _percent(drawdown), "total_fees": float(fees),
            "total_slippage": float(slippage), "total_dividends": float(dividends),
            "fills": sum(o["status"] == "filled" for o in orders),
            "rejections": sum(rejections.values()), "rejection_reasons": dict(rejections),
            "deferred_sessions": sum(o["status"] == "deferred" for o in orders),
            **({"cancellations": sum(o["status"] == "cancelled" for o in orders)}
               if strategy.schema_version == 2 else {}),
            "round_trips": round_trips,
            "win_rate_pct": _percent(Decimal(wins) / round_trips) if round_trips else None,
        },
        "pending": pending, "orders": orders, "equity_curve": curve,
    }
