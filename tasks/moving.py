"""Moving a task with its subtasks to another project. It stays the same task: only what doesn't
exist in the other project is taken out of it, and whoever moves it is told beforehand what that
is. Call it inside a transaction."""

from dataclasses import dataclass

from django.db.models import Q
from django.utils import timezone
from django.utils.crypto import salted_hmac

from custom.models import all_fields
from hooks.note import Event, note
from inbox.models import Message
from inbox.on_tasks import TaskNews
from money.models import BilledHours, Cost
from projects.access import managed_projects, rights_in
from projects.models import LISTED
from projects.workdays import workdays_of
from wiki.models import Link
from workshop.says import say

from .copies import People, in_order, with_subtasks
from .milestones import usable_in
from .models import Change, Task, Trace, Value
from .services import (
    ORDERS,
    Refused,
    _last_place,
    _new_parents,
    _set_values,
    _settle,
    _write,
    cannot_leave,
    names_of,
)

EMPTY = {"for_clients": False, "reference": ""}  # for all others it is None


def targets(user, task):
    """Where the person can move it: they have to manage both projects."""
    return managed_projects(user).filter(LISTED).exclude(pk=task.project_id).order_by("key")


@dataclass
class Loss:
    """Something that is taken out of a task, because it doesn't exist in the other project"""

    task: Task
    what: str  # as people read it, like: Milestone “Shell”
    field: str = ""  # of tasks.fields.LABELS
    value: Value = None  # of one of the administrator's fields
    cost: Cost = None


@dataclass
class Plan:
    target: object
    tasks: list
    losses: list  # [Loss]

    @property
    def fingerprint(self):
        """To see whether it is still what the person has read"""
        state = [(task.pk, task.version) for task in self.tasks]
        lost = [(loss.task.pk, loss.what) for loss in self.losses]
        return salted_hmac("tasks.moving", repr((self.target.pk, state, lost))).hexdigest()


def plan_for(task, target, user):
    """What would happen. Writes nothing; Refused if it can't be moved."""
    for project in (task.project, target):
        rights_in(user, project).require_manage()
    tasks = in_order(with_subtasks(task))
    numbers = [one.pk for one in tasks]
    billed = BilledHours.objects.filter(entry__task__in=numbers).values_list(
        "entry__task", flat=True
    )
    if billed := sorted(set(billed)):
        raise Refused(
            (
                "move_project",
                say(
                    "This can't be moved, because hours of it are on an invoice of {project}: {billed}.",
                    project=task.project,
                    billed=names_of(billed, user),
                ),
            )
        )
    usable = set(usable_in(target).values_list("pk", flat=True))
    people, fields = People(target), {own.pk: own for own in all_fields()}
    values = Value.objects.filter(task__in=numbers).exclude(raw="").order_by("pk")
    losses = []
    for one in tasks:
        if one == task and one.parent:
            what = say(
                "Parent task {parent_id} “{title}”", parent_id=one.parent_id, title=one.parent.title
            )
            losses.append(Loss(one, what, "parent"))
        if one.milestone and one.milestone_id not in usable:
            if one.milestone.closed:
                raise Refused(("move_project", cannot_leave(one.milestone)))
            losses.append(
                Loss(one, say("Milestone “{milestone}”", milestone=one.milestone), "milestone")
            )
        if one.stretch:
            losses.append(Loss(one, say("Stretch “{stretch}”", stretch=one.stretch), "stretch"))
        if one.given_to and not people.can_have(one.given_to):
            name = one.given_to.name
            what = (
                say("Person “{name}”, who can't", name=name)
                if one.assignee
                else say("Team “{name}”, which can't", name=name)
            )
            losses.append(Loss(one, say("{what} work there", what=what), "assignee"))
        if one.reference and target.tasks.filter(reference=one.reference).exists():
            losses.append(
                Loss(
                    one,
                    say(
                        "Reference “{reference}”, which another task has there",
                        reference=one.reference,
                    ),
                    "reference",
                )
            )
        if one.for_clients:  # there are other clients there
            losses.append(Loss(one, say("Visible for clients"), "for_clients"))
        for value in values:
            own = fields[value.field_id]
            if value.task_id == one.pk and _is_lost(own, one, target):
                losses.append(Loss(one, f"{own.name}: {own.show(value.raw)}", value=value))
    for cost in Cost.objects.filter(task__in=numbers).exclude(project=target).order_by("pk"):
        what = say(
            "Link to the cost “{text}”, which stays in {project}",
            text=cost.text,
            project=cost.project,
        )
        losses.append(Loss(next(one for one in tasks if one.pk == cost.task_id), what, cost=cost))
    return Plan(target, tasks, losses)


def _is_lost(own, task, target):
    return own.applies(task.type_id, task.project_id) and not own.in_project(target.pk)


def move(plan, user):
    """Returns the numbers of other tasks that moved because they follow, like a change would."""
    target, numbers = plan.target, [task.pk for task in plan.tasks]
    top = next(task for task in plan.tasks if task.parent_id not in numbers)
    old_parent, old_project = top.parent_id, top.project
    news = {task.pk: TaskNews(task, user) for task in plan.tasks}
    changes = {task.pk: [] for task in plan.tasks}
    for task in plan.tasks:
        lost = {loss.field: None for loss in plan.losses if loss.task == task and loss.field}
        lost |= {name: empty for name, empty in EMPTY.items() if name in lost}
        if lost:
            changes[task.pk] += _set_values(task, user, lost)
    now = timezone.now()
    for loss in plan.losses:
        if loss.cost:
            Cost.objects.filter(pk=loss.cost.pk).update(task=None)
        if loss.value:
            own = loss.value.field
            Change.objects.create(
                task=loss.task, user=user, at=now, version=loss.task.version + 1,
                field=own.name, own_field=own, old=own.show(loss.value.raw), new="",
            )  # fmt: skip
    gone = [own.pk for own in all_fields() if not own.in_project(target.pk)]
    Value.objects.filter(task__in=numbers, field__in=gone).delete()
    workdays = workdays_of(target)
    for task in plan.tasks:
        task.project = target
        task.version += 1
        both = task.start and task.due
        Task.objects.filter(pk=task.pk).update(
            project=target,
            version=task.version,
            length=max(workdays.count(task.start, task.due), 1) if both else None,
            **{order: _last_place(target, order) for order in ORDERS},
        )
        Change.objects.create(
            task=task, user=user, at=now, version=task.version,
            field="project", old=str(old_project), new=str(target),
        )  # fmt: skip
        Trace.leave(task, now)
        note(Event.TASK_CHANGED, target, task.pk)
    # What is about the task goes with it: who doesn't see the new project doesn't see that either.
    Message.objects.filter(task__in=numbers).update(project=target)
    links = Link.objects.filter(Q(task__in=numbers) | Q(comment__task__in=numbers))
    links.update(project=target)
    for task in plan.tasks:
        news[task.pk].tell(changes[task.pk])
    net = _settle(user, circle_field="move_project")
    _new_parents(net, None, old_parent)
    _write(net, user)
    return net.moved
