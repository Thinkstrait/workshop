"""A task made or changed by a program. It goes through the forms of the pages, so the rules are the
same; only the names of the fields are others."""

import json
from contextlib import contextmanager

from django.http import Http404

from custom.models import Kind, Status, TaskType, find
from people.models import User
from projects.access import open_project, rights_in
from tasks.changing import open_task
from tasks.fields import entries_of, key_of
from tasks.forms import EditTaskForm, TaskForm
from tasks.models import Priority, Task
from tasks.services import ChangedMeanwhile, Refused, create_task, update_task
from tasks.views import changes_since

from . import shown
from .sent import loose_text_of, only, read_json, text_of, whole_number

TEXTS = ("title", "description", "type", "status", "priority", "start", "due")
NUMBERS = ("estimate", "percent", "parent")
VALUES = (*TEXTS, "assignee", *NUMBERS, "fields", "reference")
NOT_CHANGED = ("number", "project")
LONGEST_REFERENCE = 200


def read(number):
    return Task.objects.select_related("project", "type", "status", "assignee").get(pk=number)


def as_json(user, task):
    return shown.tasks([task], lambda project: rights_in(user, project).reads_all)[0]


def person_with(email, people=None):
    people = User.objects.staff() if people is None else people
    return people.filter(email=email.strip().lower()).first()


def make(user, given):
    """Returns the task and whether it is new"""
    names = ("project", *VALUES, "comment")
    only(given, names, "a new task")
    key = text_of(given, "project")
    if not key:
        raise Refused(("project", "project: say in which project, by its key."))
    try:
        project, rights = open_project(user, key)
    except Http404:
        raise NoProject(key) from None
    rights.require_work()
    reference = _reference(given)
    if reference:
        old = Task.objects.filter(project=project, reference=reference).first()
        if old:
            return read(old.pk), False

    status = Status.objects.get(pk=Status.NEW)
    if given.get("status"):
        status = _find_status(given)
    entries = _entries(given, user)
    if not entries.get("type"):
        entries["type"] = TaskType.objects.exclude(unused_in=project).first().name
    entries.setdefault("priority", Priority.NORMAL.value)
    if "description" not in entries:
        kind = find(TaskType.objects.all(), entries["type"])
        entries["description"] = kind.text if kind else ""
    blank = TaskForm(project=project, manage=rights.manage, initial={"type": entries["type"]})
    entries |= _own_entries(given.get("fields"), blank, blank.type)
    entries.pop("status", None)
    form = TaskForm(entries, project=project, manage=rights.manage)
    names = _names(form)
    _check(form, names)
    comment = text_of(given, "comment").strip()
    with own_names(names):
        values = form.cleaned_data | {"reference": reference}
        task, _ = create_task(user, project, values, form.own_values)
        if status.pk != Status.NEW or comment:
            task = read(task.pk)
            update_task(task, user, task.version, {"status": status}, comment=comment)
    return read(task.pk), True


def change(user, number, given):
    task, rights = open_task(user, number)
    rights.require_work()
    only(given, ("version", *NOT_CHANGED, *VALUES, "comment", "skill_reason"), "a task")
    seen = whole_number(
        given, "version", "version: send the version of the task that you have read, so that "
        "nothing is overwritten."
    )  # fmt: skip
    if changes_since(task, seen, rights) is not None:
        raise ChangedMeanwhile

    # What is sent back just as it was read is no change, whatever the form would say to it.
    now = read_json(json.dumps(as_json(user, task)))
    for name in NOT_CHANGED:
        if name in given and str(given[name]).casefold() != str(now[name]).casefold():
            raise Refused((name, f"{name}: this can't be changed here."))
    changed = {
        name: value
        for name, value in given.items()
        if name in VALUES and name != "fields" and value != now[name]
    }
    sent_fields = given.get("fields")
    if isinstance(sent_fields, dict):
        sent_fields = {
            name: value
            for name, value in sent_fields.items()
            if name not in now["fields"] or value != now["fields"][name]
        }
    entries = _entries(changed, user)
    if "status" in entries:
        _find_status(changed)
    blank = EditTaskForm(task=task, rights=rights)
    kind = find(blank.types, entries.get("type", "")) or task.type
    entries |= _own_entries(sent_fields, blank, kind)
    names = _names(blank)
    for name in entries:
        if name in blank.locked:
            raise Refused((names.get(name, name), blank.locked[name]))
    entries |= {
        "step_comment": text_of(given, "comment"), "skill_reason": text_of(given, "skill_reason"),
    }  # fmt: skip
    if entries["skill_reason"] and "skill_reason" not in blank.fields:
        raise Refused(
            ("skill_reason", "skill_reason: only for a manager, if the task needs a skill.")
        )
    form = EditTaskForm(
        entries_of(task) | {"version": task.version} | entries, task=task, rights=rights
    )
    _check(form, names)
    values = form.cleaned_data
    values.pop("version")
    comment, reason = values.pop("step_comment"), values.pop("skill_reason", "")
    if "reference" in changed:
        values["reference"] = reference = _reference(changed)
        taken = Task.objects.filter(project=task.project, reference=reference).exclude(pk=task.pk)
        if reference and taken.exists():
            raise Refused(
                ("reference", f"reference: task {taken.first().pk} has “{reference}” already.")
            )
    with own_names(names):
        update_task(task, user, task.version, values, form.own_values, comment, reason)
    return read(task.pk)


class NoProject(Exception):
    """There is none with this key, or it is hidden from the person."""


def _reference(given):
    reference = loose_text_of(given, "reference").strip()
    if len(reference) > LONGEST_REFERENCE:
        raise Refused(("reference", f"reference: at most {LONGEST_REFERENCE} characters, please."))
    if "\0" in reference:
        raise Refused(("reference", "reference: a character in it isn't allowed."))
    return reference


def _find_status(given):
    statuses = list(Status.objects.all())
    found = find(statuses, text_of(given, "status"))
    if not found:
        raise Refused(("status", f"status: possible are {', '.join(map(str, statuses))}."))
    return found


def _entries(given, user):
    """As the form of a task wants them, without the administrator's fields"""
    entries = {name: text_of(given, name) for name in TEXTS if name in given}
    for name in NUMBERS:
        if name in given:
            entries[name] = loose_text_of(given, name)
    if "assignee" in given:
        email = text_of(given, "assignee").strip()
        person = user if email == "me" else person_with(email) if email else None
        entries["assignee"] = key_of(person) if person or not email else "unknown"
    return entries


def _own_entries(given, form, kind):
    """kind: the type that the task has or gets"""
    if given is None:
        return {}
    if not isinstance(given, dict):
        raise Refused(("fields", 'fields: this must be an object, like {"Colour": "red"}.'))
    entries = {}
    by_name = {own.name.casefold(): own for own in form.own}
    for name, value in given.items():
        own = by_name.get(name.casefold())
        if not own or not own.in_type(kind.pk):
            possible = ", ".join(own.name for own in form.own if own.in_type(kind.pk)) or "none"
            raise Refused(
                (
                    name[:100],
                    f"A {kind} in this project has no field “{name[:100]}”. Possible: {possible}.",
                )
            )
        if own.calculated:
            raise Refused((own.name, f"{own.name}: this is calculated and can't be entered."))
        if isinstance(value, bool):
            if own.kind != Kind.YES_NO:
                raise Refused((own.name, f"{own.name}: this can't be true or false."))
            value = "yes" if value else "no"
        entries[own.key] = loose_text_of({own.name: value}, own.name)
    return entries


# The other way round: what the forms and services call a field, as programs know it


def _names(form):
    return {own.key: own.name for own in form.own} | {"step_comment": "comment"}


def _check(form, names):
    if not form.is_valid():
        raise Refused(*_reasons(form, names))


def _reasons(form, names):
    for name, errors in form.errors.items():
        for reason in errors:
            yield None if name == "__all__" else names.get(name, name), reason


@contextmanager
def own_names(names):
    """Around a service: what it refuses gets the names that programs know."""
    try:
        yield
    except Refused as refusal:
        raise Refused(*((names.get(name, name), why) for name, why in refusal.reasons)) from None
