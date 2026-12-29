"""Making many tasks from others: for a copy of a project, a part of a template, and a task that
comes back. Copying one task with the button is services.copy_task.

Whoever calls it says what is different in the copies; the rest is the same everywhere: a new task
is new, at 0 percent, and has no comments, files, hours or history."""

from dataclasses import dataclass, field
from datetime import timedelta

from custom.models import LONGEST_TEXT, Kind, all_fields
from people.models import User
from projects.access import teams_that_work, workers_of
from projects.workdays import workdays_of
from skills.models import NeededSkill
from workshop.says import say

from .models import CheckPoint, Relation, Task, Value
from .services import Refused, _make_task, _settle, _write, watch

TITLE_LENGTH = Task._meta.get_field("title").max_length
CHECK_LENGTH = CheckPoint._meta.get_field("text").max_length


class Days:
    """Moves days so that the earliest one falls on the first day. By days of the calendar, so a
    Monday stays a Monday if the first day is the right one; then a task that would begin on a free
    day begins on the next working day, and keeps its length in working days."""

    def __init__(self, project, target, earliest, first_day):
        self.old, self.new = workdays_of(project), workdays_of(target)
        self.by = first_day - earliest if earliest else timedelta(0)

    def of_task(self, task):
        """(first day, last day, length)"""
        try:
            if task.start and task.due:
                length = task.length or max(self.old.count(task.start, task.due), 1)
                start = self.new.on_or_after(task.start + self.by)
                return start, self.new.last_of(start, length), length
            one = [day and self.new.on_or_after(day + self.by) for day in (task.start, task.due)]
            return *one, None
        except OverflowError:
            raise Refused(
                ("first_day", say("The tasks would be moved out of the calendar."))
            ) from None

    def of_day(self, day):
        try:
            return day + self.by
        except OverflowError:
            raise Refused(("first_day", say("It would be moved out of the calendar."))) from None


def earliest_of(tasks, more=()):
    return min(
        [d for task in tasks for d in (task.start, task.due) if d] + list(more), default=None
    )


class People:
    """Who can keep a task in a project: somebody who works there and can sign in, and a team that
    works there."""

    def __init__(self, project):
        self.people = set(workers_of(project).values_list("pk", flat=True))
        self.teams = {team.pk for team in teams_that_work([project.pk]).get(project.pk, ())}

    def can_have(self, who):
        return who is not None and who.pk in (self.people if isinstance(who, User) else self.teams)


@dataclass
class Copies:
    by_number: dict = field(default_factory=dict)  # {number of the original: its copy}
    # {number of the copy: the person who isn't in it}, because they can't have it
    without: dict = field(default_factory=dict)
    moved: set = field(default_factory=set)  # other tasks that moved: they follow


def in_order(tasks):
    """The tasks as somebody has written them, so their copies get numbers in the same order"""
    return sorted(tasks, key=lambda task: task.pk)


def with_subtasks(task):
    """The task and all in it, at any depth"""
    found, level = [], [task]
    while level:
        found += level
        level = list(Task.objects.filter(parent__in=level).select_related(*_WITH))
    return found


def tasks_of(project):
    return list(project.tasks.select_related(*_WITH))


_WITH = ("project", "type", "status", "assignee", "team", "milestone")


def make_copies(
    originals, user, project, days_of, *, under=None, text=lambda text: text, milestones=None,
    keep_places=False, **values,
):  # fmt: skip
    """originals: tasks with everything of tasks_of; those above them that aren't among them don't
    matter. days_of: a function like Days.of_task. under: the task of the project under which they
    come. text: what is to become of every text. milestones: {number of an old one: the new one}.
    values: other fields for all of the new tasks. Call it inside a transaction."""
    result, people = Copies(), People(project)
    numbers = {task.pk for task in originals}
    parents = {task.parent_id for task in originals}
    for task in in_order(originals):
        title = checked(text(task.title), TITLE_LENGTH, "title")
        start, due, length = (None, None, None) if task.pk in parents else days_of(task)
        who = task.given_to if people.can_have(task.given_to) else None
        copy = _make_task(
            project=project,
            title=title,
            description=text(task.description),
            type=task.type,
            priority=task.priority,
            given_to=who,
            start=start,
            due=due,
            length=length,
            estimate=None if task.pk in parents else task.estimate,
            points=task.points,
            client_text=text(task.client_text),
            milestone=(milestones or {}).get(task.milestone_id),
            created_by=user,
            **values,
        )
        result.by_number[task.pk] = copy
        if task.given_to and not who:
            result.without[copy.pk] = task.given_to
        watch(copy, copy.assignee)
    for task in originals:
        copy = result.by_number[task.pk]
        copy.parent = result.by_number[task.parent_id] if task.parent_id in numbers else under
        places = {"board_place": task.board_place, "store_place": task.store_place}
        Task.objects.filter(pk=copy.pk).update(
            parent=copy.parent, **(places if keep_places else {})
        )
    _copy_parts(result.by_number, project, text)
    net = _settle(user, circle_field="under")
    new = {copy.pk for copy in result.by_number.values()}
    if under and new.issuperset(net.nodes[under.pk].children):  # other fields can be typed now
        net.nodes[under.pk].version += 1
        Task.objects.filter(pk=under.pk).update(version=net.nodes[under.pk].version)
    # How the new ones hang together isn't a change of theirs, so it isn't in their history.
    for node, values in list(net.changed()):
        if node.pk in new:
            Task.objects.filter(pk=node.pk).update(**values)
            node.before |= values
    net.moved -= new
    _write(net, user)
    result.moved = net.moved
    for copy in result.by_number.values():
        copy.refresh_from_db()
    return result


def checked(text, most, what):
    """A text in which words were replaced can be too long for its place."""
    if len(text) > most:
        raise Refused(
            (
                None,
                say(
                    "The {what} “{text}…” gets too long: at most {most} characters, please.",
                    what=what,
                    text=text[:60],
                    most=most,
                ),
            )
        )
    return text


def _copy_parts(copies, project, text):
    fields = {own.pk: own for own in all_fields() if own.in_project(project.pk)}
    texts = {pk for pk, own in fields.items() if own.kind == Kind.TEXT}
    originals = list(copies)
    CheckPoint.objects.bulk_create(
        CheckPoint(
            task=copies[point.task_id], text=checked(text(point.text), CHECK_LENGTH, "point")
        )
        for point in CheckPoint.objects.filter(task__in=originals).order_by("pk")
    )
    NeededSkill.objects.bulk_create(
        NeededSkill(task=copies[needed.task_id], skill_id=needed.skill_id, level=needed.level)
        for needed in NeededSkill.objects.filter(task__in=originals).order_by("pk")
    )
    Value.objects.bulk_create(
        Value(
            task=copies[value.task_id],
            field_id=value.field_id,
            raw=checked(text(value.raw), fields[value.field_id].longest or LONGEST_TEXT, "text")
            if value.field_id in texts
            else value.raw,
        )
        for value in Value.objects.filter(task__in=originals).order_by("pk")
        if value.field_id in fields
    )
    Relation.objects.bulk_create(
        Relation(
            kind=relation.kind,
            first=copies[relation.first_id],
            second=copies[relation.second_id],
            gap=relation.gap,
        )
        for relation in Relation.objects.filter(first__in=originals, second__in=originals).order_by(
            "pk"
        )
    )
