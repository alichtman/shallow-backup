"""
Reads intervals in crontab syntax. Schedulers translate them from here, so anything that's
ambiguous is an error instead of a guess.
"""

import re
from datetime import datetime, time, timedelta
from typing import NamedTuple

from ..messages import Messages
from .job import AutoBackupError

ALIASES = {
    "@hourly": "0 * * * *",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@weekly": "0 0 * * 0",
    "@monthly": "0 0 1 * *",
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
}
MONTHS = [
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
]
WEEKDAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]
PART = re.compile(r"(?:(\*)|([0-9]+|[a-z]{3})(?:-([0-9]+|[a-z]{3}))?)(?:/([0-9]+))?")
# February 29 can be 8 years away, because 2100 isn't a leap year
MAX_DAYS_AHEAD = 366 * 8 + 1

Values = tuple[int, ...] | None


class Interval(NamedTuple):
    """
    When to run. None means any value. If there are both days and weekdays, it runs when
    either one matches.
    """

    minutes: Values
    hours: Values
    days: Values
    months: Values
    weekdays: Values  # 0 is Sunday
    text: str

    def runs_on(self, date: datetime) -> bool:
        if self.months is not None and date.month not in self.months:
            return False
        if self.days is None and self.weekdays is None:
            return True
        return date.day in (self.days or ()) or date.isoweekday() % 7 in (
            self.weekdays or ()
        )

    def next_run(self, after: datetime) -> datetime | None:
        """The first run after a local time. None if there isn't any, like on February 30."""
        for days in range(MAX_DAYS_AHEAD):
            date = after + timedelta(days=days)
            if not self.runs_on(date):
                continue
            for hour in self.hours if self.hours is not None else range(24):
                for minute in self.minutes if self.minutes is not None else range(60):
                    run = datetime.combine(date.date(), time(hour, minute))
                    if run > after:
                        return run
        return None

    def daily_time(self) -> str | None:
        """Like 9:00, if it runs once every day."""
        if (self.days, self.months, self.weekdays) != (None, None, None):
            return None
        if self.hours is None or self.minutes is None:
            return None
        if len(self.hours) != 1 or len(self.minutes) != 1:
            return None
        return f"{self.hours[0]}:{self.minutes[0]:02}"

    def is_hourly(self) -> bool:
        return self[:5] == ((0,), None, None, None, None)

    def describe(self) -> str:
        if self.is_hourly():
            return Messages.EVERY_HOUR
        if daily_time := self.daily_time():
            return Messages.EVERY_DAY.format(time=daily_time)
        return Messages.CUSTOM_INTERVAL.format(interval=self.text)


def parse_field(field: str, low: int, high: int, names: list[str]) -> tuple[int, ...]:
    """
    The values that a field matches.
    :param names: Of the values, starting from the lowest one
    :raises ValueError: If it's invalid.
    """

    def number(text: str) -> int:
        value = int(text) if text.isdigit() else low + names.index(text)
        if not low <= value <= high:
            raise ValueError
        return value

    values = set()
    for part in field.split(","):
        match = PART.fullmatch(part)
        if not match:
            raise ValueError
        star, first, last, step = match.groups()
        # Versions of cron don't agree on what 5/10 is
        if step is not None and (int(step) == 0 or not (star or last)):
            raise ValueError
        start = low if star else number(first)
        end = high if star else number(last or first)
        if start > end:
            raise ValueError
        values.update(range(start, end + 1, int(step or 1)))
    return tuple(sorted(values))


def parse_interval(text) -> Interval:
    """Read an interval in crontab syntax, like `0 9 * * mon-fri` or `@daily`."""
    invalid = AutoBackupError(
        Messages.AUTO_BACKUPS_INVALID_INTERVAL.format(interval=text)
    )
    if not isinstance(text, str) or "\n" in text:
        raise invalid
    text = " ".join(text.split())
    if text.lower() == "@reboot":
        raise AutoBackupError(Messages.REBOOT_NOT_SUPPORTED)
    fields = ALIASES.get(text.lower(), text).lower().split()
    if len(fields) != 5:
        raise invalid
    try:
        minutes = parse_field(fields[0], 0, 59, [])
        hours = parse_field(fields[1], 0, 23, [])
        days = parse_field(fields[2], 1, 31, [])
        months = parse_field(fields[3], 1, 12, MONTHS)
        weekdays = {day % 7 for day in parse_field(fields[4], 0, 7, WEEKDAYS)}
    except ValueError:
        raise invalid from None

    any_day, any_weekday = fields[2] == "*", fields[4] == "*"
    if not (any_day or any_weekday):
        # Some versions of cron need both to match if one of them starts with *, like */2
        if "*" in fields[2] + fields[4]:
            raise AutoBackupError(Messages.AMBIGUOUS_DAYS.format(interval=text))
        # Either one is enough, so one that always matches makes the other one useless
        any_day = any_weekday = len(days) == 31 or len(weekdays) == 7
    interval = Interval(
        minutes=None if len(minutes) == 60 else minutes,
        hours=None if len(hours) == 24 else hours,
        days=None if any_day or len(days) == 31 else days,
        months=None if len(months) == 12 else months,
        weekdays=None if any_weekday or len(weekdays) == 7 else tuple(sorted(weekdays)),
        text=text,
    )
    if interval.next_run(datetime.now()) is None:
        raise AutoBackupError(Messages.INTERVAL_NEVER_RUNS.format(interval=text))
    return interval
