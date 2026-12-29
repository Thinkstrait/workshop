"""What comes out of the stretches: sums of points, the average, how much was open on which day.
Only for reading; tasks.services starts and finishes them."""

from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, time, timedelta
from fractions import Fraction

from django.db.models import Sum
from django.utils import timezone

from workshop.says import say

from .models import Planning, Stay, Stretch

LAST = 3  # so many finished stretches count for the average


def running_in(project):
    return project.stretches.filter(started_at__isnull=False, finished_at=None).first()


def average_of(project):
    """The points that were finished in one of the last stretches, on average; None if there
    is no finished one yet."""
    done = Stretch.objects.filter(project=project, finished_at__isnull=False)
    points = list(done.order_by("-finished_at", "-pk").values_list("finished", flat=True)[:LAST])
    return Fraction(sum(points), len(points)) if points else None


def as_average(number):
    return "–" if number is None else f"{float(number):.1f}"


def points_in(stretch):
    return stretch.tasks.aggregate(sum=Sum("points"))["sum"] or 0


def too_much(stretch):
    """A sentence if more is planned for this stretch than the average, otherwise nothing."""
    if not stretch or not stretch.is_planned:
        return ""
    points, average = points_in(stretch), average_of(stretch.project)
    if average is None or points <= average:
        return ""
    return say(
        "“{stretch}” now has {points} points. That is more than the average of the last stretches, {average}.",
        stretch=stretch,
        points=points,
        average=as_average(average),
    )


class Past:
    """What tasks were like at a moment."""

    def __init__(self, stretch, tasks):
        self.stretch = stretch
        self.plannings, self.stays = defaultdict(list), defaultdict(list)
        for row in Planning.objects.filter(task__in=tasks):
            self.plannings[row.task_id].append((row.begin, row.stretch_id, row.points))
        stays = Stay.objects.filter(task__in=tasks).order_by("pk")
        for task, begin, closed in stays.values_list("task", "begin", "status__closed"):
            self.stays[task].append((begin, closed))

    def points(self, task, moment):
        """Those that the task brought into the stretch, 0 if it wasn't in it."""
        found = _at(self.plannings[task], moment)
        return (found[2] or 0) if found and found[1] == self.stretch.pk else 0

    def was_open(self, task, moment):
        found = _at(self.stays[task], moment)
        return bool(found) and not found[1]


def _at(rows, moment):
    place = bisect_right(rows, moment, key=lambda row: row[0])
    return rows[place - 1] if place else None


def added_points(stretch, tasks):
    """What the tasks that are in the stretch now have brought since it was started: all points
    of a task that came later, and what others have got more. Taking out isn't counted against."""
    past = Past(stretch, [task.pk for task in tasks])
    return sum(
        max((task.points or 0) - past.points(task.pk, stretch.started_at), 0) for task in tasks
    )


def open_points_by_day(stretch):
    """[(day, points still open at its end)] from the first day until today; today: until now.
    Before the stretch was started nothing could be finished in it, so for these days it is
    what was open when it started."""
    tasks = set(Planning.objects.filter(stretch=stretch).values_list("task", flat=True))
    past, now = Past(stretch, tasks), timezone.now()
    days = []
    for i in range((timezone.localdate(now) - stretch.first).days + 1):
        day = stretch.first + timedelta(days=i)
        midnight = timezone.make_aware(datetime.combine(day + timedelta(days=1), time.min))
        moment = max(midnight - timedelta(microseconds=1), stretch.started_at)
        moment = min(moment, now)
        points = sum(past.points(t, moment) for t in tasks if past.was_open(t, moment))
        days.append((day, points))
    return days
