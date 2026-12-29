"""How much people have to do, and how much they can do. Works in whole minutes, on what is there
now; nothing of it is kept."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.db.models import Sum
from django.utils import timezone

from absences.days import halves_of
from absences.models import Absence
from hours.amounts import in_minutes, show
from hours.models import Entry, WeekHours
from projects.workdays import WorkDays, weekdays, workdays_of_all
from tasks.models import Task
from workshop.amounts import divide
from workshop.says import say

DAY = timedelta(days=1)


def monday_of(day):
    return day - timedelta(days=day.weekday())


def period_of(task, today):
    """The days on which the task is still to be done: from today on, if it has begun already. If
    its last day has passed, that is today. It has to have both days."""
    return (today, today) if task.due < today else (max(task.start, today), task.due)


def missing_in(task):
    """What a task needs so that it can be planned, as the names of the fields"""
    names = {"start": say("first day"), "due": say("last day"), "estimate": "estimate"}
    return [name for field, name in names.items() if getattr(task, field) is None]


@dataclass
class Share:
    """The hours that are left of a task, spread evenly over the working days of its project from
    the first to the last day. If none of these days is a working day, all is on the first one."""

    task: Task
    minutes: int
    first: date
    last: date
    workdays: WorkDays

    def __post_init__(self):
        self.count = self.workdays.count(self.first, self.last) if self.first < self.last else 0

    def _until(self, day):
        """Rounded sums from the beginning: so the parts are always as much as the whole."""
        if day < self.first:
            return 0
        if day >= self.last or not self.count:
            return self.minutes
        return divide(self.minutes * self.workdays.count(self.first, day), self.count)

    def between(self, first, last):
        """The minutes on these days, both included"""
        return self._until(last) - self._until(first - DAY)


class Work:
    """What people have to do: their open tasks. A task with subtasks has no hours of its own."""

    def __init__(self, people, today=None, without=None):
        """people: a list; without: the number of a task that doesn't count"""
        self.today = today or timezone.localdate()
        self.shares = defaultdict(list)  # {number of the person: [Share]}
        self.unplanned = []  # the tasks that can't be planned
        tasks = (
            Task.objects.listed()
            .open()
            .filter(assignee__in=people, subtasks=None)
            .exclude(pk=without)
        )
        tasks = list(tasks.select_related("project", "assignee").order_by("pk"))
        used = Entry.objects.filter(task__in=tasks).order_by().values_list("task")
        used = dict(used.annotate(Sum("minutes")))
        workdays = workdays_of_all()
        for task in tasks:
            if missing_in(task):
                self.unplanned.append(task)
                continue
            left = in_minutes(task.estimate) - used.get(task.pk, 0)
            if left > 0:
                period = period_of(task, self.today)
                share = Share(task, left, *period, workdays[task.project_id])
                self.shares[task.assignee_id].append(share)

    def parts(self, person, first, last):
        """[(task, minutes)] on these days. person: the number"""
        parts = [(one.task, one.between(first, last)) for one in self.shares[person]]
        return [(task, minutes) for task, minutes in parts if minutes]

    def minutes(self, person, first, last):
        return sum(minutes for _, minutes in self.parts(person, first, last))


class Room:
    """What people can do: a fifth of the weekly hours that are set for the day, for each day from
    Monday to Friday that is no holiday, without the days on which they are away."""

    def __init__(self, people):
        self.workdays = weekdays()
        self.settings, self.absences = defaultdict(list), defaultdict(list)
        for one in WeekHours.objects.filter(user__in=people).order_by("valid_from"):
            self.settings[one.user_id].append((one.valid_from, one.minutes))
        for one in Absence.objects.counting().filter(user__in=people):
            self.absences[one.user_id].append(one)

    def is_known(self, person, day):
        """Whether anybody has entered hours per week that are valid on the day"""
        settings = self.settings.get(person)
        return bool(settings) and settings[0][0] <= day

    def _present(self, person, first, last):
        """In half days"""
        away = sum(halves_of(one, first, last, self.workdays) for one in self.absences[person])
        return 2 * self.workdays.count(first, last) - away

    def tenths(self, person, first, last):
        """In tenths of a minute, because half a fifth of a minute is possible"""
        settings, tenths = self.settings.get(person, []), 0
        for i, (begin, minutes) in enumerate(settings):
            end = settings[i + 1][0] - DAY if i + 1 < len(settings) else last
            begin, end = max(begin, first), min(end, last)
            if begin <= end:
                tenths += minutes * self._present(person, begin, end)
        return tenths

    def is_away(self, person, first, last):
        """The whole time, as far as there is anything to do then"""
        return self.workdays.count(first, last) > 0 and not self._present(person, first, last)


@dataclass
class Cell:
    """A person in a week, or in another period"""

    first: date
    last: date
    planned_minutes: int
    tenths: int
    known: bool  # whether there are hours per week at all; without them nothing is too much
    parts: list = field(default_factory=list)  # [(task, minutes)]

    @property
    def planned(self):
        return show(self.planned_minutes)

    @property
    def possible_minutes(self):
        return divide(self.tenths, 10)

    @property
    def possible(self):
        return show(self.possible_minutes)

    @property
    def free_minutes(self):
        return self.possible_minutes - self.planned_minutes

    @property
    def free(self):
        return show(self.free_minutes)

    @property
    def over(self):
        return self.known and self.planned_minutes * 10 > self.tenths

    @property
    def percent(self):
        """In whole numbers, but 100 only if it is exactly that: more is marked, less isn't."""
        if not self.planned_minutes:
            return "0 %"
        if not self.tenths:
            return "–"
        percent = divide(self.planned_minutes * 1000, self.tenths)
        if percent == 100 and self.planned_minutes * 10 != self.tenths:
            percent += 1 if self.over else -1
        return f"{percent} %"


def cell_of(person, first, last, work, room):
    """person: the number"""
    parts = work.parts(person, first, last)
    minutes = sum(minutes for _, minutes in parts)
    return Cell(
        first, last, minutes, room.tenths(person, first, last), room.is_known(person, last), parts
    )
