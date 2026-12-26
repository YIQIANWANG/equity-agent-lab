"""Exercise the live screen path with offline provider doubles."""
from validation_fixture import validation_fixture

from equity_agent_lab.research import screen
from equity_agent_lab.storage import research_record


def sample_screen(plan, window_days, day):
    with validation_fixture():
        return research_record(screen(plan))
