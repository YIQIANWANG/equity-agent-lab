"""Repeat research on demand, optionally schedule it, and review past records."""

from pathlib import Path

from . import launchd
from .history import compare_records, list_records, read_record
from .runner import load_job, run_job

__all__ = ["compare_records", "list_records", "read_record", "run_job", "schedule"]


def schedule(action, job, *, at=None, weekday=None, save=False):
    job = Path(job)
    if action in ("preview", "enable"):
        load_job(job)
    return launchd.schedule(action, job, at=at, weekday=weekday, save=save)
