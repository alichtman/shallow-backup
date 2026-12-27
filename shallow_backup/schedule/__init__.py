"""Runs --auto-backup on a schedule, with the scheduler of the operating system."""

import platform

from ..messages import Messages
from .interval import Interval, parse_interval
from .job import SCHEDULE_VARIABLE, AutoBackupError, Job, Scheduler
from .launchd import LaunchdScheduler

__all__ = [
    "SCHEDULE_VARIABLE",
    "AutoBackupError",
    "Interval",
    "Job",
    "Scheduler",
    "get_scheduler",
    "parse_interval",
]


def get_scheduler() -> Scheduler:
    """The scheduler for this computer."""
    if platform.system() == "Darwin":
        return LaunchdScheduler()
    raise AutoBackupError(Messages.SCHEDULER_NOT_SUPPORTED)
