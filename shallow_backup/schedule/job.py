"""What every scheduler can do. The rest of shallow-backup only uses this."""

from datetime import datetime
from pathlib import Path
from typing import NamedTuple, Protocol

# Set in the environment of scheduled backups, to the interval that they were installed with
SCHEDULE_VARIABLE = "SHALLOW_BACKUP_SCHEDULE"


class AutoBackupError(Exception):
    """Automatic backups can't be scheduled or run. Nothing has been changed."""


class Job(NamedTuple):
    interval: str
    command: tuple[str, ...]
    environment: dict[str, str]
    log: Path


class Scheduler(Protocol):
    """Every method raises AutoBackupError if it fails."""

    name: str

    def check(self, job: Job) -> None:
        """Raise an error if the interval can't be translated exactly. Changes nothing."""

    def install(self, job: Job) -> None:
        """Install or replace the schedule. If that fails, the old one is put back."""

    def uninstall(self) -> None:
        """Remove everything that install() made. Does nothing if there isn't anything."""

    def is_installed(self, job: Job | None = None) -> bool:
        """Whether a schedule is active, and is exactly this job, if there is one."""

    def has_leftovers(self) -> bool:
        """Whether there's anything for uninstall() to remove."""

    def installed_interval(self) -> str | None:
        """The interval of the active schedule. It can be different from the config's."""

    def next_run(self) -> datetime | None:
        """When the active schedule runs next. Local time, with the time zone if it's known."""

    def run_now(self) -> None:
        """Run the installed job, and wait until it ends. Doesn't say if it worked."""

    def note(self) -> str | None:
        """What the user should know after installing the schedule."""
