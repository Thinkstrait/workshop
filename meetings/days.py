"""On which days the meetings of a series are."""

from calendar import monthrange
from datetime import date, timedelta

from .models import Repeat


def _month(day):
    """The months numbered through all years"""
    return day.year * 12 + day.month - 1


def _same_weekday(like, month):
    """The day in this month that is there what the given day is in its month, like the second
    Monday. Not every month has a fifth one: then it is the last."""
    first = date(month // 12, month % 12 + 1, 1)
    found = 1 + (like.weekday() - first.weekday()) % 7 + (like.day - 1) // 7 * 7
    return first.replace(
        day=found if found <= monthrange(first.year, first.month)[1] else found - 7
    )


def days_of_series(first, repeat, until):
    """All of them, also those that are holidays"""
    if repeat == Repeat.NONE:
        return [first]
    found, number, day = [], 0, first
    while day <= until:
        found.append(day)
        number += 1
        if repeat == Repeat.MONTH:
            day = _same_weekday(first, _month(first) + number)
        else:
            day = first + timedelta(weeks=number * (2 if repeat == Repeat.TWO_WEEKS else 1))
    return found


def moved(slot, repeat, old, new):
    """The date of a later meeting, when an earlier one of its series is moved from the old to the
    new day. After that all are on the weekday of the new day."""
    if repeat == Repeat.MONTH:
        return _same_weekday(new, _month(slot) + _month(new) - _month(old))
    return slot + (new - old)
