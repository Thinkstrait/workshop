"""How all tasks hang together, and what follows from that.

A task is in two kinds of structure: the tree of parents and subtasks, and the dependencies
"blocks" and "follows". One change can have effects anywhere in it, also in other projects, so
the whole network is read at once (few columns, quick even for ten thousand tasks), worked out
here in memory, and tasks.services writes what came out differently.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from graphlib import CycleError, TopologicalSorter

from custom.models import Status
from projects.models import Project
from projects.workdays import WorkDays, workdays_of_all

from .fields import CALCULATED
from .models import Relation, Task


class Circle(Exception):
    """Tasks that would have to wait for each other. .tasks: their numbers, in this order."""

    def __init__(self, tasks):
        self.tasks = tasks


@dataclass(slots=True)
class Node:
    pk: int
    parent: int | None
    status: int
    closed: bool
    version: int
    project: int
    length: int | None
    start: date | None
    due: date | None
    estimate: Decimal | None
    percent: int
    children: list = field(default_factory=list)
    before: dict = None  # the calculated fields as they are in the database
    workdays: WorkDays = None  # of its project

    @property
    def is_open(self):
        return not self.closed

    @property
    def counts(self):
        return self.status != Status.CANCELLED

    @property
    def finished(self):
        return self.closed and self.status != Status.CANCELLED

    @property
    def first(self):
        """The first day of which something is known, None if there is none."""
        return self.start or self.due

    @property
    def last(self):
        return self.due or self.start

    @property
    def days(self):
        """Its length in working days, as it was when its days were last set."""
        if not (self.start and self.due):
            return 1
        return self.length or max(self.workdays.count(self.start, self.due), 1)

    @property
    def has_moved(self):
        return (self.start, self.due) != (self.before["start"], self.before["due"])

    def begin_on(self, day):
        """Sets its days so that it begins on this working day and keeps its length."""
        if self.start and self.due:
            self.due = self.workdays.last_of(day, self.days)
        elif self.due:
            self.due = day
        if self.start:
            self.start = day

    def shift(self, steps):
        """By so many working days"""
        self.begin_on(self.workdays.shift(self.first, steps))


@dataclass(slots=True)
class Limit:
    """The earliest first day of a task, because it (or a task above it) follows the other one."""

    after: date  # the day after the other one and the gap, which can be a free one
    day: date  # the first working day from then on
    first: int
    gap: int


class Network:
    def __init__(self):
        rows = Task.objects.order_by("pk").values_list(
            "pk",
            "parent_id",
            "status_id",
            "status__closed",
            "version",
            "project_id",
            "length",
            *CALCULATED,
        )
        workdays = workdays_of_all()
        # What is in the archive doesn't move, and nobody has to wait for it any more.
        self.archived = set(Project.objects.exclude(archived_at=None).values_list("pk", flat=True))
        self.nodes = {row[0]: Node(*row) for row in rows}
        for node in self.nodes.values():
            node.before = {name: getattr(node, name) for name in CALCULATED}
            node.workdays = workdays[node.project]
            if node.parent:
                self.nodes[node.parent].children.append(node.pk)
        self.blockers = defaultdict(list)  # task: [those that block it]
        self.follows = defaultdict(list)  # task: [(the one it follows, gap)]
        for kind, first, second, gap in Relation.objects.values_list(
            "kind", "first_id", "second_id", "gap"
        ):
            if kind == Relation.Kind.BLOCKS:
                self.blockers[second].append(first)
            else:
                self.follows[second].append((first, gap))

    def above(self, pk):
        """The tasks above this one, the nearest first."""
        while pk := self.nodes[pk].parent:
            yield self.nodes[pk]

    def below(self, pk):
        """The task itself and all its subtasks, at any depth."""
        waiting = [pk]
        while waiting:
            node = self.nodes[waiting.pop()]
            yield node
            waiting.extend(node.children)

    # Circles

    def open_blockers(self, pk):
        blockers = (self.nodes[blocker] for blocker in self.blockers.get(pk, ()))
        return [node.pk for node in blockers if node.is_open and node.project not in self.archived]

    def check_waiting(self):
        """Nobody waits for themselves to be done: a task waits for its blockers, and for its
        subtasks as well."""
        waits_for = {pk: list(blockers) for pk, blockers in self.blockers.items()}
        for node in self.nodes.values():
            if node.children:
                waits_for.setdefault(node.pk, []).extend(node.children)
        _in_order(waits_for, lambda pk: pk)

    def _events(self):
        """The first and the last day of every connected task, in an order in which each one only
        depends on those before it: a subtask lies between the first and the last day of its
        parent, and what follows begins after the end of the first. Then the first days of all
        other tasks."""
        after = defaultdict(list)
        for pk, node in self.nodes.items():
            if node.parent:
                after[pk, "first"].append((node.parent, "first"))
                after[node.parent, "last"].append((pk, "last"))
            if node.parent or node.children or pk in self.follows:
                after[pk, "last"].append((pk, "first"))
        for pk, firsts in self.follows.items():
            for first, _ in firsts:
                after[pk, "first"].append((first, "last"))
                after[first, "last"].append((first, "first"))
        events = _in_order(after, lambda event: event[0])
        connected = {pk for pk, _ in events}
        return events + [(pk, "first") for pk in self.nodes if pk not in connected]

    def in_order(self):
        """All tasks, each one after those that it follows and after those above it."""
        return [self.nodes[pk] for pk, event in self._events() if event == "first"]

    # Dates, progress, estimate

    def settle(self, plan=None, stay=()):
        """Moves what follows and starts too early, and works out all tasks with subtasks.
        Returns the numbers of the tasks that were moved. Raises Circle, or OverflowError when
        something would be moved behind the last day of the calendar.

        Who begins on a free day only because the free days have changed since isn't moved. That
        is what plan is for: the number of a project whose open tasks are planned again, except
        those in stay."""
        moved = set()
        for pk, event in self._events():
            node = self.nodes[pk]
            if node.project in self.archived:
                continue
            if event == "last":
                if node.children:
                    self._sum_up(node)
                continue
            if node.project == plan:  # then each subtask moves on its own
                if not node.children and node.first and self._plan(node, pk in stay):
                    moved.add(pk)
                continue
            limit, begin = self._limit(pk), self.begin(pk)
            if limit and begin and begin < limit.after:
                # A task with subtasks moves as a whole, with everything in it.
                moved |= self.shift(pk, node.workdays.number(limit.day) - self._number(node, begin))
        return moved

    def _number(self, node, day):
        """The number of the working day on which something that begins then really begins."""
        return node.workdays.number(node.workdays.on_or_after(day))

    def shift(self, pk, steps):
        """Moves the task with all its subtasks by so many working days."""
        parts = [part for part in self.below(pk) if not part.children and part.first]
        for part in parts:
            part.shift(steps)
        return {part.pk for part in parts}

    def shift_by_days(self, pk, days):
        """By days of the calendar: the first day moves by so many and then, if that is a free
        day, to the next working day. The rest comes along by as many working days."""
        node, begin = self.nodes[pk], self.begin(pk)
        steps = self._number(node, begin + timedelta(days=days)) - self._number(node, begin)
        return self.shift(pk, steps) if steps else set()

    def _plan(self, node, stays):
        """Returns whether it was moved. What is closed (or has to stay) only moves when it would
        begin before the end of what it follows, as after any other change."""
        limit = self.earliest(node.pk) if node.counts else self._limit(node.pk)
        too_early = limit is not None and node.first < limit.after
        if (node.closed or stays) and not too_early:
            return False
        before = node.start, node.due
        node.begin_on(limit.day if too_early else node.workdays.on_or_after(node.first))
        return before != (node.start, node.due)

    def begin(self, pk):
        """The first day on which something happens in the task, None if no day is known."""
        waiting, days = [self.nodes[pk]], []
        while waiting:
            node = waiting.pop()
            if node.children:
                children = (self.nodes[child] for child in node.children)
                waiting.extend(child for child in children if child.counts)
            elif node.first:
                days.append(node.first)
        return min(days, default=None)

    def _limit(self, pk):
        """What the task's own dependencies say. A cancelled task doesn't hold up anybody.
        The gap is counted in days of the calendar: plaster also dries on Sundays."""
        limits, workdays = [], self.nodes[pk].workdays
        for first, gap in self.follows.get(pk, ()):
            node = self.nodes[first]
            if node.counts and node.due:
                after = node.due + timedelta(days=gap + 1)
                limits.append(Limit(after, workdays.on_or_after(after), first, gap))
        return max(limits, key=lambda limit: limit.after, default=None)

    def earliest(self, pk):
        """Like _limit, but also with what the tasks above follow."""
        limits = [self._limit(pk), *(self._limit(node.pk) for node in self.above(pk))]
        return max(filter(None, limits), key=lambda limit: limit.after, default=None)

    def _sum_up(self, node):
        children = [self.nodes[child] for child in node.children]
        estimates = [child.estimate for child in children if child.estimate is not None]
        node.estimate = sum(estimates) if estimates else None
        counting = [child for child in children if child.counts]
        node.start = min((child.start for child in counting if child.start), default=None)
        node.due = max((child.due for child in counting if child.due), default=None)
        if node.start and node.due and node.due < node.start:
            # Only possible when days are missing: one subtask ends on the 5th (first day not
            # known), another begins on the 10th (last day not known). Work goes on 5th to 10th.
            node.start, node.due = node.due, node.start
        node.percent = 100 if node.status == Status.DONE else average(counting)

    def changed(self):
        """Yields (node, {field: new value}) for the nodes that came out differently."""
        for node in self.nodes.values():
            new = {name: getattr(node, name) for name in CALCULATED}
            if new != node.before:
                yield (
                    node,
                    {name: new[name] for name in CALCULATED if new[name] != node.before[name]},
                )


def average(tasks):
    """The progress, weighted by the estimated hours; without an estimate it counts as one."""
    if not tasks:
        return 0
    hours = [Decimal(1) if task.estimate is None else task.estimate for task in tasks]
    if not any(hours):  # all of them are estimated with 0 hours
        hours = [Decimal(1)] * len(tasks)
    done = sum(hour * task.percent for hour, task in zip(hours, tasks, strict=True))
    return int((done / sum(hours)).quantize(Decimal(1), ROUND_HALF_UP))


def _in_order(graph, task_of):
    try:
        return list(TopologicalSorter(graph).static_order())
    except CycleError as error:
        tasks = []
        for thing in error.args[1]:
            if not tasks or tasks[-1] != task_of(thing):
                tasks.append(task_of(thing))
        raise Circle(tasks) from None
