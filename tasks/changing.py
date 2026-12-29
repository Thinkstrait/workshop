"""Changing single fields without opening the task: in the list, and for many tasks at once.

The rules are those of the page of a task, because it goes through the same form and the same
service, as if somebody had opened the task, entered this and saved."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404

from projects.access import rights_in
from projects.workdays import workdays_of
from workshop.says import say

from .fields import LABELS, as_text, entries_of
from .forms import EditTaskForm
from .models import Task
from .services import Outcome, Refused, move_whole, update_task


def open_task(user, number):
    """The task and the person's rights in its project. Hidden is the same as not there."""
    task = get_object_or_404(
        Task.objects.visible_to(user).select_related(
            "project", "type", "status", "assignee", "team", "created_by", "stretch", "milestone"
        ),
        pk=number,
    )
    return task, rights_in(user, task.project)


def change_task(user, number, entries, seen_version=None, page="list"):
    """entries: {name of the field in the form of the task: what to enter}; page: where the
    person has seen that version. Call it inside a transaction."""
    task, rights = open_task(user, number)
    rights.require_work()
    if reasons := changed_by_others(task, user, seen_version, entries, page):
        raise Refused(*reasons)
    form = EditTaskForm(
        entries_of(task) | {"version": task.version} | entries, task=task, rights=rights
    )
    if not form.is_valid():
        raise Refused(*((None, reason) for reason in form.reasons()))
    values = form.cleaned_data
    values.pop("version")
    comment = values.pop("step_comment")
    values.pop("skill_reason", None)
    return update_task(task, user, task.version, values, form.own_values, comment)


def changed_by_others(task, user, seen_version, names, page="list"):
    """Nobody overwrites what they haven't seen: these fields must be as they were in the list.
    Other fields don't matter, because they aren't written."""
    if not seen_version or seen_version >= task.version:
        return []
    changes = task.changes.filter(version__gt=seen_version, own_field=None, field__in=names)
    latest = {}
    for change in changes.exclude(user=user).select_related("user"):  # the newest first
        latest.setdefault(change.field, change)
    return [
        (
            name,
            say(
                "{LABELS}: {who} has changed this to “{new}” since you opened the {page}.",
                LABELS=LABELS[name],
                who=change.who,
                new=change.new or say("nothing"),
                page=page,
            ),
        )
        for name, change in latest.items()
    ]


def over_free_days(task, days, pull=False):
    """For an arrow key, which is one day each time: a bar that would land on a free day goes on in the
    same direction. pull: it is the end that moves"""
    known = [day for day in (task.start, task.due) if day]
    if not (known and days):
        return days
    works, step = workdays_of(task.project).works, 1 if days > 0 else -1
    try:
        first = (known[-1] if pull else known[0]) + timedelta(days=days)
        return next(
            (days + step * n for n in range(366) if works(first + timedelta(days=step * n))), days
        )
    except OverflowError:
        return days


def move_task(user, task, days, seen_version, page):
    """Somebody has dragged it by so many days of the calendar. It keeps its length."""
    if not days:
        return Outcome([])
    try:
        if task.subtasks.exists():
            return move_whole(task, user, days)
        return change_task(user, task.pk, moved_days(task, days), seen_version, page)
    except OverflowError:
        raise Refused((None, say("It would be moved out of the calendar."))) from None


@dataclass
class Result:
    changed: int = 0
    unchanged: int = 0
    failed: list = field(default_factory=list)  # [(number, title, reason)]
    moved: set = field(default_factory=set)  # other tasks that moved: they follow
    notes: list = field(default_factory=list)  # sentences for the person


def change_together(user, picked, entries, days):
    """Each task on its own: if one is refused, the others are changed all the same.
    picked: {number: the version that the person has seen, or None}; days: by how many to move"""
    result, refused = Result(), {}
    tasks = Task.objects.visible_to(user).select_related("status", "project")
    tasks = tasks.in_bulk(list(picked))
    waiting = {}  # number: the entries for this task
    for number, seen in picked.items():
        task = tasks.get(number)
        if not task:
            refused[number] = say("This task doesn't exist any more, or you can't see it.")
            continue
        try:
            waiting[number] = entries | moved_days(task, days)
        except Refused as refusal:
            refused[number] = _sentence(refusal)
            continue
        if reasons := changed_by_others(task, user, seen, waiting[number]):
            refused[number] = _sentence(Refused(*reasons))
            del waiting[number]

    # Often one task can only be changed after another one: a parent is done after its subtasks
    # and has moved when all of them have, and what follows can't move forward before the first.
    # So those that were refused get another chance as long as something changes.
    order = _good_order(tasks, waiting, days)
    while order:
        again = []
        for number in order:
            try:
                with transaction.atomic():
                    outcome = change_task(user, number, waiting[number])
            except PermissionDenied as refusal:
                refused[number] = str(refusal)
            except Http404:
                refused[number] = say("This task doesn't exist any more, or you can't see it.")
            except Refused as refusal:
                refused[number] = _sentence(refusal)
                again.append(number)
            else:
                refused.pop(number, None)
                result.changed += bool(outcome.changes)
                result.unchanged += not outcome.changes
                result.moved |= outcome.moved
                result.notes += outcome.notes
        order = again if len(again) < len(order) else []
    result.moved -= set(picked)
    result.notes = list(dict.fromkeys(result.notes))
    result.failed = [
        (
            number,
            tasks[number].title if number in tasks else say("Task {number}", number=number),
            refused[number],
        )
        for number in picked
        if number in refused
    ]
    return result


def _sentence(refusal):
    return " ".join(dict.fromkeys(reason for _, reason in refusal.reasons))


def moved_days(task, days):
    """The new days, counted from those of now. So a task that moves already because it follows
    another one of the picked ones isn't moved twice."""
    if not days:
        return {}
    now = {name: getattr(task, name) for name in ("start", "due") if getattr(task, name)}
    if not now:
        raise Refused((None, say("It has neither a first nor a last day, so it can't be moved.")))
    try:
        new = {name: day + timedelta(days=days) for name, day in now.items()}
        if len(new) == 2 and not task.subtasks.exists():  # it keeps its length in working days
            workdays = workdays_of(task.project)
            new["start"] = workdays.on_or_after(new["start"])
            length = task.length or workdays.count(task.start, task.due)
            new["due"] = workdays.last_of(new["start"], length)
    except OverflowError:
        raise Refused((None, say("It would be moved out of the calendar."))) from None
    return {name: as_text(day) for name, day in new.items()}


def _good_order(tasks, numbers, days):
    """An order in which few tasks have to be tried twice: subtasks before their parents; what is
    late first when it moves to later, and the other way round."""
    parents = dict(Task.objects.exclude(parent=None).values_list("pk", "parent_id"))
    depth = defaultdict(int)
    for number in numbers:
        above = parents.get(number)
        while above:
            depth[number] += 1
            above = parents.get(above)

    def day(number):
        begin = tasks[number].start or tasks[number].due
        return (begin.toordinal() if begin and days else 0) * (-1 if days > 0 else 1)

    return sorted(numbers, key=lambda number: (day(number), -depth[number]))
