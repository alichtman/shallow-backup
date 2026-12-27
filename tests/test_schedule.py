import itertools
from datetime import datetime, timedelta

import pytest

from shallow_backup.schedule import AutoBackupError, parse_interval
from shallow_backup.schedule.launchd import MAX_ENTRIES, calendar_entries


@pytest.mark.parametrize(
    ("text", "entries"),
    [
        ("0 9 * * *", [{"Hour": 9, "Minute": 0}]),
        ("* * * * *", [{}]),
        ("*/1 0-23 1-31 1-12 0-7", [{}]),
        ("@hourly", [{"Minute": 0}]),
        ("@daily", [{"Hour": 0, "Minute": 0}]),
        ("@Midnight", [{"Hour": 0, "Minute": 0}]),
        ("@weekly", [{"Weekday": 0, "Hour": 0, "Minute": 0}]),
        ("@monthly", [{"Day": 1, "Hour": 0, "Minute": 0}]),
        ("@yearly", [{"Day": 1, "Month": 1, "Hour": 0, "Minute": 0}]),
        ("*/20 * * * *", [{"Minute": 0}, {"Minute": 20}, {"Minute": 40}]),
        ("5-30/10,7 * * * *", [{"Minute": m} for m in (5, 7, 15, 25)]),
        (
            "0 9 * * MON-wed",
            [{"Weekday": d, "Hour": 9, "Minute": 0} for d in (1, 2, 3)],
        ),
        ("0 9 * * 7", [{"Weekday": 0, "Hour": 9, "Minute": 0}]),
        ("0 9 * * 5-7", [{"Weekday": d, "Hour": 9, "Minute": 0} for d in (0, 5, 6)]),
        ("0 9 */15 * *", [{"Day": d, "Hour": 9, "Minute": 0} for d in (1, 16, 31)]),
        (
            "0 9 * jan,Dec *",
            [{"Month": m, "Hour": 9, "Minute": 0} for m in (1, 12)],
        ),
        # Either one. An entry with both would need both, whatever man launchd.plist says.
        (
            "0 9 1,15 * mon",
            [
                {"Day": 1, "Hour": 9, "Minute": 0},
                {"Day": 15, "Hour": 9, "Minute": 0},
                {"Weekday": 1, "Hour": 9, "Minute": 0},
            ],
        ),
        # Every day matches one of them
        ("0 9 1-31 * mon", [{"Hour": 9, "Minute": 0}]),
        ("0 9 13 * 0-6", [{"Hour": 9, "Minute": 0}]),
    ],
)
def test_calendar_entries(text, entries):
    assert calendar_entries(parse_interval(text)) == entries


@pytest.mark.parametrize(
    "text",
    [
        *("", "daily", "0 9 * *", "0 9 * * * rm", "0 9 * * *\n0 9 * * * rm", None, 5),
        *("60 * * * *", "0 24 * * *", "0 9 0 * *", "0 9 32 * *", "0 9 * 13 *"),
        *("0 9 * 0 *", "0 9 * * 8", "-1 * * * *", "0 9 * * fri-mon", "9-5 * * * *"),
        *("*/0 * * * *", "5/10 * * * *", "1,,2 * * * *", "1- * * * *", "*/ * * * *"),
        *("0 9 L * *", "0 9 * * 1#2", "0 9 ? * *", "0~30 * * * *", "0 9 * * monday"),
        *("0 mon * * *", "0 9 * mon *", "٣ * * * *", "@every_minute", "@"),
        *("0 9 30 2 *", "0 9 31 4,6 *", "0 9 LW * *", "0 9 * * 5L", "0 0 9 * * *"),
    ],
)
def test_invalid_intervals(text):
    with pytest.raises(AutoBackupError, match="isn't valid"):
        parse_interval(text)


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("@reboot", "@reboot"),
        ("0 9 */2 * mon", "don't agree"),
        ("0 9 1 * */2", "don't agree"),
    ],
)
def test_intervals_that_are_not_supported(text, error):
    with pytest.raises(AutoBackupError, match=error):
        parse_interval(text)


def test_limit_of_launchd_entries():
    assert len(calendar_entries(parse_interval("*/5 * * * *"))) == 12
    assert len(calendar_entries(parse_interval("*/5 9-17 * * 1-5"))) == 540
    # 50 minutes * 20 hours
    assert len(calendar_entries(parse_interval("0-49 0-19 * * *"))) == MAX_ENTRIES
    with pytest.raises(AutoBackupError, match="1020 entries"):
        calendar_entries(parse_interval("0-50 0-19 * * *"))


@pytest.mark.parametrize(
    ("text", "after", "expected"),
    [
        ("0 9 * * *", "2026-12-26 08:59", "2026-12-26 09:00"),
        ("0 9 * * *", "2026-12-26 09:00", "2026-12-27 09:00"),
        ("* * * * *", "2026-12-31 23:59", "2027-01-01 00:00"),
        ("0 9 * * sun", "2026-12-26 10:00", "2026-12-27 09:00"),
        # 2026-12-26 is a Saturday
        ("0 9 28 * sun", "2026-12-26 10:00", "2026-12-27 09:00"),
        ("0 9 28 * sun", "2026-12-27 10:00", "2026-12-28 09:00"),
        ("0 9 29 2 *", "2096-03-01 00:00", "2104-02-29 09:00"),
    ],
)
def test_next_run(text, after, expected):
    after, expected = datetime.fromisoformat(after), datetime.fromisoformat(expected)
    assert parse_interval(text).next_run(after) == expected


@pytest.mark.parametrize(
    "text",
    ["*/25 7,19 * * *", "30 6 1,31 * tue", "0 0 13 * fri", "15 */8 2-4 1-6/2 *"],
)
def test_entries_and_next_run_agree(text):
    """The entries match exactly when next_run() says, for half a year."""
    interval = parse_interval(text)
    keys = ("Month", "Day", "Weekday", "Hour", "Minute")
    entries = {tuple(e.get(key) for key in keys) for e in calendar_entries(interval)}
    now = datetime(2026, 12, 26)
    expected = interval.next_run(now - timedelta(minutes=1))
    for _ in range(180 * 24 * 12):
        values = (now.month, now.day, now.isoweekday() % 7, now.hour, now.minute)
        options = itertools.product(*((value, None) for value in values))
        assert any(option in entries for option in options) == (now == expected), now
        if now == expected:
            expected = interval.next_run(now)
        now += timedelta(minutes=5)


@pytest.mark.parametrize(
    ("text", "description"),
    [
        ("0 * * * *", "at the start of every hour"),
        ("5 21 * * *", "at 21:05 every day"),
        ("@daily", "at 00:00 every day"),
        ("0 9 * * mon", "at 09:00 on Monday"),
        ("0 9,12 * * *", "at 09:00 and 12:00 every day"),
    ],
)
def test_describe(text, description):
    assert parse_interval(text).describe() == description
