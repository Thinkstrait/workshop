"""The bin for tasks. A deleted task is really gone from the tables, so no list, sum or report has to
leave it out; what was in them is kept in a BinnedTask, and brought back with the same numbers.

Everything that disappears with a task is found through the database's own rules (what has a
foreign key to it that cascades), so what is added to tasks later is kept too. Call it inside a
transaction."""

import json
from datetime import timedelta

from django.core import serializers
from django.core.serializers.base import DeserializationError
from django.db import transaction
from django.db.models.deletion import Collector
from django.utils import timezone

from approvals.models import ApprovalFile
from hooks.note import Event, note
from things.days import full_day
from things.models import Reservation
from workshop.says import say

from .models import Attachment, BinnedTask, Relation, Task, Trace
from .services import (
    Refused,
    _new_parents,
    _set_values,
    _settle,
    _write,
    names_of,
    write_history,
)

KEPT = timedelta(days=30)


# Throwing away


def _rows_of(task):
    """The task and everything that is deleted with it"""
    collector = Collector(using="default", origin=task)
    collector.collect([task])
    found = [task]
    for model, instances in collector.data.items():
        found += [one for one in instances if one != task or model is not Task]
    for query in collector.fast_deletes:
        found += query
    # The links to pages of the wiki are found again when the texts are saved.
    kept = [one for one in found if one._meta.label != "wiki.Link"]
    return json.loads(serializers.serialize("json", kept))


def throw_away(task, user, subtasks):
    """Deletes the task. subtasks: the numbers of those that have moved up to where it was"""
    for number in subtasks:
        _went_on(task.project, number, task.pk, task.parent_id)
    now = timezone.now()
    BinnedTask.objects.create(
        project=task.project,
        number=task.pk,
        title=task.title,
        rows=_rows_of(task),
        parent=task.parent_id,
        subtasks=[[number, task.parent_id] for number in subtasks],
        files=[
            one.file.name
            for one in (
                *task.attachments.all(),
                *ApprovalFile.objects.filter(approval__task=task),
            )
        ],
        deleted_by=user,
        deleted_at=now,
    )
    Trace.leave(task, now, deleted=True)
    task.delete()


def empty_bin(day):
    """Part of the daily work: what has been in the bin for longer than 30 days is gone for good.
    Returns how many tasks."""
    count, storage = 0, Attachment._meta.get_field("file").storage
    for one in BinnedTask.objects.defer("rows"):
        if timezone.localdate(one.deleted_at) + KEPT < day:
            files = one.files
            one.delete()
            transaction.on_commit(lambda files=files: [storage.delete(name) for name in files])
            count += 1
    return count


# Bringing back


def _is_there(field, value):
    return field.related_model._base_manager.filter(**{field.target_field.name: value}).exists()


def _read(row):
    try:
        return next(iter(serializers.deserialize("python", [row]))).object
    except DeserializationError:  # a kind of row that a newer version doesn't have any more
        return None


def _put_back(row):
    """Returns the thing, or None if something that it belongs to isn't there any more."""
    thing = _read(row)
    if thing is None:
        return None
    for field in thing._meta.concrete_fields:
        value = getattr(thing, field.attname)
        if field.is_relation and value is not None and not _is_there(field, value):
            if not field.null:
                return None
            setattr(thing, field.attname, None)
    # As a raw row, so times and versions stay what they were.
    thing.save_base(raw=True, force_insert=True)
    return thing


def bring_back(binned, user):
    """Returns the task, the numbers of other tasks that moved because they follow, and sentences
    about what couldn't be brought back."""
    task_row, *rows = binned.rows
    parent, above = _parent_of(binned)
    task_row["fields"] |= {"parent": parent and parent.pk, "project": binned.project_id}
    notes = _without_closed_milestone(task_row) + _without_taken_reference(task_row)
    if _put_back(task_row) is None:
        raise Refused(
            (
                None,
                say(
                    "“{title}” can't be brought back: its type isn't there any more.",
                    title=binned.title,
                ),
            )
        )
    task = Task.objects.select_related("project", "status", "stretch", "milestone").get(
        pk=binned.number
    )
    binned.delete()
    Trace.leave(task, timezone.now())
    note(Event.TASK_MADE, task.project, task.pk)
    relations = []
    for row in rows:
        if row["model"] == "tasks.relation":
            relations.append(row)
        elif row["model"] == "things.reservation":
            notes += _put_back_reservation(row)
        else:
            _put_back(row)
    notes += _subtasks_back(task, binned.subtasks, above, user)
    write_history(
        task,
        user,
        "bin",
        say("since {deleted_at}", deleted_at=timezone.localdate(binned.deleted_at)),
        "",
    )
    for row in relations:
        notes += _put_back_relation(row, task, user)
    net = _settle(user)
    _new_parents(net, task.parent_id, None)
    _write(net, user)
    return task, net.moved, notes


def _parent_of(binned):
    """The task under which it was, and the numbers of those above it that are in the bin as well.
    Then it goes under the next one that is there, and gets its place when they are brought back."""
    found, above, number = None, [], binned.parent
    while number:
        parent = Task.objects.filter(pk=number).select_related("status").first()
        if parent:
            found = parent if _can_have_more(parent, binned.project) else None
            break
        other = BinnedTask.objects.filter(number=number).first()
        if other is None:
            break
        above.append(other.number)
        number = other.parent
    _went_on(binned.project, binned.number, binned.parent, found and found.pk)
    for other in BinnedTask.objects.filter(number__in=above):
        if binned.number not in [one for one, _ in other.subtasks]:
            other.subtasks.append([binned.number, found and found.pk])
            other.save(update_fields=["subtasks"])
    return found, above


def _can_have_more(parent, project):
    """What is done can't get another open subtask, nor can what is above it."""
    if parent.project_id != project.pk:
        return False
    while parent:
        if parent.status.finished:
            return False
        parent = parent.parent
    return True


def _went_on(project, number, old, new, above=()):
    """A subtask has moved because a task was deleted or brought back, and not because somebody
    wanted it elsewhere. So the others in the bin that it belongs to still find it. But those
    above don't get it any more: it is under something again that comes in between."""
    for binned in BinnedTask.objects.filter(project=project).defer("rows"):
        if [number, old] in binned.subtasks:
            binned.subtasks.remove([number, old])
            if binned.number not in above:
                binned.subtasks.append([number, new])
            binned.save(update_fields=["subtasks"])


def _without_closed_milestone(row):
    """A closed milestone can't get tasks any more."""
    field = Task._meta.get_field("milestone")
    number = row["fields"]["milestone"]
    milestone = number and field.related_model.objects.filter(pk=number).first()
    if not milestone or not milestone.closed:
        return []
    row["fields"]["milestone"] = None
    return [
        say(
            "It isn't in the milestone “{milestone}” any more, because that is closed now.",
            milestone=milestone,
        )
    ]


def _without_taken_reference(row):
    """A script can have made the same task again meanwhile."""
    reference, project = row["fields"].get("reference"), row["fields"]["project"]
    other = reference and Task.objects.filter(project=project, reference=reference).first()
    if not other:
        return []
    row["fields"]["reference"] = ""
    return [
        say(
            "It doesn't have the reference “{reference}” any more, because task {number} has it now.",
            reference=reference,
            number=other.pk,
        )
    ]


def _subtasks_back(task, subtasks, above, user):
    """Those that are still where they went when it was deleted, also if that is in the bin"""
    left = []
    for number, place in subtasks:
        if BinnedTask.objects.filter(number=number, parent=place).update(parent=task.pk):
            _went_on(task.project, number, place, task.pk, above)
            continue
        found = Task.objects.filter(pk=number, project=task.project, parent=place)
        subtask = found.select_related("project", "status", "stretch").first()
        if subtask is None:
            continue
        if task.status.finished and subtask.is_open:
            left.append(number)
        else:
            _set_values(subtask, user, {"parent": task})
            _went_on(task.project, number, place, task.pk, above)
    if left:
        return [say("Not under it again, because they are open and it is {status}: {left}.", status=task.status, left=names_of(left, user))]  # fmt: skip
    return []


def _put_back_reservation(row):
    one = _read(row)
    if not _is_there(one._meta.get_field("thing"), one.thing_id):
        return []
    others = Reservation.objects.filter(thing=one.thing, first__lte=one.last, last__gte=one.first)
    taken = list(others.values_list("first", "last"))
    if full_day(one.first, one.last, taken, one.thing.how_many):
        return [
            say(
                "“{thing}” isn't reserved any more ({days_text}): others have it now.",
                thing=one.thing,
                days_text=one.days_text,
            )
        ]
    _put_back(row)
    return []


def _put_back_relation(row, task, user):
    first, second = row["fields"]["first"], row["fields"]["second"]
    number = second if first == task.pk else first
    if not Task.objects.filter(pk=number).exists():
        other = BinnedTask.objects.filter(number=number).first()
        if other:  # then it comes back together with that one
            other.rows.append(row)
            other.save(update_fields=["rows"])
        return []
    there = Relation.objects.filter(kind=row["fields"]["kind"], first=first, second=second)
    if there.exists():
        return []
    try:
        with transaction.atomic():
            _put_back(row)
            _settle(user)
    except Refused as refusal:
        reasons = " ".join(reason for _, reason in refusal.reasons)
        return [
            say(
                "Without the dependency on {value}. {reasons}",
                value=names_of([number], user),
                reasons=reasons,
            )
        ]
    return []


def in_bin(project):
    """For the page: each with .until, the last day on which it can be brought back"""
    found = list(project.binned_tasks.defer("rows").select_related("deleted_by"))
    for one in found:
        one.until = timezone.localdate(one.deleted_at) + KEPT
    return found
