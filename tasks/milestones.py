"""Which milestones somebody sees and can choose, and how far they are. Only for reading;
tasks.services changes them."""

from collections import defaultdict
from dataclasses import dataclass, field

from django.db.models import Q

from custom.models import Status
from projects.access import visible_projects
from projects.tree import around

from .models import Milestone, Task
from .network import average


def usable_in(project):
    """Those that a task of this project can belong to: its own ones, and those of the projects
    around it that are ticked for this."""
    return Milestone.objects.filter(
        Q(project=project) | Q(project__in=around(project), for_inside=True)
    )


def of_projects(projects):
    """The milestones of these projects, and others that a task in them belongs to."""
    used = Task.objects.filter(project__in=projects).exclude(milestone=None).values("milestone")
    return Milestone.objects.filter(Q(project__in=projects) | Q(pk__in=used))


def visible_to(user):
    """Also those of a hidden project, if a task that the person sees belongs to them. Then the
    pages don't say of which project they are."""
    return of_projects(visible_projects(user))


@dataclass
class State:
    """How far a milestone is. Everybody sees the same numbers, also when some of the tasks are in
    projects that are hidden from them."""

    open: int = 0
    closed: int = 0
    percent: int = 0
    too_late: list = field(default_factory=list)  # the open tasks that end after its day


def states_of(milestones):
    """{number of the milestone: State}"""
    states = {milestone.pk: State() for milestone in milestones}
    tasks = Task.objects.filter(milestone__in=states).select_related("status", "milestone")
    parents = dict(Task.objects.exclude(parent=None).values_list("pk", "parent_id"))
    counting = defaultdict(dict)  # for the progress
    for task in tasks.order_by("pk"):
        state = states[task.milestone_id]
        state.open += task.is_open
        state.closed += not task.is_open
        if task.too_late:
            state.too_late.append(task)
        if task.status_id != Status.CANCELLED:
            counting[task.milestone_id][task.pk] = task
    for pk, those in counting.items():
        covered = set()  # tasks with a subtask, at any depth, that counts itself
        for number in those:
            while number := parents.get(number):
                covered.add(number)
        states[pk].percent = average([t for number, t in those.items() if number not in covered])
    return states
