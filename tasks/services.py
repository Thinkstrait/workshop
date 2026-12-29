"""Changing tasks. All later ways to do it (boards, scripts ...) must come through here.

Call everything inside a transaction, with a task read in that same transaction: then nobody
can get in between checking and writing. The rules are checked on the state *after* the change,
so a Refused must end the transaction and undo it.

The rules of the administrator's fields are not checked here but where a person fills in the form
of a task (tasks.forms): everything else must go through also when a field is still missing. The
steps between statuses and the fixed fields are checked here."""

from dataclasses import dataclass, field

from django.core.exceptions import PermissionDenied
from django.db.models import F, Max, Min
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.functional import Promise

from approvals.on_tasks import missing_approvals
from clients.on_tasks import comment_written, milestone_changed, status_changed
from custom.models import Fixed, Kind, Status, Step, all_fields, read_raw
from custom.steps import fixed_fields, listed, steps_of, who
from hooks.note import Event, note
from inbox.on_tasks import TaskNews, tell_corrected, tell_moved, tell_new_task
from inbox.tell import Teller
from people.models import User
from projects.access import rights_in
from projects.workdays import workdays_of
from skills.models import NeededSkill
from skills.on_tasks import lacking
from things.on_tasks import move_along
from workload.on_tasks import warnings_about
from workshop.says import in_format, later, say
from workshop.says import listed as several

from .fields import CALCULATED, LABELS, as_text, value_of
from .milestones import usable_in
from .models import (
    Change,
    CheckPoint,
    PlannedTask,
    Planning,
    Relation,
    SavedPlan,
    Stay,
    Task,
    Trace,
    Value,
    Watcher,
)
from .network import Circle, Network
from .stretches import added_points, too_much

TITLE_LENGTH = Task._meta.get_field("title").max_length
MANY = 5  # more tasks than this are not listed by name in a sentence


class ChangedMeanwhile(Exception):
    """Somebody has changed the task since the person opened it."""


class Refused(Exception):
    """A rule forbids the change. .reasons: [(name of the field in the form, sentence)]"""

    def __init__(self, *reasons):
        # What was written for later becomes a text now, in the language of whoever asked for it.
        self.reasons = tuple(
            (field, say(reason) if isinstance(reason, Promise) else reason)
            for field, reason in reasons
        )


class Warn(str):
    """A sentence for the person that is more than a note: something probably isn't right. The
    change is made all the same."""


@dataclass
class Outcome:
    """What came of a change."""

    changes: list
    moved: set = field(default_factory=set)  # numbers of the tasks that moved: they follow
    notes: list = field(default_factory=list)  # sentences for the person, some of them a Warn
    # Names of people who were mentioned with an @, but can't see the task
    not_told: list = field(default_factory=list)


# Making, changing, copying, deleting. Each one returns also the numbers of the tasks that
# were moved because they follow.


def create_task(user, project, values, own_values=None):
    """own_values: {custom.models.Field: raw value}, also in update_task. The task that comes back
    has .not_told and .notes, see Outcome."""
    values = dict(_on_working_days(project, None, values)[0])
    values["given_to"] = values.pop("assignee", None)
    task = _make_task(project=project, created_by=user, **values)
    Value.objects.bulk_create(
        Value(task=task, field=own, raw=raw) for own, raw in (own_values or {}).items()
    )
    watch(task, user, task.assignee)
    refusals = _milestone_refusals(task, None, None, {"milestone", "parent"})
    net = _settle(user, circle_field="parent")
    refusals += _done_above(net, task, "parent") + _too_early(net, task, user)
    if refusals:
        raise Refused(*refusals)
    _new_parents(net, task.parent_id, None)
    _write(net, user)
    task.not_told, task.notes = tell_new_task(task, user), _warnings(task)
    return task, net.moved


def _make_task(**values):
    places = {order: _last_place(values["project"], order) for order in ORDERS}
    task = Task.objects.create(**places, **values)
    Stay.objects.create(task=task, status=task.status, begin=task.created_at, user=task.created_by)
    Trace.leave(task, task.created_at)
    note(Event.TASK_MADE, task.project, task.pk)
    if task.stretch or task.points is not None:
        _note_planning(task, task.created_at)
    return task


def make_tasks(project, user, rows):
    """Many new tasks at once, with little work for each: as _make_task makes one. rows: their
    values, also with a status. Parents are set afterwards. Returns the tasks in the same order."""
    from wiki.links import note_task  # it uses the models of this

    places = {order: _last_place(project, order) for order in ORDERS}
    tasks = [
        Task(
            project=project,
            created_by=user,
            **{order: place + i for order, place in places.items()},
            **values,
        )
        for i, values in enumerate(rows)
    ]
    Task.objects.bulk_create(tasks, batch_size=500)
    Stay.objects.bulk_create(
        [Stay(task=one, status=one.status, begin=one.created_at, user=user) for one in tasks],
        batch_size=500,
    )
    Trace.objects.bulk_create(
        [
            Trace(number=one.pk, project=project, status=one.status, at=one.created_at)
            for one in tasks
        ],
        batch_size=500,
    )
    for one in tasks:
        note(Event.TASK_MADE, project, one.pk)
        if not one.is_open:
            note(Event.TASK_CLOSED, project, one.pk)
        if "[[" in one.description:
            note_task(one, created=True)
    return tasks


def _note_planning(task, now):
    Planning.objects.create(task=task, begin=now, points=task.points, stretch=task.stretch)


def update_task(task, user, seen_version, values, own_values=None, comment="", skill_reason=""):
    """Writes the values that differ, one entry in the history for each. The comment is kept in
    any case; some steps to another status demand one. skill_reason: why a manager gives the task
    to somebody who doesn't have the skills for it."""
    if seen_version != task.version:
        raise ChangedMeanwhile
    one = change_alone(task, user, values, own_values, comment, skill_reason)
    changes, changed, notes = one.changes, one.changed, one.notes
    if changed & {"stretch", "points"} and (warning := too_much(task.stretch)):
        notes.append(warning)
    warned = bool(changed & {"assignee", "start", "due", "estimate"})
    if not one.matters_to_others:
        notes += _warnings(task, skills="assignee" not in changed) if warned else []
        return Outcome(changes, notes=notes, not_told=one.not_told)

    net = _settle(user, circle_field="parent")
    if refusals := refusals_among_others(net, one, user):
        raise Refused(*refusals)
    _new_parents(net, task.parent_id, one.old_parent)
    notes += _write(net, user, typed=[task.pk] if changed & {"start", "due"} else [])
    notes += _warnings(task, skills="assignee" not in changed) if warned else []
    notes += _after_closing(one, user)
    return Outcome(changes, net.moved, notes, one.not_told)


@dataclass
class Changed:
    """What change_alone has done to one task"""

    task: Task
    changes: list
    old_parent: int | None
    notes: list
    not_told: list

    @property
    def changed(self):
        return {change.key for change in self.changes}

    @property
    def matters_to_others(self):
        return bool(self.changed & {"status", "parent", *CALCULATED})


def change_alone(task, user, values, own_values=None, comment="", skill_reason="", teller=None):
    """The first half of update_task: the task itself, with all rules that are only about it. How
    it fits to the others has to be checked and worked out afterwards, for many tasks at once if
    they are changed together (see imports.apply)."""
    own_values = own_values or {}
    if values.get("parent"):
        _check_parent(task, values["parent"])
    _check_fixed(task, values, own_values)
    values, moved_days = _on_working_days(task.project, task, values)
    old_parent, was_open, notes = task.parent_id, task.is_open, []
    old_milestone, old_last = task.milestone, task.last_day
    news = TaskNews(task, user, teller)
    status = values.get("status", task.status)
    if status != task.status:
        step = _find_step(task, user, status, values, own_values, comment)
        exception = bool(skill_reason) and rights_in(user, task.project).manage
        effects, notes = _effects(task, status, step, values.get("due", task.due), exception)
        values = values | effects
    notes = moved_days + notes
    missing = _check_skills(task, user, values, skill_reason)
    if comment:
        comment = task.comments.create(author=user, text=comment)
        note(Event.COMMENT, task.project, comment.pk, task.pk)
    changes = _set_values(task, user, values, own_values)
    if missing:
        write_history(
            task,
            user,
            "skill_reason",
            "",
            say("{skill_reason} (missing: {missing})", skill_reason=skill_reason, missing=missing),
        )
    changed = {change.key for change in changes}
    if "assignee" in changed:
        watch(task, task.assignee)
    not_told = news.tell(changes, comment or None)
    if "status" in changed and task.is_open != was_open:
        _check_opened(task)
        notes += _tasks_above(task, user)
    if refusals := _milestone_refusals(task, old_milestone, old_last, changed):
        raise Refused(*refusals)
    return Changed(task, changes, old_parent, notes, not_told)


def refusals_among_others(net, one, user):
    """The second half: the rules about how a changed task fits to the others. net: the Network
    after the change"""
    refusals = []
    if "status" in one.changed and one.task.status.finished:
        refusals += _in_the_way(net, one.task, user)
    if "parent" in one.changed:
        refusals += _done_above(net, one.task, "parent")
    if one.changed & {"start", "due"}:
        refusals += _too_early(net, one.task, user)
    return refusals


def _after_closing(one, user):
    if "status" not in one.changed or one.task.is_open:
        return []
    from .repeats import after_closing  # it makes tasks, so it uses this

    return after_closing(one.task, user)


def _check_skills(task, user, values, reason):
    """Nobody gets a task without the skills that it asks for. Only a manager can do that, with a
    reason: then it returns what is missing."""
    person = values.get("assignee", task.given_to)
    if not isinstance(person, User) or person == task.assignee:
        return ""  # a team can have it: whoever takes it is checked then
    missing = "; ".join(lacking(task, [person], values.get("due", task.due))[person.pk])
    if not missing:
        return ""
    sentence = say(
        "{name} can't get this task, a skill is missing: {missing}.",
        name=person.name,
        missing=missing,
    )
    if not rights_in(user, task.project).manage:
        raise Refused(
            (
                "assignee",
                say("{sentence} Only a manager can do that, with a reason.", sentence=sentence),
            )
        )
    if not reason:
        raise Refused(
            ("assignee", sentence),
            ("skill_reason", say("To do it all the same, give a reason on the page of the task.")),
        )
    return missing


def release(task, user):
    """Its person is gone, so it belongs to nobody. That can't be forbidden by any rule."""
    name = as_text(task.assignee)
    task.assignee, task.version = None, task.version + 1
    task.save(update_fields=["assignee", "version"])
    note(Event.TASK_CHANGED, task.project, task.pk)
    write_history(task, user, "assignee", name, "")


def write_history(task, user, field, old, new):
    """For what belongs to the task but isn't one of its values, so it makes no new version."""
    task.changes.create(
        user=user,
        at=timezone.now(),
        version=task.version,
        field=field,
        old=as_text(old),
        new=as_text(new),
    )


def _warnings(task, skills=False):
    """What is not right with the person who has the task and its days, in one Warn or none.
    skills: whether they could have run out, because the task ends on another day"""
    if not task.assignee_id:
        return []
    found = warnings_about(task.pk)
    if skills and (missing := lacking(task, [task.assignee_id])[task.assignee_id]):
        found.append(
            say(
                "{name} doesn't have a needed skill: {missing}.",
                name=task.assignee.name,
                missing=several(missing, "; "),
            )
        )
    return [Warn(f"{_name(task)}: {' '.join(found)}")] if found else []


def _on_working_days(project, task, values):
    """A task can't begin or end on a free day. This is for the days that somebody has typed; one
    that is there already stays, also when it is a free day by now. Returns the values, with the
    length if the days are set, and sentences for the person."""
    now = {name: task and getattr(task, name) for name in ("start", "due")}
    days = {name: values.get(name, day) for name, day in now.items()}
    if days == now:
        return values, []
    workdays, notes = workdays_of(project), []
    try:
        for name, move in (("start", workdays.on_or_after), ("due", workdays.on_or_before)):
            typed = days[name]
            if typed and typed != now[name] and move(typed) != typed:
                days[name] = move(typed)
                notes.append(
                    say(
                        "{LABELS}: {workdays}, so it is {days} now.",
                        LABELS=LABELS[name],
                        workdays=free_day(workdays, typed),
                        days=days[name],
                    )
                )
    except OverflowError:
        raise Refused((None, say("There is no working day there any more."))) from None
    start, due = days["start"], days["due"]
    if start and due and due < start:
        name = "due" if due != now["due"] else "start"
        raise Refused((name, say("There is no working day between the first and the last day.")))
    length = workdays.count(start, due) if start and due else None
    return values | days | {"length": length}, notes


def free_day(workdays, day):
    """Like: 2027-12-25 is a free day (Christmas)"""
    return say(
        "{day} is a free day ({names})",
        day=day,
        names=workdays.names.get(day) or in_format(day, "l"),
    )


def correct_description(task, user, text):
    """When a page of the wiki gets another name, its links are corrected. Nobody has to fill in
    or to be allowed anything for that, but it is in the history like every other change."""
    _set_values(task, user, {"description": text})


def move_whole(task, user, days):
    """Moves a task with everything in it by so many days of the calendar, as somebody has asked
    for. A single task is moved with update_task."""
    net = Network()
    numbers = net.shift_by_days(task.pk, days) if net.begin(task.pk) else set()
    _check_fixed_days(
        numbers, user, None, say("This can't be moved, because the days of a task in it")
    )
    typed, later, teller = {}, [], Teller(user)
    for part in Task.objects.filter(pk__in=numbers).select_related("project", "status", "stretch"):
        node = net.nodes[part.pk]
        typed[part.pk] = node.first
        length = node.days if node.start and node.due else None
        if node.last > part.last_day:  # also when it was dragged to an earlier day, over free days
            later.append(part)
        news = TaskNews(part, user, teller)
        news.tell(_set_values(part, user, {"start": node.start, "due": node.due, "length": length}))
    if not typed:
        return Outcome([])
    _check_moved_whole(later, user)
    net = _settle(user)
    for number, first in typed.items():
        limit = net.earliest(number)
        # What only waits for something that moves along finds its place by itself.
        if limit and first < limit.after and limit.first not in typed.keys() | net.moved:
            raise Refused(_too_early_reason(limit, "start", user))
    notes = _write(net, user, typed=typed)
    return Outcome(list(typed), net.moved - typed.keys(), notes)


def copy_task(original, user):
    """The copy stands next to the original; if a task above that is done already, outside."""
    parent, above = original.parent, original.parent
    while above:
        if above.status.finished:
            parent = None
        above = above.parent
    levels = [[original]]
    while level := [
        sub for task in levels[-1] for sub in task.subtasks.select_related("project", "type")
    ]:
        levels.append(level)
    _check_types(original.project, [task for level in levels for task in level], user)
    copies = {}  # number of the original: its copy
    for level in levels:
        for task in level:
            top = task is original
            copies[task.pk] = _make_task(
                project=task.project,
                parent=parent if top else copies[task.parent_id],
                title=f"Copy of {task.title}"[:TITLE_LENGTH] if top else task.title,
                description=task.description,
                type=task.type,
                priority=task.priority,
                estimate=task.estimate,
                points=task.points,
                client_text=task.client_text,
                created_by=user,
            )
    for number, copy in copies.items():
        watch(copy, user)
        NeededSkill.objects.bulk_create(
            NeededSkill(task=copy, skill_id=skill, level=level)
            for skill, level in NeededSkill.objects.filter(task=number).values_list(
                "skill", "level"
            )
        )
        CheckPoint.objects.bulk_create(
            CheckPoint(task=copy, text=point.text)
            for point in CheckPoint.objects.filter(task=number)
        )
        Value.objects.bulk_create(
            Value(task=copy, field_id=field, raw=raw)
            for field, raw in Value.objects.filter(task=number).values_list("field", "raw")
        )
    _write(_settle(user), user)
    return copies[original.pk]


def delete_task(task, user):
    """The subtasks move up to where the task was. Everything else of it goes into the bin."""
    from .bin import throw_away  # it uses this for bringing back

    if task.milestone and task.milestone.closed:
        raise Refused((None, cannot_leave(task.milestone)))
    if task.hours.exists() or task.clocks.exists():
        raise Refused(
            (
                None,
                say(
                    "{task} can't be deleted, because it has hours, or a clock is running for it. Set it to “cancelled” instead.",
                    task=_name(task),
                ),
            )
        )
    if task.costs.exists():
        raise Refused(
            (
                None,
                say(
                    "{task} can't be deleted, because costs of the project belong to it. Take it out of them first, or set it to “cancelled” instead.",
                    task=_name(task),
                ),
            )
        )
    if task.agenda_points.exists() or hasattr(task, "from_entry"):
        raise Refused(
            (
                None,
                say(
                    "{task} can't be deleted, because it belongs to a meeting: it is on the agenda or comes from the minutes. Set it to “cancelled” instead.",
                    task=_name(task),
                ),
            )
        )
    subtasks = list(task.subtasks.all())
    for subtask in subtasks:
        _set_values(subtask, user, {"parent": task.parent})
    parent = task.parent_id
    throw_away(task, user, [subtask.pk for subtask in subtasks])
    net = _settle(user)
    _new_parents(net, None, parent)
    _write(net, user)
    return net.moved


# Comments. Both return the comment and names as in Outcome.not_told.


def add_comment(task, user, text, for_client=False):
    """for_client: it goes out to the clients who see the task. Otherwise it stays with us, for good."""
    comment = task.comments.create(author=user, text=text, for_client=for_client)
    note(Event.COMMENT, task.project, comment.pk, task.pk)
    comment_written(comment)
    return comment, TaskNews(task, user).tell(comment=comment)


def correct_comment(comment, user, text):
    before, comment.text = comment.text, text
    comment.edited_at = timezone.now()
    comment.save()
    return comment, tell_corrected(comment, user, before)


def not_accepted(task, client, what):
    """A client doesn't accept what is finished. Then it is open again, whatever the steps say, and
    so is everything above it and every milestone that couldn't be closed without it."""
    news, above = TaskNews(task, client), task
    while above:
        if not above.is_open and above.milestone and above.milestone.closed:
            open_milestone(above.milestone)
        above = above.parent
    comment = task.comments.create(author=client, text=what, for_client=True)
    note(Event.COMMENT, task.project, comment.pk, task.pk)
    changes = _set_values(task, client, {"status": Status.objects.get(pk=Status.IN_PROGRESS)})
    _tasks_above(task, client)
    _write(_settle(client), client)
    news.tell(changes, comment)
    return comment


# The order on the boards and in the store. It is nobody's entry in the form of the task, so it
# doesn't count as a new version.

ORDERS = ("board_place", "store_place")


def _last_place(project, order):
    last = Task.objects.filter(project=project).aggregate(last=Max(order))["last"]
    return 1 if last is None else last + 1


def put_last(task, order):
    Task.objects.filter(pk=task.pk).update(**{order: _last_place(task.project, order)})


def put_before(task, other, order):
    """Directly before the other task of the same project."""
    place = Task.objects.values_list(order, flat=True).get(pk=other.pk)
    behind = Task.objects.filter(project=task.project, **{f"{order}__gte": place})
    behind.update(**{order: F(order) + 1})
    Task.objects.filter(pk=task.pk).update(**{order: place})


# Stretches


def start_stretch(stretch):
    if not stretch.is_planned:
        raise Refused((None, say("“{stretch}” has been started already.", stretch=stretch)))
    running = stretch.project.stretches.filter(started_at__isnull=False, finished_at=None).first()
    if running:
        raise Refused(
            (
                None,
                say(
                    "“{running}” is still running. Only one stretch of a project can run at a time.",
                    running=running,
                ),
            )
        )
    stretch.planned = sum(task.points or 0 for task in stretch.tasks.all())
    stretch.started_at = timezone.now()
    stretch.save()


def finish_stretch(stretch, user):
    """What is closed stays. Returns where the open tasks went: a stretch or None for the store,
    and how many they were."""
    if not stretch.is_running:
        raise Refused((None, say("“{stretch}” isn't running.", stretch=stretch)))
    tasks = list(
        stretch.tasks.select_related("project", "status", "stretch").order_by("store_place", "pk")
    )
    stretch.finished = sum(task.points or 0 for task in tasks if task.status.finished)
    stretch.added = added_points(stretch, tasks)
    stretch.finished_at = timezone.now()
    stretch.save()
    following = stretch.project.stretches.filter(started_at=None, first__gt=stretch.last).first()
    left = [task for task in tasks if task.is_open]
    if not following:
        top = Task.objects.filter(project=stretch.project).aggregate(top=Min("store_place"))["top"]
        for place, task in enumerate(left, (top or 0) - len(left)):
            task.store_place = place
    for task in left:
        _set_values(task, user, {"stretch": following})
    return following, len(left)


def delete_stretch(stretch, user):
    """Its tasks go back into the store, each one to its old place."""
    if not stretch.is_planned:
        raise Refused(
            (
                None,
                say(
                    "“{stretch}” has been started, so it can't be deleted any more.",
                    stretch=stretch,
                ),
            )
        )
    for task in stretch.tasks.select_related("project", "status"):
        _set_values(task, user, {"stretch": None})
    stretch.delete()


# Milestones


def change_milestone(milestone, user, values, reason="", move_tasks=False):
    """values: {name of a field of the milestone: new value}. move_tasks: if the day changes, the
    open tasks move by as many days. Returns how many of them moved, and the numbers of the other
    tasks that moved because they follow."""
    old, new = milestone.day, values["day"]
    if new > old and not reason:
        raise Refused(("reason", say("The day gets later. Please give the reason.")))
    for name, value in values.items():
        setattr(milestone, name, value)
    milestone.version += 1
    milestone.save()
    if new == old:
        return 0, set()
    milestone.changes.create(user=user, old=old, new=new, reason=reason)
    return _move_along(milestone, old, user) if move_tasks else (0, set())


def _move_along(milestone, old_day, user):
    """Like a bar on the timeline: the first day moves by so many days of the calendar and then,
    if that is a free day, to the next working day, and the length stays. But who was ready in
    time doesn't get too late only because of free days. Then what follows moves, and what came
    too early because of what it follows waits for that."""
    net, picked = Network(), {}
    try:
        for node in _parts_of(milestone, net):
            first = node.first + (milestone.day - old_day)
            first, length = node.workdays.on_or_after(first), node.days
            last = node.workdays.last_of(first, length)
            if node.last <= old_day and last > milestone.day:
                end = node.workdays.number(node.workdays.on_or_before(milestone.day))
                first = node.workdays.day(end - length + 1)
            node.begin_on(first)
            picked[node.pk] = node
    except OverflowError:
        raise Refused(("day", say("Its tasks would be moved out of the calendar."))) from None
    _settle(user, circle_field="move_tasks", net=net)
    net.moved = {pk for pk in net.moved | picked.keys() if net.nodes[pk].has_moved}
    _check_fixed_days(
        net.moved, user, "move_tasks", say("The tasks can't move along, because days")
    )
    _write(net, user)
    return len(net.moved & picked.keys()), net.moved - picked.keys()


def _parts_of(milestone, net):
    """What moves when the open tasks of a milestone do. For a parent that is what is open in it,
    except what has a milestone of its own."""
    milestones = dict(Task.objects.exclude(milestone=None).values_list("pk", "milestone"))
    found = {}
    waiting = [pk for pk, own in milestones.items() if own == milestone.pk]
    while waiting:
        node = net.nodes[waiting.pop()]
        if node.children:
            waiting += [pk for pk in node.children if milestones.get(pk) in (None, milestone.pk)]
        elif node.is_open and node.first and node.project not in net.archived:
            found[node.pk] = node
    return found.values()


def close_milestone(milestone, user, move_open_to=None):
    """Returns how many tasks were moved to the other milestone."""
    if milestone.closed:
        raise Refused((None, say("“{milestone}” is closed already.", milestone=milestone)))
    left = (
        milestone.tasks.listed().open()
        if not milestone.project.is_template
        else milestone.tasks.open()
    )
    left = list(left.select_related("project", "status", "stretch", "milestone"))
    if left and not move_open_to:
        names = names_of([task.pk for task in left], user)
        raise Refused(
            (
                "move_open_to",
                say(
                    "“{milestone}” can't be closed yet. Still open: {names}. Close them, or choose the milestone to which they should move.",
                    milestone=milestone,
                    names=names,
                ),
            )
        )
    for task in left:
        _check_can_get(task, move_open_to, "move_open_to", user)
        if task.last_day and task.last_day > move_open_to.day:
            raise Refused(
                (
                    "move_open_to",
                    say(
                        "This can't move to “{move_open_to}”, because it ends after {day}: {value}.",
                        move_open_to=move_open_to,
                        day=move_open_to.day,
                        value=names_of([task.pk], user),
                    ),
                )
            )
        _set_values(task, user, {"milestone": move_open_to})
    milestone.closed_at = timezone.now()
    milestone.version += 1
    milestone.save()
    milestone_changed(milestone)
    note(Event.MILESTONE_CLOSED, milestone.project, milestone.pk)
    return len(left)


def open_milestone(milestone):
    if not milestone.closed:
        raise Refused((None, say("“{milestone}” is open already.", milestone=milestone)))
    milestone.closed_at = None
    milestone.version += 1
    milestone.save()
    milestone_changed(milestone)


def cannot_leave(milestone):
    return say(
        "The milestone “{milestone}” is closed, so its tasks can't leave it. A manager can open it again.",
        milestone=milestone,
    )


def _check_can_get(task, milestone, field, user=None):
    if milestone.closed:
        raise Refused(
            (
                field,
                say(
                    "The milestone “{milestone}” is closed, so no tasks can be added to it.",
                    milestone=milestone,
                ),
            )
        )
    if not usable_in(task.project).filter(pk=milestone.pk).exists():
        what = names_of([task.pk], user) if user else say("this task")
        raise Refused(
            (
                field,
                say(
                    "The milestone “{milestone}” can't be used for {what}.",
                    milestone=milestone,
                    what=what,
                ),
            )
        )


def _check_opened(task):
    """In a closed milestone everything is closed."""
    if task.is_open and task.milestone and task.milestone.closed:
        raise Refused(
            (
                "status",
                say(
                    "{task} can't be opened, because its milestone “{milestone}” is closed. A manager can open that again.",
                    task=_name(task),
                    milestone=task.milestone,
                ),
            )
        )


def _milestone_refusals(task, old, old_last, changed):
    """For what somebody has entered: the task as it is now, with the milestone and the last day
    that it had before. What the system moves can end later, then the milestone is in danger."""
    refusals = []
    if task.milestone != old:
        if old and old.closed:
            raise Refused(("milestone", cannot_leave(old)))
        if task.milestone:
            _check_can_get(task, task.milestone, "milestone")
    last = task.last_day
    if not last or (last == old_last and not changed & {"milestone", "parent"}):
        return []
    field = "start" if not task.due else "due"
    if task.milestone and last > task.milestone.day and (last != old_last or task.milestone != old):
        refusals.append((field if last != old_last else "milestone", _too_late(task)))
    if last != old_last or "parent" in changed:
        # Then also a task above ends later; for a cancelled task as soon as it is opened again.
        above = task.parent
        while above:
            if above.milestone and last > above.milestone.day:
                refusals.append((field if last != old_last else "parent", _too_late(above, True)))
            above = above.parent
    return refusals


def _too_late(task, above=False):
    whose = say(", to which {task} above it belongs", task=_name(task)) if above else ""
    return say(
        "The last day can't be after {day}, the day of the milestone “{milestone}”{whose}.",
        day=task.milestone.day,
        milestone=task.milestone,
        whose=whose,
    )


def _check_moved_whole(parts, user):
    """The same for a task that was moved with everything in it: these parts end later now."""
    for part in parts:
        task = part
        while task:
            if task.milestone and part.last_day > task.milestone.day:
                raise Refused(
                    (
                        None,
                        say(
                            "{value} would end after {day}, the day of the milestone “{milestone}”.",
                            value=names_of([part.pk], user),
                            day=task.milestone.day,
                            milestone=task.milestone,
                        ),
                    )
                )
            if task.status_id == Status.CANCELLED:
                break
            task = task.parent


# Planning again, and saved plans


@dataclass
class Move:
    """A task that gets other days."""

    number: int
    old: tuple
    new: tuple
    is_parent: bool


@dataclass
class NewPlan:
    net: Network
    moves: list  # [Move]
    stay: list  # numbers of the tasks whose days are fixed in their status

    @property
    def fingerprint(self):
        """To see whether it is still the same one that somebody has looked at."""
        return salted_hmac("tasks.NewPlan", repr(self.moves)).hexdigest()


def new_plan(project, user):
    """What comes out when the open tasks of the project are planned again. Writes nothing."""
    tasks = project.tasks.open().exclude(start=None, due=None).filter(subtasks=None)
    stay = with_fixed_days(tasks)
    net = _settle(user, plan=project.pk, stay=stay)
    moves = []
    for node, new in net.changed():
        if "start" in new or "due" in new:
            old = node.before["start"], node.before["due"]
            moves.append(Move(node.pk, old, (node.start, node.due), bool(node.children)))
    return NewPlan(net, moves, stay)


def write_plan(plan, user):
    _write(plan.net, user)


def save_plan(project, user, name):
    """What is cancelled isn't planned."""
    plan = SavedPlan.objects.create(project=project, saved_by=user, name=name)
    PlannedTask.objects.bulk_create(
        PlannedTask(plan=plan, number=pk, title=title, start=start, due=due)
        for pk, title, start, due in planned_tasks(project).values_list(
            "pk", "title", "start", "due"
        )
    )
    return plan


def planned_tasks(project):
    return project.tasks.exclude(status=Status.CANCELLED)


# Dependencies


def add_relation(user, kind, first, second, gap=0):
    for task in (first, second):
        if not rights_in(user, task.project).work:
            raise PermissionDenied(
                say(
                    "A dependency needs two tasks that you can change, and you can't change task {number}.",
                    number=task.pk,
                )
            )
    if first == second:
        raise Refused(("other", say("A task can't depend on itself.")))
    _, new = Relation.objects.get_or_create(
        kind=kind, first=first, second=second, defaults={"gap": gap}
    )
    if not new:
        raise Refused(
            ("other", say("This dependency is there already. To change it, remove it first."))
        )
    net = _settle(user, circle_field="other")
    _write(net, user)
    return net.moved


def remove_relation(user, relation):
    """Nothing moves: what followed stays where it is."""
    if not can_remove(user, relation.first.project, relation.second.project):
        raise PermissionDenied(say("Only people who can change both tasks can do that."))
    relation.delete()


def can_remove(user, *projects):
    """Those of the two tasks of a dependency. A task that has to go on doesn't stay tied to one
    in the archive: there it is enough that the person could change it before."""
    rights = [rights_in(user, project) for project in projects]
    return all(one.reads_work for one in rights) and any(one.work for one in rights)


# Watching


def watch(task, *people):
    for person in people:
        if person and person.is_staff:  # a client has a page of their own
            Watcher.objects.get_or_create(task=task, user=person)


# Steps from one status to another


def _find_step(task, user, status, values, own_values, comment):
    """The listed step that the person takes, None if everything is allowed. What counts is the
    type that the task has had until now: the page has offered the steps of that one."""
    rights = rights_in(user, task.project)
    steps = steps_of(task.type_id)
    ways = listed(steps, task.status, status, rights)
    if not ways:
        if not steps or rights.is_admin:
            return None
        raise Refused(("status", _not_allowed(task, steps, status)))
    refusals = [_missing(task, user, rights, step, values, own_values, comment) for step in ways]
    if all(refusals):
        raise Refused(*refusals[0])
    return ways[refusals.index([])]


def _not_allowed(task, steps, status):
    way = say("from “{status}” to “{status_2}”", status=task.status, status_2=status)
    if who(steps, task.status, status):
        return say(
            "Only a manager can take a task of the type “{type}” {way}.", type=task.type, way=way
        )
    return say("A task of the type “{type}” can't go {way}.", type=task.type, way=way)


def _missing(task, user, rights, step, values, own_values, comment):
    """What the step demands and isn't there: [(name of the field in the form, sentence)]"""
    refusals = []
    if step.other_person and task.stays.last().user_id == user.pk:
        refusals.append(
            (
                "status",
                say(
                    "The step to “{new}” needs a different person: it was you who set the task to “{status}”.",
                    new=step.new,
                    status=task.status,
                ),
            )
        )
    if rights.is_admin:
        return refusals
    if step.need_comment and not comment:
        refusals.append(("step_comment", say("The step to “{new}” needs a comment.", new=step.new)))
    if step.builtin and values.get(step.builtin, value_of(task, step.builtin)) is None:
        refusals.append(
            (
                step.builtin,
                say(
                    "For the step to “{new}”, “{LABELS}” has to be filled in.",
                    new=step.new,
                    LABELS=LABELS[step.builtin],
                ),
            )
        )
    if step.own and not _filled_in(task, step.own, own_values):
        if not step.own.seen_by(rights.manage):
            what = say("a field that only managers can see has to be filled in. Please ask one")
        elif step.own.kind == Kind.YES_NO:
            what = say("“{own}” has to be ticked", own=step.own)
        else:
            what = say("“{own}” has to be filled in", own=step.own)
        refusals.append(
            ("status", say("For the step to “{new}”, {what}.", new=step.new, what=what))
        )
    return refusals


def _filled_in(task, own, own_values):
    """A field that the task doesn't have at all can't be demanded. "No" is not filled in: to
    demand a yes/no can only mean yes."""
    own = next(field for field in all_fields() if field == own)
    if not own.applies(task.type_id, task.project_id):
        return True
    raws = dict(task.values.values_list("field", "raw"))
    raws |= {field.pk: raw for field, raw in own_values.items()}
    return bool(read_raw(own, raws, task.type_id, task.project_id))


def _effects(task, status, step, due=None, exception=False):
    """What else changes with the step. Returns the values and sentences for the person. due: the
    last day that the task gets; exception: a manager has a reason to do it without the skills."""
    values, notes = {}, []
    if step and step.give == Step.Give.NOBODY:
        values["assignee"] = None
    elif step and step.give:
        person = task.created_by if step.give == Step.Give.MAKER else step.give_person
        missing = lacking(task, [person], due or task.due)[person.pk]
        if missing and not exception and person != task.assignee:
            notes.append(
                say(
                    "Task {number} was not given to {name}, because a skill is missing: {missing}.",
                    number=task.pk,
                    name=person.name,
                    missing=several(missing, "; "),
                )
            )
        elif person.is_active and rights_in(person, task.project).work:
            values["assignee"] = person
        else:
            notes.append(
                say(
                    "Task {number} was not given to {name}, who can't work in this project any more.",
                    number=task.pk,
                    name=person.name,
                )
                if step.give == Step.Give.MAKER
                else say(
                    "Task {number} was not given to {name}, who can't work in this project.",
                    number=task.pk,
                    name=person.name,
                )
            )
    if step and step.percent is not None and not task.subtasks.exists():
        values["percent"] = step.percent
    if status.pk == Status.DONE:
        values["percent"] = 100
    return values, notes


def _tasks_above(task, user):
    """The task was closed or opened. What the system then does with the tasks above it, whoever
    they belong to and whatever the steps demand. Returns sentences for the person, who has caused
    it and so gets no message about it."""
    notes, above = [], task.parent
    while above:
        if task.is_open:
            if above.is_open:
                break
            status = Status.objects.get(pk=Status.IN_PROGRESS)
        elif above.is_open:
            status = above.type.after_subtasks
            if not status or not _can_go_by_itself(above, status):
                break
        else:  # a cancelled one stays, but the next one may have waited for this as well
            above = above.parent
            continue
        steps = [
            step
            for step in steps_of(above.type_id)
            if (step.old, step.new) == (above.status, status)
        ]
        effects, more = _effects(above, status, steps[0] if steps else None)
        news = TaskNews(above, user)
        changes = _set_values(above, None, {"status": status} | effects)
        _check_opened(above)
        watch(above, effects.get("assignee"))
        news.tell(changes)
        notes += [say("{above} is now “{status}”.", above=_name(above), status=status), *more]
        if above.is_open != task.is_open:
            break
        above = above.parent
    return notes


def _can_go_by_itself(task, status):
    """Its last open subtask is closed, somebody could take the step, and nothing blocks it."""
    level = [task.pk]
    while level:
        rows = Task.objects.filter(parent__in=level).values_list("pk", "status__closed")
        if not all(closed for _, closed in rows):
            return False
        level = [pk for pk, _ in rows]
    blocked = task.relations_in.filter(
        kind=Relation.Kind.BLOCKS, first__status__closed=False, first__project__archived_at=None
    ).exists()
    return bool(who(steps_of(task.type_id), task.status, status)) and not (
        status.finished and (blocked or missing_approvals(task))
    )


# The rules


def fixed_reason(name, status):
    return say(
        "{name}: this can't be changed as long as the task is “{status}”.", name=name, status=status
    )


def _check_fixed(task, values, own_values):
    """For everybody. Only what the system does by itself (steps, sums) goes through."""
    fixed = fixed_fields(task.type_id, task.status_id)
    if not fixed:
        return
    now = dict(task.values.values_list("field", "raw"))
    refusals = [
        (name, fixed_reason(LABELS[name], task.status))
        for name in LABELS
        if name in fixed and name in values and values[name] != value_of(task, name)
    ] + [
        (own.key, fixed_reason(own.name, task.status))
        for own, raw in own_values.items()
        if own.key in fixed
        and own.applies(task.type_id, task.project_id)
        and raw != now.get(own.pk, "")
    ]
    if refusals:
        raise Refused(*refusals)


MOVES = later("Something would have to move that is after this, but its days")


def _check_fixed_days(moved, user, field, what=MOVES):
    """Also no other task can make a fixed day move."""
    if stuck := with_fixed_days(Task.objects.filter(pk__in=moved)):
        raise Refused(
            (
                field,
                say(
                    "{what} are fixed in its present status: {stuck}.",
                    what=what,
                    stuck=names_of(stuck, user),
                ),
            )
        )


def with_fixed_days(tasks):
    """The numbers of those whose days can't be changed in their present status."""
    if not Fixed.objects.filter(builtin__in=("start", "due")).exists():
        return []
    fixed, stuck = {}, []
    for pk, start, due, *kind in tasks.values_list("pk", "start", "due", "type", "status"):
        kind = tuple(kind)
        if kind not in fixed:
            fixed[kind] = fixed_fields(*kind)
        names = fixed[kind]
        if ("start" in names and start) or ("due" in names and due):
            stuck.append(pk)
    return stuck


def _check_types(project, tasks, user):
    """A copy is a new task, and those can't have a type that the project doesn't use any more."""
    unused = set(project.unused_types.all())
    stuck = [task for task in tasks if task.type in unused]
    if stuck:
        names = ", ".join(sorted({f"“{task.type}”" for task in stuck}))
        raise Refused(
            (
                None,
                say(
                    "This can't be copied, because the project doesn't use the type {names} any more: {stuck}.",
                    names=names,
                    stuck=names_of([task.pk for task in stuck], user),
                ),
            )
        )


def _check_parent(task, parent):
    above = parent
    while above:
        if above == task:
            raise Refused(
                (
                    "parent",
                    say("A task can't be its own parent.")
                    if parent == task
                    else say(
                        "Task {number} can't be the parent: it is itself inside this task.",
                        number=parent.pk,
                    ),
                )
            )
        above = above.parent


def _in_the_way(net, task, user):
    """Why the task can't be done yet, or have another status that means finished."""
    word = "done" if task.status_id == Status.DONE else f"“{task.status}”"
    subtasks = [node.pk for node in net.below(task.pk) if node.is_open]
    blockers = net.open_blockers(task.pk)
    refusals = []
    if subtasks:
        names = names_of(sorted(subtasks), user)
        refusals.append(
            (
                "status",
                say(
                    "The task can't be {word} yet. Subtasks still open: {names}.",
                    word=word,
                    names=names,
                ),
            )
        )
    if blockers:
        names = names_of(blockers, user)
        refusals.append(
            (
                "status",
                say(
                    "The task can't be {word} yet. Still open and blocking it: {names}.",
                    word=word,
                    names=names,
                ),
            )
        )
    if approvals := missing_approvals(task):
        names = ", ".join(f"“{one}” ({one.result})" for one in approvals)
        refusals.append(
            (
                "status",
                say(
                    "The task can't be {word} yet. It isn't approved: {names}.",
                    word=word,
                    names=names,
                ),
            )
        )
    return refusals


def _done_above(net, task, field):
    """A finished task has no open subtasks, so it can't get one afterwards either."""
    done = [node.pk for node in net.above(task.pk) if node.finished]
    if not done or not any(node.is_open for node in net.below(task.pk)):
        return []
    top = Task.objects.select_related("status").get(pk=done[-1])
    return [
        (
            field,
            say(
                "{top} is {status} and can't have an open subtask. Open that task again first.",
                top=_name(top),
                status=top.status,
            ),
        )
    ]


def _too_early(net, task, user):
    """Days that somebody typed are refused, not moved."""
    node = net.nodes[task.pk]
    limit = net.earliest(task.pk)
    if limit is None or (node.start, node.due) == (node.before["start"], node.before["due"]):
        return []
    return [_too_early_reason(limit, "start" if task.start else "due", user)]


def _too_early_reason(limit, field, user):
    gap = (
        say(f", with a gap of {{gap}} day{'' if limit.gap == 1 else 's'}", gap=limit.gap)
        if limit.gap
        else ""
    )
    return (
        field,
        say(
            "This is too early: the earliest possible first day is {day}, because it comes after {value}{gap}.",
            day=limit.day,
            value=names_of([limit.first], user),
            gap=gap,
        ),
    )


def _name(task):
    return f"{task.pk} “{task.title}”"


def names_of(numbers, user):
    """Tasks as named in a sentence. Hidden ones are not given away."""
    visible = Task.objects.visible_to(user).in_bulk(numbers[:MANY])
    names = [_name(visible[pk]) for pk in numbers[:MANY] if pk in visible]
    if len(names) < len(numbers[:MANY]):
        names.append(say("a task in a project that you can't see"))
    if len(numbers) > MANY:
        names.append(say("{count} more", count=len(numbers) - MANY))
    return ", ".join(names)


# Working it out and writing it


def _settle(user, circle_field=None, net=None, **plan):
    """net: one in which something was moved already"""
    net = net or Network()
    try:
        net.check_waiting()
        net.moved = {pk for pk in net.settle(**plan) if net.nodes[pk].has_moved}
    except Circle as circle:
        visible = Task.objects.visible_to(user).in_bulk(circle.tasks)
        way = " – ".join(str(pk) if pk in visible else "(hidden)" for pk in circle.tasks)
        raise Refused(
            (
                circle_field,
                say("That would make a circle of tasks that wait for each other: {way}.", way=way),
            )
        ) from None
    except OverflowError:
        raise Refused(
            (None, say("Tasks that follow would be moved behind the year 9999."))
        ) from None
    _check_fixed_days(net.moved, user, circle_field)
    return net


def _new_parents(net, new, old):
    """When a task gets its first subtask or loses the last one, other fields of it can be typed
    than before. A form that is still open must not be saved over that."""
    if new and new != old and len(net.nodes[new].children) == 1:
        net.nodes[new].version += 1
        Task.objects.filter(pk=new).update(version=net.nodes[new].version)
    if old and new != old and not net.nodes[old].children:
        node = net.nodes[old]
        node.version += 1
        days = node.workdays.count(node.start, node.due) if node.start and node.due else 0
        Task.objects.filter(pk=old).update(version=node.version, length=days or None)


def _write(net, user, typed=()):
    """Calculated values don't count as a new version: they can't be typed, so nobody can undo
    them, and the main task of a large project would never stay the same long enough to edit.
    typed: the numbers of tasks to which somebody has just given other days. What is reserved moves
    along; returns sentences about that for the typed ones. For all others see tasks.telling."""
    now, history = timezone.now(), []
    for node, new in net.changed():
        if node.pk in net.moved:
            node.version += 1
        Task.objects.filter(pk=node.pk).update(version=node.version, **new)
        note(Event.TASK_CHANGED, node.project, node.pk)
        history += [
            Change(
                task_id=node.pk,
                user=user,
                at=now,
                version=node.version,
                field=name,
                old=as_text(node.before[name]),
                new=as_text(value),
            )
            for name, value in new.items()
        ]
    Change.objects.bulk_create(history)
    tell_moved(user, history)
    others = {change.task_id for change in history if change.field in ("start", "due")}
    moved, stuck = move_along(others | set(typed))
    return [
        say(
            "{task}: the reservation of “{thing}” moved along, to {days_text}.",
            task=_name(one.task),
            thing=one.thing,
            days_text=one.days_text,
        )
        for one in moved
        if one.task_id in typed
    ] + [to_check_text(one) for one in stuck if one.task_id in typed]


def to_check_text(reservation):
    task, thing, days = reservation.task, reservation.thing, reservation.days_text
    return Warn(
        say(
            "{task}: the reservation of “{thing}” ({days}) has to be checked, because it isn't free on the new days.",
            task=_name(task),
            thing=thing,
            days=days,
        )
    )


def _set_values(task, user, values, own_values=None):
    """user: None for what the system does by itself"""
    changes = []
    status, stretch, was_open = values.get("status", task.status), task.stretch, task.is_open
    if stretch and stretch.is_finished and task.status.closed and not status.closed:
        # Opened again, so it isn't what was finished in that stretch, and has to be planned anew.
        if values.get("stretch", stretch) == stretch:
            values = values | {"stretch": None}
    for field in LABELS:
        if field in values and value_of(task, field) != values[field]:
            old, new = as_text(value_of(task, field)), as_text(values[field])
            changes.append(Change(task=task, user=user, field=field, old=old, new=new))
            setattr(task, "given_to" if field == "assignee" else field, values[field])
    changes += _set_own_values(task, user, own_values or {})
    if changes:
        changed = {change.field for change in changes if not change.own_field}
        if "status" in changed:  # it comes into another column
            task.board_place = _last_place(task.project, "board_place")
        task.version += 1
        task.length = values.get("length", task.length)
        task.save()
        now = timezone.now()
        if changed & {"points", "stretch"}:
            _note_planning(task, now)
        for change in changes:
            change.version, change.at = task.version, now
            if change.field == "status" and not change.own_field:
                task.stays.create(status=task.status, begin=now, user=user)
                Trace.leave(task, now)
        Change.objects.bulk_create(changes)
        if "status" in changed:
            status_changed(task, now)
        note(Event.TASK_CHANGED, task.project, task.pk)
        if was_open and not task.is_open:
            note(Event.TASK_CLOSED, task.project, task.pk)
    return changes


def _set_own_values(task, user, own_values):
    changes = []
    now = dict(task.values.values_list("field", "raw")) if own_values else {}
    for own, raw in own_values.items():
        if now.get(own.pk) == raw:
            continue
        Value.objects.update_or_create(task=task, field=own, defaults={"raw": raw})
        if now.get(own.pk, "") != raw:
            old, new = own.show(now.get(own.pk, "")), own.show(raw)
            changes.append(
                Change(task=task, user=user, field=own.name, own_field=own, old=old, new=new)
            )
    return changes
