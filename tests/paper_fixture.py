"""Offline market clock shared by browser and service tests, never installed in production."""
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from equity_agent_lab import market
from equity_agent_lab.market.common import SHANGHAI
from equity_agent_lab.providers import read_json
from equity_agent_lab.workbench import paper


@contextmanager
def paper_fixture():
    original_start, original_end = paper.activate, paper.advance
    history = read_json(Path("tests/fixtures/backtest.json"))
    history["source"] = "tencent"
    days = {date.fromisoformat(row["date"]) for row in history["data"]}
    start = datetime(2025, 1, 6, 8, tzinfo=SHANGHAI)
    end = datetime(2025, 1, 17, 16, tzinfo=SHANGHAI)
    with patch.object(paper, "activate", side_effect=lambda *a, **kwargs: original_start(*a, now=kwargs.get('now', start))), \
         patch.object(paper, "advance", side_effect=lambda *a: original_end(*a, now=end)), \
         patch.object(market, "trading_days", return_value=days), \
         patch.object(market, "get_history", return_value=history):
        yield
