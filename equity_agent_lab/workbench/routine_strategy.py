"""Scheduled, independent daily replays. Never update simulated account balances."""
import asyncio
from datetime import time, timedelta

from ..backtest import parse_strategy, run_backtest
from ..market import SHANGHAI, trading_days
from ..strategy_inputs import online_history
from .strategies import strategy


def validate(store, strategy_id):
    return strategy(store, strategy_id)


async def run(store, symbols, strategy_id, now):
    spec = validate(store, strategy_id)
    spec.pop("id")
    parsed = parse_strategy(spec)
    local = now.astimezone(SHANGHAI)
    end = local.date() - timedelta(days=int(local.time() < time(15, 30)))
    start = end - timedelta(days=89)
    sessions = await asyncio.to_thread(trading_days, start, end)
    if not symbols or not sessions:
        raise ValueError("缺少标的或交易日")
    results = []
    for symbol in symbols:
        history = await asyncio.to_thread(online_history, parsed, symbol, start.isoformat(), end.isoformat(),
                                          sessions=sessions)
        result = run_backtest(parsed, history)
        as_of = result["equity_curve"][-1]["date"]
        if as_of != max(sessions).isoformat() or result["symbol"] != symbol:
            raise ValueError("策略数据未覆盖最新已收盘日或标的不一致")
        metrics = result["metrics"]
        results.append({"symbol": symbol, "return_pct": metrics["return_pct"], "fills": metrics["fills"],
                        "rejections": metrics["rejection_reasons"], "as_of": as_of})
    lines = []
    for r in results:
        causes = r["rejections"]
        note = f"成交 {r['fills']} 笔，拒单 {sum(causes.values())} 笔"
        if "insufficient_cash" in causes:
            note += f"，其中资金不足 {causes['insufficient_cash']} 笔"
        lines.append(f"{r['symbol']} {r['return_pct']:+.2f}%（{note}）")
    return {"summary": (f"{spec['name']} v{spec['version']} · 最近 90 自然日逐股回测，截至 {as_of} · "
                         + "，".join(lines)), "results": results}
