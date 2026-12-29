"""What the system knows of a project at this moment: for a status report, and for the page of the
board. Everything is about the project itself, without those inside it."""

from collections import defaultdict
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from custom.models import Status
from hours.models import Entry
from money.budget import Overview
from tasks.milestones import states_of
from tasks.models import Milestone, Task
from tasks.network import average

from .models import Colour

NEARLY = 90  # percent of the budget


def progress_of(projects):
    """{number of the project: percent}, worked out like that of a task with subtasks, from the tasks
    at the top. Where there are none it is 0."""
    tops = defaultdict(list)
    tasks = Task.objects.filter(project__in=projects, parent=None).exclude(status=Status.CANCELLED)
    for task in tasks.only("project", "estimate", "percent"):
        tops[task.project_id].append(task)
    return {project.pk: average(tops[project.pk]) for project in projects}


def next_milestones(projects):
    """{number of the project: the first of its open milestones}, also when its day is over"""
    found = {}
    for milestone in Milestone.objects.filter(project__in=projects, closed_at=None):
        found.setdefault(milestone.project_id, milestone)
    return found


def _suggested_time(milestones, late_tasks):
    if any(milestone.late for milestone in milestones):
        return Colour.RED
    states = states_of(milestones)
    if late_tasks or any(state.too_late for state in states.values()):
        return Colour.YELLOW
    return Colour.GREEN


def _suggested_money(budget, forecast):
    """Both in cents"""
    if budget and forecast > budget:
        return Colour.RED
    if budget and forecast * 100 >= budget * NEARLY:
        return Colour.YELLOW
    return Colour.GREEN


def figures_of(project):
    """{name of a field of the report: value}"""
    tasks, now = project.tasks.all(), timezone.now()
    late = tasks.open().filter(due__lt=timezone.localdate(now)).count()
    finished = tasks.filter(status__closed=True).exclude(status=Status.CANCELLED)
    minutes = Entry.objects.filter(task__project=project).aggregate(sum=Sum("minutes"))["sum"]
    # Like the estimate of a task with subtasks: every hour once, also those of cancelled tasks
    estimated = tasks.filter(parent=None).aggregate(sum=Sum("estimate"))["sum"]
    milestones = list(project.milestones.filter(closed_at=None))
    money = Overview([project])
    return {
        "figures_at": now,
        "suggested_time": _suggested_time(milestones, late),
        "suggested_money": _suggested_money(money.budget_cents, money.forecast_cents),
        "progress": progress_of([project])[project.pk],
        "open_tasks": tasks.open().count(),
        "late_tasks": late,
        "finished_tasks": finished.count(),
        "minutes_used": minutes or 0,
        "hours_estimated": estimated or Decimal(0),
        "milestone_name": milestones[0].name if milestones else "",
        "milestone_day": milestones[0].day if milestones else None,
        "budget_cents": money.budget_cents,
        "forecast_cents": money.forecast_cents,
    }
