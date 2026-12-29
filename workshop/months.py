"""Pages that show a month: which one the address asks for, and its days in weeks"""

import re
from calendar import monthrange
from datetime import date, timedelta

from django.utils import timezone

from .says import later

WEEKDAYS = [
    later(one) for one in "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
]


def first_of(text):
    """The first day of the month that the address asks for, otherwise of the present one."""
    if match := re.fullmatch(r"([0-9]{4})-([0-9]{2})", text or ""):
        try:
            return date(int(match[1]), int(match[2]), 1)
        except ValueError:
            pass
    return timezone.localdate().replace(day=1)


def last_of(first):
    return first.replace(day=monthrange(first.year, first.month)[1])


def days_of(first):
    return [first + timedelta(days=i) for i in range(last_of(first).day)]


def name_of(year, number):
    """Like 2027-05, empty behind the ends of the calendar"""
    year, number = year + (number - 1) // 12, (number - 1) % 12 + 1
    return f"{year:04}-{number:02}" if 1 <= year <= 9999 else ""


def in_weeks(first, cells):
    """cells: one for each day of the month. Those of other months are None."""
    cells = [None] * first.weekday() + cells
    cells += [None] * (-len(cells) % 7)
    return [cells[i : i + 7] for i in range(0, len(cells), 7)]


def around(first):
    """For the template: this month and the ones beside it"""
    return {
        "first": first,
        "month": name_of(first.year, first.month),
        "previous": name_of(first.year, first.month - 1),
        "next": name_of(first.year, first.month + 1),
        "weekdays": WEEKDAYS,
    }
