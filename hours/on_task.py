"""What the page of a task shows about hours."""

from django.db.models import Sum

from money.costs import Rates, cost_of
from tasks.models import Task

from .amounts import in_minutes, show
from .clock import clock_of
from .forms import EntryForm
from .models import Entry, Month
from .report import NOBODY
from .services import why_billed, why_closed


class HoursOf:
    """The sums are for everybody who sees the task. The entries themselves only for whoever has
    worked them, and for managers. What they cost is only for managers."""

    def __init__(self, task, user, rights, form=None):
        self.task = task
        numbers = [task.pk, *_below(task)]
        sums = Entry.objects.filter(task__in=numbers).order_by().values_list("task")
        sums = dict(sums.annotate(Sum("minutes")))
        used = sum(sums.values())
        self.used = show(used)
        self.used_below = show(used - sums.get(task.pk, 0)) if len(numbers) > 1 else ""
        self.estimate = self.left = ""
        self.over = False
        if task.estimate is not None:
            estimate = in_minutes(task.estimate)
            self.estimate, self.left = show(estimate), show(estimate - used)
            self.over = used > estimate
        self.rows = self._rows(user, rights)
        self.form = form
        self.clock_here = False
        if rights.work:
            self.form = form or EntryForm(task=task, user=user, rights=rights)
            running = clock_of(user)
            self.clock_here = bool(running) and running.task == task

    def _rows(self, user, rights):
        entries = self.task.hours.select_related("user", "kind", "billed")
        if not rights.reads_all:
            entries = entries.filter(user=user)
        entries = list(entries)
        months = Month.objects.filter(
            user__in={entry.user_id for entry in entries}, handed_in_at__isnull=False
        )
        states = {(month.user_id, month.first): month.state for month in months}
        for entry in entries:
            known = self.task.project.cleaned_at is None or entry.user == user
            entry.who = entry.user.name if known else NOBODY
            state = states.get((entry.user_id, entry.day.replace(day=1)), Month.OPEN)
            entry.is_billed = bool(why_billed(entry))
            entry.can_change = not rights.archived and not (
                entry.is_billed or why_closed(user, entry.user, entry.day, state)
            )
        if rights.reads_all and entries:
            rates = Rates()
            for entry in entries:
                entry.cost = cost_of(entry, self.task.project_id, rates)
        return entries


def _below(task):
    """The numbers of all subtasks, at any depth"""
    found, level = [], [task.pk]
    while level:
        level = list(Task.objects.filter(parent__in=level).values_list("pk", flat=True))
        found += level
    return found
