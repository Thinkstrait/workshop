"""The days on which a project works: its days of the week, without the holidays of everybody.

The working days are numbered through all years, so lengths and distances are only differences of
numbers. A free day has the number of the last working day before it."""

from bisect import bisect_left
from datetime import date

from workshop.says import say

from .models import Holiday, Project

LAST_DAY = date.max.toordinal()


class WorkDays:
    """days_of_week: like "12345", Monday is 1; holidays: {day: name}"""

    def __init__(self, days_of_week, holidays):
        self.names = holidays
        self._week = [str(number) in days_of_week for number in range(1, 8)]
        self._until = [sum(self._week[:number]) for number in range(8)]
        self._holidays = sorted(d.toordinal() for d in holidays if self._week[d.weekday()])

    def works(self, day):
        return self._week[day.weekday()] and day not in self.names

    def number(self, day):
        """How many working days there are until this day, with it."""
        return self._number(day.toordinal())

    def _number(self, ordinal):
        weeks, rest = divmod(ordinal, 7)  # day 1 of the calendar is a Monday
        passed = weeks * self._until[7] + self._until[rest]
        return passed - bisect_left(self._holidays, ordinal + 1)

    def day(self, number):
        """The working day with this number. OverflowError if the calendar ends before."""
        ordinal = bisect_left(range(LAST_DAY + 1), number, key=self._number)
        if number < 1 or ordinal > LAST_DAY:
            raise OverflowError(say("There is no such day."))
        return date.fromordinal(ordinal)

    def on_or_after(self, day):
        return day if self.works(day) else self.day(self.number(day) + 1)

    def on_or_before(self, day):
        return day if self.works(day) else self.day(self.number(day))

    def count(self, first, last):
        """The working days from the first to the last day, both included."""
        return self.number(last) - self.number(first) + self.works(first)

    def last_of(self, first, days):
        """The last day of so many working days that begin with this one, or with the first
        working day after it."""
        return self.day(self.number(self.on_or_after(first)) + max(days, 1) - 1)

    def shift(self, day, steps):
        """So many working days later; first a free day becomes the next working day."""
        return self.day(self.number(self.on_or_after(day)) + steps)


def _holidays():
    return dict(Holiday.objects.values_list("day", "name"))


def workdays_of(project):
    return WorkDays(project.works_on, _holidays())


def weekdays():
    """Those on which people are due to work, whatever a project does: Monday to Friday"""
    return WorkDays("12345", _holidays())


def workdays_of_all():
    """{number of the project: WorkDays}"""
    holidays, kinds = _holidays(), {}
    found = {}
    for pk, days in Project.objects.values_list("pk", "works_on"):
        if days not in kinds:
            kinds[days] = WorkDays(days, holidays)
        found[pk] = kinds[days]
    return found
