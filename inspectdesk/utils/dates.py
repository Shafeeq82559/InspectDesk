"""Date and time helpers.

The application never reads the system clock directly. Callers pass `now`
explicitly so behaviour is reproducible in tests.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTH_NAMES = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]


def parse_datetime(value: str | datetime) -> datetime:
    """Parse an ISO datetime string, accepting a trailing Z and a space separator."""
    if isinstance(value, datetime):
        return value.replace(second=0, microsecond=0, tzinfo=None)
    text = value.strip().replace(" ", "T")
    if text.endswith("Z"):
        text = text[:-1]
    parsed = datetime.fromisoformat(text)
    return parsed.replace(second=0, microsecond=0, tzinfo=None)


def parse_date(value: str | date) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(value.strip()[:10])


def is_weekend(day: date) -> bool:
    return day.weekday() >= 5


def next_weekday(day: date) -> date:
    candidate = day + timedelta(days=1)
    while is_weekend(candidate):
        candidate += timedelta(days=1)
    return candidate


def start_of_day(day: date) -> datetime:
    return datetime.combine(day, time.min)


def end_of_day(day: date) -> datetime:
    return datetime.combine(day, time(23, 59))


def add_working_days(day: date, count: int, holidays: set[date] | None = None) -> date:
    holidays = holidays or set()
    current = day
    added = 0
    while added < count:
        current += timedelta(days=1)
        if is_weekend(current) or current in holidays:
            continue
        added += 1
    return current


def months_between(earlier: datetime, later: datetime) -> int:
    months = (later.year - earlier.year) * 12 + (later.month - earlier.month)
    if later.day < earlier.day:
        months -= 1
    return months


def subtract_months(moment: datetime, months: int) -> datetime:
    year = moment.year
    month = moment.month - months
    while month <= 0:
        month += 12
        year -= 1
    day = min(moment.day, _days_in_month(year, month))
    return moment.replace(year=year, month=month, day=day)


def _days_in_month(year: int, month: int) -> int:
    if month == 12:
        return 31
    return (date(year, month + 1, 1) - date(year, month, 1)).days


def overlaps(start_a: datetime, end_a: datetime, start_b: datetime, end_b: datetime) -> bool:
    return start_a < end_b and start_b < end_a


def format_date_long(day: date) -> str:
    """Format as 'Monday 2 March 2026'."""
    return f"{WEEKDAY_NAMES[day.weekday()]} {day.day} {MONTH_NAMES[day.month - 1]} {day.year}"


def format_date_short(day: date) -> str:
    return day.strftime("%d/%m/%Y")


def format_time(moment: datetime) -> str:
    return moment.strftime("%H:%M")


def format_duration(minutes: int) -> str:
    hours, mins = divmod(int(minutes), 60)
    if hours and mins:
        return f"{hours} h {mins} min"
    if hours:
        return f"{hours} h"
    return f"{mins} min"


def hours_until(now: datetime, later: datetime) -> float:
    return (later - now).total_seconds() / 3600


def working_slots(day: date, start_hour: int, end_hour: int, minutes: int) -> list[tuple[datetime, datetime]]:
    """Split a working day into back-to-back slots of `minutes` length."""
    slots = []
    current = datetime.combine(day, time(start_hour))
    end = datetime.combine(day, time(end_hour))
    step = timedelta(minutes=minutes)
    while current + step <= end:
        slots.append((current, current + step))
        current += step
    return slots
