"""What a timeline shows: where each bar, line and link is, in pixels. A day has the same width
everywhere. templates/tasks/timeline.html draws it, static/timeline.js moves the bars."""

from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import groupby

from django.db.models import Q
from django.utils import timezone

from custom.models import Status
from projects.tree import as_tree
from projects.workdays import workdays_of
from workshop.says import in_format, month_text

from .critical import end_of, slack_in
from .fields import days_of
from .models import Relation, Task
from .network import Network, average

ROW = 34  # the height of a row, as in app.css
ZOOMS = {"days": 24, "weeks": 12, "months": 5}  # the width of a day
FEW, SOME = 120, 500  # up to so many days they are chosen from the start
BEFORE, BEHIND = 7, 28  # days that are free around the bars
TODAY = 400  # so far away from the bars (in days) today is still shown
MANY = 4000  # with more days than this (perhaps somebody has typed a wrong year) only the years


@dataclass
class Bar:
    number: int  # of its row, from 0
    first: date
    last: date
    task: Task = None
    project: object = None
    depth: int = 0
    slack: int | None = None
    days: int | None = None
    percent: int = 0
    under: Task = None  # the task above it, if that one has no bar

    x = width = 0

    @property
    def critical(self):
        return self.slack == 0

    @property
    def y(self):
        return self.number * ROW

    @property
    def indent(self):
        return min(self.depth, 6) * 14


@dataclass
class Chart:
    """The days from the left to the right edge"""

    bars: list
    zoom: str = ""
    workdays: object = None
    links: list = field(default_factory=list)

    def __post_init__(self):
        self.now = today = timezone.localdate()
        first = min((bar.first for bar in self.bars), default=today)
        last = max((bar.last for bar in self.bars), default=today)
        self.shows_today = first - today <= timedelta(TODAY) and today - last <= timedelta(TODAY)
        if self.shows_today:
            first, last = min(first, today), max(last, today)
        # Counted in numbers of days: the calendar can end right here.
        self._first = max(first.toordinal() - BEFORE, 1)
        self._first -= (self._first - 1) % 7  # a Monday
        self._last = min(last.toordinal() + BEHIND, date.max.toordinal())
        self.length = self._last - self._first + 1
        if self.length > MANY:
            self.zoom = "months"
        elif self.zoom not in ZOOMS:
            self.zoom = (
                "days" if self.length <= FEW else "weeks" if self.length <= SOME else "months"
            )
        self.day_width = ZOOMS[self.zoom]
        self.width = self.length * self.day_width
        self.height = max(len(self.bars), 1) * ROW
        self.first = date.fromordinal(self._first)
        for bar in self.bars:
            bar.x = self.x(bar.first)
            bar.width = ((bar.last - bar.first).days + 1) * self.day_width

    def x(self, day):
        return (day.toordinal() - self._first) * self.day_width

    @property
    def today(self):
        return self.x(self.now)

    @property
    def zooms(self):
        return list(ZOOMS)

    def _parts(self, key):
        """[(x, width, first day)] of the days that have the same key and follow each other"""
        days = map(date.fromordinal, range(self._first, self._last + 1))
        for _, group in groupby(days, key):
            group = list(group)
            yield self.x(group[0]), len(group) * self.day_width, group[0]

    def upper(self):
        if self.zoom == "months":
            return [
                (x, w, day.year if w > 40 else "") for x, w, day in self._parts(lambda d: d.year)
            ]
        months = self._parts(lambda d: (d.year, d.month))
        return [
            (x, w, month_text(day) if w > 110 else in_format(day, "M") if w > 30 else "")
            for x, w, day in months
        ]

    def lower(self):
        if self.length > MANY:
            return []
        if self.zoom == "months":
            months = self._parts(lambda d: (d.year, d.month))
            return [(x, w, in_format(day, "M") if w > 30 else "") for x, w, day in months]
        if self.zoom == "weeks":
            return [
                (x, w, day.day) for x, w, day in self._parts(lambda d: d.toordinal() - d.weekday())
            ]
        return [(x, w, day.day) for x, w, day in self._parts(date.toordinal)]

    def free(self):
        """[(x, width, name)] A holiday stands for itself, because it has a name."""
        if not self.workdays or self.length > MANY:
            return []
        names = self.workdays.names
        parts = self._parts(lambda d: (self.workdays.works(d), names.get(d, "")))
        return [(x, w, names.get(d, "")) for x, w, d in parts if not self.workdays.works(d)]


@dataclass
class Link:
    kind: str
    first: Task
    second: Task
    path: str = ""  # empty: one of them has no bar here


class Timeline:
    """Of one project"""

    def __init__(self, project, user, zoom=""):
        self.net = Network()
        tasks = list(project.tasks.select_related("status", "assignee", "team"))
        workdays = workdays_of(project)
        slack = slack_in(self.net, project.pk)
        by_number = {task.pk: task for task in tasks}
        self.undated = [task for task in tasks if not (task.start or task.due)]
        # What is still to be done first
        self.undated.sort(key=lambda task: (task.status.closed, task.pk))
        self.end = end_of(self.net, project.pk)
        bars = []
        for depth, task, under in _in_tree(tasks, by_number):
            bars.append(
                Bar(
                    len(bars),
                    task.start or task.due,
                    task.due or task.start,
                    task=task,
                    depth=depth,
                    slack=slack.get(task.pk),
                    days=days_of(task, workdays),
                    percent=task.percent,
                    under=under,
                )
            )
            task.has_subtasks = bool(self.net.nodes[task.pk].children)
        self.chart = Chart(bars, zoom, workdays)
        self.critical = sum(bar.critical for bar in bars)
        self._add_links(project, user, {bar.task.pk: bar for bar in bars})

    def _add_links(self, project, user, bars):
        relations = Relation.objects.filter(Q(first__project=project) | Q(second__project=project))
        relations = list(relations)
        numbers = {pk for relation in relations for pk in (relation.first_id, relation.second_id)}
        tasks = Task.objects.visible_to(user).select_related("project").in_bulk(numbers)
        for relation in relations:
            first, second = tasks.get(relation.first_id), tasks.get(relation.second_id)
            if first and second:
                link = Link(relation.kind, first, second)
                if first.pk in bars and second.pk in bars:
                    follows = relation.kind == Relation.Kind.FOLLOWS
                    link.path = _path(bars[first.pk], bars[second.pk], follows)
                self.chart.links.append(link)
        self.drawn = [link for link in self.chart.links if link.path]
        self.told = [link for link in self.chart.links if not link.path]


def _in_tree(tasks, by_number):
    """Yields (depth, task, the task above if it has no bar) for the tasks with days, subtasks
    under their parents, what begins first at the top."""
    children = {}
    for task in tasks:
        if not (task.start or task.due):
            continue
        parent, task.without_bar = by_number.get(task.parent_id), None
        while parent and not (parent.start or parent.due):
            task.without_bar = task.without_bar or parent
            parent = by_number.get(parent.parent_id)
        children.setdefault(parent and parent.pk, []).append(task)
    for siblings in children.values():
        siblings.sort(key=lambda task: (task.start or task.due, task.pk))
    waiting = [(0, task) for task in reversed(children.get(None, []))]
    while waiting:
        depth, task = waiting.pop()
        yield depth, task, task.without_bar
        waiting += [(depth + 1, sub) for sub in reversed(children.get(task.pk, []))]


def _path(first, second, follows):
    """From the end of the one to the beginning of the other; "blocks" is only about being done,
    so it goes from end to end."""
    x1, y1 = first.x + first.width, first.y + ROW // 2
    y2 = second.y + ROW // 2
    if not follows:
        x2 = second.x + second.width
        far = max(x1, x2) + 12
        return f"M{x1} {y1}H{far}V{y2}H{x2 + 3}"
    x2 = second.x
    if x2 >= x1 + 14:
        return f"M{x1} {y1}H{x1 + 6}V{y2}H{x2 - 3}"
    between = y1 + ROW // 2 * (1 if y2 > y1 else -1)
    return f"M{x1} {y1}H{x1 + 6}V{between}H{x2 - 9}V{y2}H{x2 - 3}"


def over_projects(projects, zoom=""):
    """A chart with a bar for each project that has tasks with days, and the other projects.
    Cancelled tasks count for neither the days nor the progress."""
    projects = list(projects)
    days, tops = {}, {}
    tasks = Task.objects.filter(project__in=projects).exclude(status=Status.CANCELLED)
    for task in tasks.only("project", "parent", "start", "due", "estimate", "percent"):
        days.setdefault(task.project_id, []).extend(d for d in (task.start, task.due) if d)
        if not task.parent_id:
            tops.setdefault(task.project_id, []).append(task)
    bars, without = [], []
    for depth, project in as_tree(projects):
        if found := days.get(project.pk):
            percent = average(tops.get(project.pk, []))
            bar = Bar(
                len(bars), min(found), max(found), project=project, depth=depth, percent=percent
            )
            bars.append(bar)
        else:
            without.append(project)
    return Chart(bars, zoom), without
