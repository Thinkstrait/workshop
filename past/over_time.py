"""How many tasks of a project were open, in progress and closed at the end of each day. It comes from
what every task has left behind (tasks.models.Trace), also of those that were deleted or moved to
another project since."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from django.utils import timezone

from custom.models import Status
from tasks.models import Trace


@dataclass
class Day:
    day: date
    open: int  # with those in progress
    in_progress: int
    closed: int


def by_day(project, first, last):
    """[Day] from the first to the last day. The present day, if it is among them, is until now."""
    closed = dict(Status.objects.values_list("pk", "closed"))
    numbers = Trace.objects.filter(project=project).values("number")
    by_date = defaultdict(list)
    for number, place, status, at in Trace.objects.filter(number__in=numbers).values_list(
        "number", "project", "status", "at"
    ):
        by_date[timezone.localdate(at)].append((number, status if place == project.pk else None))
    now, counts, days = {}, Counter(), []

    def pass_over(day):
        for number, status in by_date[day]:
            counts[now.get(number)] -= 1
            now[number] = status
            counts[status] += 1

    for day in sorted(day for day in by_date if day < first):
        pass_over(day)
    for i in range((last - first).days + 1):
        day = first + timedelta(days=i)
        if day in by_date:
            pass_over(day)
        there = {status: count for status, count in counts.items() if status is not None}
        done = sum(count for status, count in there.items() if closed[status])
        in_progress = there.get(Status.IN_PROGRESS, 0)
        days.append(Day(day, sum(there.values()) - done, in_progress, done))
    return days
