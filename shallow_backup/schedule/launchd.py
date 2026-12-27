"""
Schedules backups on macOS, with a LaunchAgent. If the computer was asleep, launchd runs a
missed job once when it wakes up.
"""

import itertools
import os
import plistlib
import re
import subprocess
import time
from datetime import datetime
from math import prod
from pathlib import Path

from ..messages import Messages
from .interval import Interval, parse_interval
from .job import SCHEDULE_VARIABLE, AutoBackupError, Job

LABEL = "com.github.alichtman.shallow-backup"
# launchd needs an entry for each combination, like every minute of every hour. It loads this
# many without any delay.
MAX_ENTRIES = 1000
UNLOAD_TIMEOUT_SECONDS = 10


def calendar_entries(interval: Interval) -> list[dict[str, int]]:
    """
    Translate an interval to StartCalendarInterval. A key that's left out matches anything.
    Days and weekdays get separate entries, because an entry with both of them only runs on
    the weekday, although man launchd.plist says that either one is enough (macOS 26).
    """
    times = {
        "Month": interval.months,
        "Hour": interval.hours,
        "Minute": interval.minutes,
    }
    times = {key: values for key, values in times.items() if values is not None}
    dates = [
        *({"Day": day} for day in interval.days or ()),
        *({"Weekday": weekday} for weekday in interval.weekdays or ()),
    ] or [{}]
    count = len(dates) * prod(len(values) for values in times.values())
    if count > MAX_ENTRIES:
        raise AutoBackupError(
            Messages.TOO_MANY_ENTRIES.format(
                interval=interval.text, count=count, limit=MAX_ENTRIES
            )
        )
    return [
        {**date, **dict(zip(times, values, strict=True))}
        for date in dates
        for values in itertools.product(*times.values())
    ]


def job_plist(job: Job) -> dict:
    log = str(job.log)
    return {
        "Label": LABEL,
        "ProgramArguments": list(job.command),
        "EnvironmentVariables": {**job.environment, SCHEDULE_VARIABLE: job.interval},
        "StartCalendarInterval": calendar_entries(parse_interval(job.interval)),
        # launchd appends to it, so it can be trimmed while it's open
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }


def is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


class LaunchdScheduler:
    name = "launchd"

    def __init__(self):
        self.plist = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        self.domain = f"gui/{os.getuid()}"
        self.target = f"{self.domain}/{LABEL}"

    def launchctl(self, *args: str) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                ["launchctl", *args],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
            )
        except OSError as err:
            raise self.error(err) from err

    def error(self, reason) -> AutoBackupError:
        return AutoBackupError(
            Messages.SCHEDULER_FAILED.format(scheduler=self.name, error=reason)
        )

    def is_loaded(self) -> bool:
        # Only the exit code, because the output isn't meant to be parsed
        return self.launchctl("print", self.target).returncode == 0

    def read_plist(self) -> dict | None:
        try:
            plist = plistlib.loads(self.plist.read_bytes())
        except (OSError, ValueError, plistlib.InvalidFileException):
            return None
        return plist if isinstance(plist, dict) else None

    def load(self) -> None:
        result = self.launchctl("bootstrap", self.domain, str(self.plist))
        if result.returncode != 0 or not self.is_loaded():
            raise self.error((result.stderr or result.stdout).strip())

    def unload(self) -> None:
        if not self.is_loaded():
            return
        result = self.launchctl("bootout", self.target)
        # It can take a moment, and loading it again fails until then
        deadline = time.monotonic() + UNLOAD_TIMEOUT_SECONDS
        while self.is_loaded():
            if time.monotonic() > deadline:
                raise self.error((result.stderr or result.stdout).strip())
            time.sleep(0.1)

    def write_plist(self, contents: bytes) -> None:
        new = self.plist.with_suffix(".new")
        try:
            self.plist.parent.mkdir(parents=True, exist_ok=True)
            new.write_bytes(contents)
            new.replace(self.plist)
        except OSError as err:
            raise self.error(err) from err

    # The interface in job.py

    def check(self, job: Job) -> None:
        try:
            plistlib.dumps(job_plist(job))
        except ValueError as err:  # Control characters in a path
            raise self.error(err) from err

    def install(self, job: Job) -> None:
        self.check(job)
        contents = plistlib.dumps(job_plist(job))
        old = self.plist.read_bytes() if self.plist.exists() else None
        was_loaded = self.is_loaded()
        try:
            # launchd doesn't create the directory
            job.log.parent.mkdir(parents=True, exist_ok=True)
            self.unload()
            self.write_plist(contents)
            self.load()
        except BaseException as err:
            if old is None:
                self.uninstall()
            else:
                self.unload()
                self.write_plist(old)
                if was_loaded:
                    self.load()
            if isinstance(err, OSError):
                raise self.error(err) from err
            raise

    def uninstall(self) -> None:
        self.unload()
        try:
            self.plist.unlink(missing_ok=True)
        except OSError as err:
            raise self.error(err) from err

    def is_installed(self, job: Job | None = None) -> bool:
        plist = self.read_plist()
        if plist is None or (job and plist != job_plist(job)):
            return False
        return self.is_loaded()

    def has_leftovers(self) -> bool:
        # A file that isn't loaded would be at the next login
        return self.plist.exists() or self.is_loaded()

    def installed_interval(self) -> str | None:
        if not self.is_installed():
            return None
        return self.read_plist().get("EnvironmentVariables", {}).get(SCHEDULE_VARIABLE)

    def next_run(self) -> datetime | None:
        """Calculated, because launchd can't say it."""
        interval = self.installed_interval()
        return parse_interval(interval).next_run(datetime.now()) if interval else None

    def run_now(self) -> None:
        result = self.launchctl("kickstart", "-p", self.target)
        pid = re.search(r"[0-9]+", result.stdout)
        if result.returncode != 0 or not pid:
            raise self.error((result.stderr or result.stdout).strip())
        while is_running(int(pid.group())):
            time.sleep(0.2)

    def note(self) -> str | None:
        return None
