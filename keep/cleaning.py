"""Removing comments, files and persons from projects that were finished long ago.

What was done, when and for how much stays: tasks, days, hours, costs, invoices. Hours still belong to
the person who has worked them, because they are in that person's month as well, but the project doesn't
show any more who that was. All other persons are replaced by one that is called "removed person"."""

from dataclasses import dataclass
from datetime import date, timedelta

from django.apps import apps
from django.db import transaction
from django.utils import timezone

from approvals.models import ApprovalFile, Vote
from clients.models import Access, Door
from dashboards.models import Block
from documents.models import Document, Folder, Version
from hooks.models import Hook
from hours.models import Entry
from hours.report import NOBODY
from imports.models import Import
from inbox.models import Message, Mute, Wanted
from inbox.tell import tell_owner
from meetings.models import Entry as MinutesEntry
from meetings.models import Participant, Point
from money.models import Rate
from people.models import Kind, User
from privacy.scrub import Scrubber
from projects.models import Member, Membership, Project, TeamRole
from protocol.book import note
from protocol.models import Kind as Entered
from screens.models import Screen
from tables.models import SavedTable
from tasks.models import Attachment, BinnedTask, Comment, SavedView, Task, Watcher
from topics.models import Reply, Topic
from wiki.models import PageFile
from workshop.says import say

from .models import Announced, KeepRule

DAYS_BEFORE = 7  # that the administrator has between the message and the removal
# Rows that belong to a person and only look at a project, or that the law wants to be kept
THEIRS = {
    Entry, Rate, SavedView, SavedTable, Block, Screen, Hook, Member, Membership, TeamRole, Message,
    Mute, Wanted,
}  # fmt: skip


def years_after(day, years):
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # the 29th of February, or after the year 9999
        return day.replace(year=min(day.year + years, date.max.year), day=28)


def due_projects(today=None):
    """Those whose time is over and that still have something to remove"""
    rule, today = KeepRule.now(), today or timezone.localdate()
    if rule.years is None:
        return []
    found = Project.objects.exclude(archived_at=None).filter(cleaned_at=None)
    found = found.exclude(pk__in=rule.excluded.all()).order_by("key")
    return [
        one
        for one in found
        if years_after(timezone.localdate(one.archived_at), rule.years) <= today
    ]


# What would go


@dataclass
class Goes:
    project: Project
    comments: int
    files: int
    persons: int


def what_goes(project):
    counts = [_count(sources(project)) for sources in (_comments, _files)]
    return Goes(project, *counts, len(_persons(project)))


def _count(queries):
    return sum(query.count() for query in queries)


def _comments(project):
    return [
        Comment.objects.filter(task__project=project),
        Topic.objects.filter(project=project),
        Reply.objects.filter(topic__project=project),
    ]


def _files(project):
    return [
        Attachment.objects.filter(task__project=project),
        Version.objects.filter(document__project=project),
        PageFile.objects.filter(page__project=project),
        ApprovalFile.objects.filter(approval__project=project),
    ]


def _ways():
    """{model: how to get from its rows to their project}, for all that belong to a project"""
    ways, waiting = {Project: "pk"}, [Project]
    while waiting:
        target = waiting.pop(0)
        for model in apps.get_models():
            if model in ways or model in THEIRS or not model._meta.managed:
                continue
            for field in model._meta.concrete_fields:
                if field.is_relation and field.related_model is target:
                    ways[model] = (
                        field.name if target is Project else f"{field.name}__{ways[target]}"
                    )
                    waiting.append(model)
                    break
    return ways


def _to_people(model):
    return [
        field
        for field in model._meta.concrete_fields
        if field.is_relation and field.related_model is User
    ]


def _persons(project):
    """The numbers of all people who are named in the project, also of its members"""
    found = set(project.members.values_list("user", flat=True))
    for model, way in _ways().items():
        for field in _to_people(model):
            found |= set(
                model._base_manager.filter(**{way: project.pk}).values_list(
                    field.attname, flat=True
                )
            )
    found |= set(Entry.objects.filter(task__project=project).values_list("user", flat=True))
    return (
        found
        - {None}
        - set(User.objects.filter(name=NOBODY, left_at__isnull=False).values_list("pk", flat=True))
    )


# Removing it


def _nobody():
    """Stands wherever there has to be a person"""
    person, _ = User.objects.get_or_create(
        email="removed-person@former.invalid",
        defaults={
            "name": NOBODY,
            "kind": Kind.NAME,
            "is_active": False,
            "left_at": timezone.now(),
            "password": "!",
        },
    )
    return person


def remove(project, actor):
    """Call it inside a transaction, and clean_up() after it. actor: None if it happens by itself"""
    ways, nobody = _ways(), _nobody()
    _delete_files(project)
    Topic.objects.filter(project=project).update(solution=None)
    for query in reversed(_comments(project)):
        query.delete()
    for model in (Membership, TeamRole, Access, Import, BinnedTask, Message, Mute, Wanted):
        model.objects.filter(project=project).delete()
    Watcher.objects.filter(task__project=project).delete()
    Vote.objects.filter(approval__project=project).delete()
    Participant.objects.filter(meeting__project=project).delete()
    Point.objects.filter(meeting__project=project).update(presenter=None, presenter_guest="")
    MinutesEntry.objects.filter(point__meeting__project=project).update(
        person=None, person_guest=""
    )
    Task.objects.filter(project=project).update(assignee=None)
    Door.objects.filter(project=project).update(report_to=None, public_form=False)
    everybody = User.objects.exclude(pk=nobody.pk)
    rows = lambda model: (
        model._base_manager.filter(**{ways[model]: project.pk}) if model in ways else None
    )
    Scrubber(everybody, lambda person: NOBODY).everywhere(rows)
    for model in ways:
        for field in _to_people(model):
            rows(model).exclude(**{field.name: None}).update(**{field.name: nobody})
    Project.objects.filter(pk=project.pk).update(cleaned_at=timezone.now())
    Announced.objects.filter(project=project).delete()
    note(
        Entered.SETTINGS,
        actor,
        say("Removed comments, files and persons from the project {key}", key=project.key),
    )


def _delete_files(project):
    names = [name for query in _files(project) for name in query.values_list("file", flat=True)]
    names += [name for one in BinnedTask.objects.filter(project=project) for name in one.files]
    storage = Attachment._meta.get_field("file").storage
    for query in _files(project):
        if query.model is not Version:
            query.delete()
    Document.objects.filter(project=project).delete()  # with their versions
    for folder in Folder.objects.filter(project=project).order_by("-pk"):
        folder.delete()
    transaction.on_commit(lambda: [storage.delete(name) for name in names])


# By itself


def daily(today):
    """Tells the administrator what will go, and removes it some days later. Returns how many
    projects were cleaned."""
    projects = due_projects(today)
    Announced.objects.exclude(project__in=projects).delete()
    announced = dict(Announced.objects.values_list("project", "day"))
    new = [project for project in projects if project.pk not in announced]
    if new:
        day = today + timedelta(days=DAYS_BEFORE)
        Announced.objects.bulk_create(Announced(project=project, day=day) for project in new)
        keys = ", ".join(project.key for project in new)
        tell_owner(
            User.objects.get(is_admin=True),
            say(
                "Comments, files and persons of these projects will be removed on {day}: {keys}. To keep something, exclude the project before that on the page “Keep”.",
                day=day,
                keys=keys,
            ),
            keep=True,
        )
    over = [project for project in projects if announced.get(project.pk, date.max) <= today]
    for project in over:
        remove(project, None)
    return len(over)
