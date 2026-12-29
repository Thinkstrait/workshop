"""What somebody should know when they give a task to a person. tasks.services calls this."""

from datetime import timedelta

from django.utils import timezone

from tasks.models import Task
from workshop.says import listed, say, shown

from .plan import Room, Work, cell_of, missing_in, monday_of, period_of

WEEKS = 520  # further ahead nothing is looked at; so far away it also doesn't matter
NAMED = 3  # more weeks than this are not listed


def warnings_about(number):
    """Sentences about the person who has the task: they are away the whole time, or have too much
    to do in one of its weeks"""
    task = Task.objects.select_related("assignee", "project", "status").get(pk=number)
    person = task.assignee
    if not person or not task.is_open or not (task.start and task.due):
        return []
    today = timezone.localdate()
    first, last = period_of(task, today)
    room, found = Room([person]), []
    if room.is_away(person.pk, first, last):
        found.append(
            say(
                "{name} is away the whole time ({first}).",
                name=person.name,
                first=_days(first, last),
            )
        )
    if missing_in(task) or task.subtasks.exists():
        return found
    work, weeks, monday = Work([person], today), [], monday_of(first)
    mine = [share for share in work.shares[person.pk] if share.task == task]
    for _ in range(WEEKS):
        if monday > last or not mine:
            break
        sunday = monday + timedelta(days=6)
        if mine[0].between(max(monday, first), sunday):
            cell = cell_of(person.pk, monday, sunday, work, room)
            if cell.over:
                weeks.append(cell)
        monday += timedelta(days=7)
    if weeks:
        names = [
            say(
                "{first} ({planned} of {possible} hours)",
                first=cell.first,
                planned=cell.planned,
                possible=cell.possible,
            )
            for cell in weeks[:NAMED]
        ]
        if len(weeks) > NAMED:
            names.append(say("{count} more", count=len(weeks) - NAMED))
        if len(weeks) == 1:
            text = say(
                "{name} has more than 100 percent to do in the week from {names}.",
                name=person.name,
                names=listed(names),
            )
        else:
            text = say(
                "{name} has more than 100 percent to do in the weeks from {names}.",
                name=person.name,
                names=listed(names),
            )
        found.append(text)
    return found


def _days(first, last):
    return shown(first) if first == last else say("{first} to {last}", first=first, last=last)
