"""Bank holidays for England and Wales.

Computes the standard bank holidays for a year, including Easter and the
substitute days when a fixed holiday falls at a weekend. One-off holidays
(e.g. a royal event) must be added through Settings.public_holidays.
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache


def easter_sunday(year: int) -> date:
    """Anonymous Gregorian algorithm (Meeus/Jones/Butcher)."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7  # noqa: E741 - name from the published algorithm
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def first_weekday(year: int, month: int, weekday: int) -> date:
    day = date(year, month, 1)
    while day.weekday() != weekday:
        day += timedelta(days=1)
    return day


def last_weekday(year: int, month: int, weekday: int) -> date:
    day = date(year, month + 1, 1) - timedelta(days=1) if month < 12 else date(year, 12, 31)
    while day.weekday() != weekday:
        day -= timedelta(days=1)
    return day


def _substitute(day: date, taken: set[date]) -> date:
    while day.weekday() >= 5 or day in taken:
        day += timedelta(days=1)
    return day


@lru_cache(maxsize=32)
def england_and_wales(year: int) -> dict[date, str]:
    holidays: dict[date, str] = {}
    holidays[_substitute(date(year, 1, 1), set())] = "New Year's Day"
    easter = easter_sunday(year)
    holidays[easter - timedelta(days=2)] = "Good Friday"
    holidays[easter + timedelta(days=1)] = "Easter Monday"
    holidays[first_weekday(year, 5, 0)] = "Early May bank holiday"
    holidays[last_weekday(year, 5, 0)] = "Spring bank holiday"
    holidays[last_weekday(year, 8, 0)] = "Summer bank holiday"
    christmas = _substitute(date(year, 12, 25), set(holidays))
    holidays[christmas] = "Christmas Day"
    boxing = _substitute(date(year, 12, 26), set(holidays))
    holidays[boxing] = "Boxing Day"
    return dict(sorted(holidays.items()))


def is_bank_holiday(day: date) -> bool:
    return day in england_and_wales(day.year)


def holiday_name(day: date) -> str | None:
    return england_and_wales(day.year).get(day)


def holidays_between(start: date, end: date) -> list[tuple[date, str]]:
    found = []
    for year in range(start.year, end.year + 1):
        for day, name in england_and_wales(year).items():
            if start <= day <= end:
                found.append((day, name))
    return found
