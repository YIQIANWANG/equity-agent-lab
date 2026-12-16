"""Fetch a single-security strategy's required series without caching provider data."""
from . import market


def online_history(strategy, symbol, start, end, **history_options):
    """Return the same input as an offline history, including a required index only."""
    code = market.parse_symbol(symbol).canonical
    # An allowlist published after the entire window cannot apply. The engine
    # checks the actual first session (the requested start may be a holiday).
    strategy.check_universe(code, end)
    history = market.get_history(symbol, start, end, **history_options)
    if not isinstance(history, dict) or history.get("symbol") != code:
        raise ValueError("日线与请求的证券代码不一致")
    if not strategy.market_index:
        return history
    calendar = {"sessions": history_options["sessions"]} if "sessions" in history_options else {}
    benchmark = market.get_benchmark(strategy.market_index, start, end, **calendar)
    return {**history, "benchmark": benchmark}
