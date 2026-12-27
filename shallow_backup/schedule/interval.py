"""
Reads schedules in crontab syntax. cronsim does the parsing, and anything that versions of cron
don't agree on is an error instead of a guess.
"""

import re
from datetime import datetime
from typing import NamedTuple

from cronsim import CronSim, CronSimError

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
# What only some versions of cron support: steps without a range, like 5/10, and the last or
# nth day, like L, LW, 5L and 5#2
NOT_PORTABLE = re.compile(r"(?:^|[ ,])[^ ,*-]+/|[0-9]L|\bLW?\b|#", re.IGNORECASE)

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

    def next_run(self, after: datetime) -> datetime:
        return next(to_cronsim(self.text, after))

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
        text = to_cronsim(self.text, datetime.now()).explain()
        return text[0].lower() + text[1:]


def to_cronsim(text: str, after: datetime) -> CronSim:
    return CronSim(ALIASES.get(text.lower(), text), after)


def parse_interval(text) -> Interval:
    """Read a schedule in crontab syntax, like `0 9 * * mon-fri` or `@daily`."""
    invalid = AutoBackupError(
        Messages.AUTO_BACKUPS_INVALID_INTERVAL.format(interval=text)
    )
    if not isinstance(text, str) or "\n" in text:
        raise invalid
    text = " ".join(text.split())
    if text.lower() == "@reboot":
        raise AutoBackupError(Messages.REBOOT_NOT_SUPPORTED)
    fields = ALIASES.get(text.lower(), text).split()
    if len(fields) != 5 or NOT_PORTABLE.search(" ".join(fields)):
        raise invalid
    try:
        cron = to_cronsim(text, datetime.now())
    except CronSimError:
        raise invalid from None

    def values(matches: set[int], count: int) -> Values:
        return None if len(matches) == count else tuple(sorted(matches))

    days = values(cron.days, 31)
    weekdays = values({day % 7 for day in cron.weekdays}, 7)
    if "*" not in (fields[2], fields[4]):
        # Some versions of cron need both to match if one of them starts with *, like */2
        if "*" in fields[2] + fields[4]:
            raise AutoBackupError(Messages.AMBIGUOUS_DAYS.format(interval=text))
        # Either one is enough, so one that always matches makes the other one useless
        if days is None or weekdays is None:
            days = weekdays = None
    return Interval(
        minutes=values(cron.minutes, 60),
        hours=values(cron.hours, 24),
        days=days,
        months=values(cron.months, 12),
        weekdays=weekdays,
        text=text,
    )
