"""Provider-shaped responses for online-only workbench tests. No network access."""
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from unittest.mock import patch

from equity_agent_lab import market
from equity_agent_lab.providers import read_json

SAMPLES = Path(__file__).resolve().parent / "fixtures"


def single():
    return {"mode": "single", "source": "online", "symbol": "600001.SH", "start": "2025-01-06", "end": "2025-01-17"}


def experiment():
    return {"source": "online", "benchmark": "000300.SH", "train_end": "2025-01-17", "end": "2025-01-24",
            "extra_bps": 10, "plan": read_json(Path(__file__).resolve().parents[1] / "examples/screen.json", float)}


def portfolio():
    config = experiment()
    del config["extra_bps"]
    return dict(config, mode="portfolio")


@contextmanager
def validation_fixture():
    data = read_json(SAMPLES / "research.json")
    stock = read_json(SAMPLES / "backtest.json")
    index = read_json(SAMPLES / "component-index.json")
    days = {date.fromisoformat(d) for d in data["sessions"]}

    def calendar(start, end):
        return {d for d in days if start <= d <= end}

    def fetch(symbol, start, end, *, sessions=None):
        symbol = market.parse_symbol(symbol).canonical
        raw = stock if symbol == stock["symbol"] else data["histories"][symbol]
        return dict(raw, start=start, end=end, source="tencent",
                    data=[r for r in raw["data"] if start <= r["date"] <= end])

    def benchmark(symbol, start, end, *, sessions=None):
        raw = index if sessions is None else data["benchmark"]
        return dict(raw, source="csindex", data=[r for r in raw["data"] if start <= r["date"] <= end])

    with patch.object(market.common, "urlopen", side_effect=AssertionError("offline tests only")), \
            patch.object(market, "trading_days", side_effect=calendar), \
            patch("equity_agent_lab.research.inputs.trading_days", side_effect=calendar), \
            patch.object(market, "get_history", side_effect=fetch), \
            patch.object(market, "get_benchmark", side_effect=benchmark):
        yield data
