"""What is done with the cards of a board. Tasks are changed in the same way as in a list, through
tasks.changing and tasks.services, so all their rules apply. Call everything inside a transaction;
a Refused must undo it."""

from django.http import Http404

from custom.models import Status, find
from tasks.changing import change_task, open_task
from tasks.forms import TaskForm
from tasks.models import Priority, Task
from tasks.services import Outcome, Refused, create_task, put_before, put_last, update_task
from workshop.says import later, say

OUT_OF_DATE = later(
    "This board has been changed since you opened it. Now you see its present state."
)


def find_status(wall, name):
    if not wall.is_there:
        raise Refused((None, say("The stretch isn't running any more.")))
    status = find(wall.statuses, name)
    if not status:
        raise Refused((None, OUT_OF_DATE))
    return status


def move_card(user, wall, number, *, status, lane, lanes, before=None, seen_version=None):
    """status, lane: where the card is dropped, by name and key; lanes: how the board was divided
    when the person saw it; before: the number of the card that it is placed before, None for
    the end of the column."""
    task, rights = open_task(user, number)
    if task.project_id != wall.project.pk:
        raise Http404
    rights.require_work()
    status = find_status(wall, status)
    if lanes != wall.board.lanes:
        raise Refused((None, OUT_OF_DATE))
    if wall.stretch and task.stretch_id != wall.stretch.pk:
        raise Refused(
            (None, say("Task {number} isn't in the running stretch any more.", number=number))
        )

    entries = {}
    if status != task.status:
        _check_limit(wall, status)
        entries["status"] = status.name
    if wall.lane_field and lane != wall.lane_of(task):
        entries[wall.lane_field] = lane
    outcome = Outcome([])
    if entries:
        outcome = change_task(user, number, entries, seen_version, page="board")
        task, _ = open_task(user, number)
        if wall.lane_field and wall.lane_of(task) != lane:  # what a step does, wins
            outcome.notes.append(
                say(
                    "The step to “{status}” has given task {number} to {given_to}.",
                    status=status,
                    number=number,
                    given_to=task.given_to or say("nobody"),
                )
            )
    # The other card could be somewhere else by now.
    other = wall.tasks().filter(pk=before, status=task.status).exclude(pk=number).first()
    if other:
        put_before(task, other, "board_place")
    elif before != number:
        put_last(task, "board_place")
    return outcome


def _check_limit(wall, status):
    limit = dict(wall.columns)[status]
    if limit is not None and wall.tasks().filter(status=status).count() >= limit:
        raise Refused(
            (
                None,
                say(
                    "“{status}” is full: no more than {limit} at the same time on this board.",
                    status=status,
                    limit=limit,
                ),
            )
        )


def add_card(user, wall, rights, *, title, status, lane, lanes):
    """Like a new task with only a title that is then taken to the status, so somebody can only
    add it where they could also take it."""
    rights.require_work()
    status = find_status(wall, status)
    if lanes != wall.board.lanes:
        raise Refused((None, OUT_OF_DATE))
    _check_limit(wall, status)
    entries = {"title": title, "priority": Priority.NORMAL.value}
    if wall.lane_field:
        entries[wall.lane_field] = lane
    if wall.stretch:
        entries["stretch"] = wall.stretch.name
    blank = TaskForm(project=wall.project, manage=rights.manage, initial=entries)
    entries |= {"type": blank.type.name, "description": blank.type.text}
    form = TaskForm(entries, project=wall.project, manage=rights.manage)
    if not form.is_valid():
        raise Refused(*((None, reason) for reason in form.reasons()))
    task, moved = create_task(user, wall.project, form.cleaned_data, form.own_values)
    if status.pk == Status.NEW:
        return task, Outcome([], moved, task.notes)
    notes = task.notes
    task = Task.objects.select_related("project", "type", "status", "stretch").get(pk=task.pk)
    outcome = update_task(task, user, task.version, {"status": status})
    outcome.notes = notes + outcome.notes
    return task, outcome


def set_limit(wall, status, limit):
    status = find_status(wall, status)
    if not wall.board.pk:
        wall.board.save()
    wall.board.columns.update_or_create(
        status=status, defaults={"limit": limit, "position": wall.statuses.index(status)}
    )
