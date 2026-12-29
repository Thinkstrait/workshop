"""How long tasks take, and what that means for those that are still open. Finished is what is closed
now and not cancelled: a cancelled task says nothing about how long the work takes."""

from dataclasses import dataclass, field
from datetime import timedelta
from fractions import Fraction

from django.utils import timezone

from tasks.courses import FINISHED, courses_of
from tasks.models import Task

SHARE = 85  # percent
WEEKS = 8
FEW = 3  # the third best and the third worst week


def average(numbers):
    return sum(numbers) / len(numbers) if numbers else None


def median(numbers):
    numbers, half = sorted(numbers), len(numbers) // 2
    if not numbers:
        return None
    return numbers[half] if len(numbers) % 2 else (numbers[half - 1] + numbers[half]) / 2


def within(numbers, percent=SHARE):
    """The smallest of the numbers such that at least so many percent of them aren't larger"""
    return sorted(numbers)[-(-len(numbers) * percent // 100) - 1] if numbers else None


def _in_days(begin, end):
    """Exact, as a fraction"""
    return Fraction(max(end - begin, timedelta(0)) // timedelta(seconds=1), 24 * 60 * 60)


def _text(days):
    """With one decimal; a half goes up"""
    if days is None:
        return ""
    tenths = int(days * 10 + Fraction(1, 2))
    return f"{tenths // 10}.{tenths % 10}"


@dataclass
class TypeRow:
    type: object
    days: list = field(default_factory=list)  # from the creation to the closing
    work: list = field(default_factory=list)  # from the first “in progress” to the closing

    def _texts(self, numbers):
        return [_text(count(numbers)) for count in (average, median, within)]

    @property
    def day_texts(self):
        return zip(("average", "median", "within-85"), self._texts(self.days), strict=True)

    @property
    def work_texts(self):
        names = ("work-average", "work-median", "work-within-85")
        return zip(names, self._texts(self.work), strict=True)


class HowLong:
    def __init__(self, project, types, first=None, last=None):
        """types: those that get a row in any case; first, last: None for no limit"""
        self.rows = {kind.pk: TypeRow(kind) for kind in types}
        self.closings = []  # the day of each, whatever the period
        tasks = Task.objects.filter(project=project).select_related("type").order_by("type", "pk")
        tasks = tasks.only("type", "created_at").in_bulk()
        for number, course in courses_of([project]).items():
            if course.state != FINISHED or number not in tasks:
                continue
            day = timezone.localdate(course.closed_at)
            self.closings.append(day)
            if (first and day < first) or (last and day > last):
                continue
            task = tasks[number]
            row = self.rows.setdefault(task.type_id, TypeRow(task.type))
            row.days.append(_in_days(task.created_at, course.closed_at))
            if course.begun_at:
                row.work.append(_in_days(course.begun_at, course.closed_at))


@dataclass
class Forecast:
    """In weeks, rounded up. None if there would be no end."""

    weeks: list  # how many were closed in each of the last weeks, the present one at the end
    open: int

    def _weeks(self, closed):
        """closed: how many in a week"""
        return -(-self.open // Fraction(closed)) if closed else None

    @property
    def best(self):
        return self._weeks(sorted(self.weeks)[-FEW])

    @property
    def middle(self):
        return self._weeks(Fraction(sum(self.weeks), len(self.weeks)))

    @property
    def worst(self):
        return self._weeks(sorted(self.weeks)[FEW - 1])


def forecast_of(project, closings):
    """closings: the days on which tasks were closed. A week is seven days; the last one ends today."""
    today, weeks = timezone.localdate(), [0] * WEEKS
    for day in closings:
        ago = (today - day).days // 7
        if 0 <= ago < WEEKS:
            weeks[-1 - ago] += 1
    return Forecast(weeks, project.tasks.open().count())
