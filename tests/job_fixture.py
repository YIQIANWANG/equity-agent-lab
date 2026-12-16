"""Deterministic dated screen for offline service tests."""
from pathlib import Path

from equity_agent_lab.providers import read_json
from equity_agent_lab.research import screen
from equity_agent_lab.storage import research_record


def sample_screen(plan, window_days, day):
    result = screen(plan, read_json(Path("examples/research.json")))
    return research_record(result)
