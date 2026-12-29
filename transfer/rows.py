"""What belongs to a project when it is taken out, and how a row becomes JSON and a row again.

It is a list of tables: how their fields are written follows from the fields themselves, so a field
that is added to one of them later is taken along without anybody thinking of it. What isn't in the
list stays here; the page says so.

Numbers in the file are those of the server from which it comes. transfer.bring gives new ones."""

from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from boards.models import Board, Column
from documents import models as documents
from documents.access import Tree
from hours.models import Entry, EntryChange
from projects.models import Member
from tasks import models as tasks
from topics.models import Reply, Topic
from wiki import models as wiki
from workshop.says import say

FORMAT = 1


@dataclass(frozen=True)
class Table:
    model: type
    of: object  # function: the query for a project
    # Relations to rows that come later, or to the same table: they are set at the end.
    later: tuple = ()
    left_out: tuple = ()  # fields that aren't taken along: afterwards they are empty
    file: bool = False  # it has a file, in .file

    @property
    def label(self):
        return self.model._meta.label

    @property
    def fields(self):
        return [
            one
            for one in self.model._meta.concrete_fields
            if not one.primary_key and one.name not in self.left_out
        ]


def _milestones(project):
    """Also those of projects around it to which its tasks belong. They become its own."""
    used = tasks.Task.objects.filter(project=project).exclude(milestone=None).values("milestone")
    return tasks.Milestone.objects.filter(Q(project=project) | Q(pk__in=used))


def _documents(project):
    """Without what is in the bin"""
    gone = [folder.pk for folder in Tree(project).folders.values() if folder.gone]
    found = documents.Document.objects.filter(project=project, deleted_at=None)
    return found.exclude(folder__in=gone)


def _folders(project):
    gone = [folder.pk for folder in Tree(project).folders.values() if folder.gone]
    return documents.Folder.objects.filter(project=project).exclude(pk__in=gone)


def _in_tasks(model, **more):
    return lambda project: model.objects.filter(task__project=project, **more)


IN_BIN = ("deleted_at", "deleted_by")

TABLES = [
    Table(tasks.Milestone, _milestones),
    Table(tasks.MilestoneChange, lambda p: tasks.MilestoneChange.objects.filter(
        milestone__in=_milestones(p))),
    Table(tasks.Stretch, lambda p: p.stretches.all()),
    Table(tasks.Repeat, lambda p: tasks.Repeat.objects.filter(tasks__project=p).distinct()),
    Table(Board, lambda p: p.boards.all()),
    Table(Column, lambda p: Column.objects.filter(board__project=p)),
    Table(tasks.Task, lambda p: p.tasks.all(), later=("parent",)),
    Table(tasks.Value, _in_tasks(tasks.Value)),
    Table(tasks.Stay, _in_tasks(tasks.Stay)),
    Table(tasks.Planning, _in_tasks(tasks.Planning)),
    Table(tasks.CheckPoint, _in_tasks(tasks.CheckPoint)),
    Table(tasks.Watcher, _in_tasks(tasks.Watcher)),
    Table(tasks.Relation, lambda p: tasks.Relation.objects.filter(
        first__project=p, second__project=p)),
    Table(tasks.Change, _in_tasks(tasks.Change)),
    Table(tasks.Comment, _in_tasks(tasks.Comment)),
    Table(tasks.Attachment, _in_tasks(tasks.Attachment), file=True),
    Table(tasks.Trace, lambda p: tasks.Trace.objects.filter(
        project=p, number__in=p.tasks.values("pk"))),
    Table(tasks.SavedPlan, lambda p: p.saved_plans.all()),
    Table(tasks.PlannedTask, lambda p: tasks.PlannedTask.objects.filter(
        plan__project=p, number__in=p.tasks.values("pk"))),
    Table(Entry, _in_tasks(Entry)),
    Table(EntryChange, lambda p: EntryChange.objects.filter(
        project=p, number__in=p.tasks.values("pk"))),
    Table(wiki.Page, lambda p: wiki.Page.objects.filter(project=p), later=("parent",)),
    Table(wiki.OldName, lambda p: wiki.OldName.objects.filter(project=p)),
    Table(wiki.Version, lambda p: wiki.Version.objects.filter(page__project=p)),
    Table(wiki.PageFile, lambda p: wiki.PageFile.objects.filter(page__project=p),
          left_out=("picture_type",), file=True),
    Table(documents.Folder, _folders, later=("parent",), left_out=IN_BIN),
    Table(documents.Document, _documents,
          left_out=(*IN_BIN, "reserved_by", "reserved_at")),
    Table(documents.Version, lambda p: documents.Version.objects.filter(
        document__in=_documents(p)), left_out=("picture_type", "fingerprint"), file=True),
    Table(documents.Judgement, lambda p: documents.Judgement.objects.filter(
        version__document__in=_documents(p))),
    Table(Topic, lambda p: p.topics.all(), later=("solution",)),
    Table(Reply, lambda p: Reply.objects.filter(topic__project=p)),
]  # fmt: skip


def members_of(project):
    """[(number of the person, role)]: also through teams, because those aren't taken along"""
    return list(Member.objects.filter(project=project).order_by("user").values_list("user", "role"))


# One row


def as_row(table, one):
    """{name of the field: text, number, list or nothing}"""
    row = {"pk": one.pk}
    for column in table.fields:
        value = getattr(one, column.attname)
        if isinstance(column, models.FileField):
            row[column.name] = None  # where it is in the ZIP file, see transfer.take
        elif value is None or isinstance(value, (bool, int, str, list, dict)):
            row[column.name] = value
        else:
            row[column.name] = column.value_to_string(one)
    return row


class Damaged(Exception):
    """The file isn't what it says. The text of it is a sentence."""


def value_of(column, value):
    """The other way round. The file can come from anywhere, so everything is checked."""
    if value is None:
        if not column.null:
            raise Damaged(
                say(
                    "In it, “{name}” is missing in {label}.",
                    name=column.name,
                    label=column.model._meta.label,
                )
            )
        return None
    try:
        value = column.to_python(value)
        column.run_validators(value)
    except (ValidationError, TypeError, ValueError, OverflowError):
        value = _WRONG
    if value is _WRONG or (
        column.choices and value != "" and value not in dict(column.flatchoices)
    ):
        raise Damaged(
            say(
                "In it, “{name}” is wrong in {label}.",
                name=column.name,
                label=column.model._meta.label,
            )
        )
    return value


_WRONG = object()


@dataclass
class Numbers:
    """{number in the file: the thing here}, for each kind of thing"""

    found: dict = field(default_factory=dict)

    def put(self, model, old, new):
        self.found.setdefault(model, {})[old] = new

    def get(self, model, old):
        return self.found.get(model, {}).get(old) if old is not None else None
