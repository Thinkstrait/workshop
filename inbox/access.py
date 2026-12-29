"""Which of their messages somebody can still see. Whoever loses access to a project, a task or a
document doesn't see the old messages about it any more, and they don't count either."""

from collections import defaultdict

from django.db.models import Q
from django.utils import timezone

from documents.access import Shelf
from hours.models import Month
from hours.months import only_judged_by
from projects.access import visible_projects
from projects.models import Project

from .models import Message, Reason


def visible_messages(user):
    """Without those that are put away until a later day"""
    found = Message.objects.filter(user=user, later_day=None)
    found = found.filter(Q(project=None) | Q(project__in=visible_projects(user)))
    # For a task, the project decides. The others are few, and looked at one by one.
    others = found.exclude(document=None, month=None).order_by()
    documents, months = defaultdict(set), set()
    for project, document, month in others.values_list("project", "document", "month").distinct():
        if document:
            documents[project].add(document)
        else:
            months.add(month)
    if tables := _hidden_tables(user, found):
        found = found.exclude(pk__in=tables)
    if documents:
        found = found.exclude(document__in=_hidden_documents(user, documents))
    if months:
        found = found.exclude(month__in=_hidden_months(user, months))
    return found


def _hidden_tables(user, messages):
    """The figures of a saved table, if projects are counted in it that the person doesn't see now"""
    tables = list(messages.filter(reason=Reason.REPORT).values_list("pk", "figures_of"))
    if not tables:
        return []
    visible = set(visible_projects(user).values_list("pk", flat=True))
    return [pk for pk, projects in tables if not visible.issuperset(projects)]


def _hidden_documents(user, by_project):
    hidden = set()
    for project in Project.objects.filter(pk__in=by_project):
        there = Shelf(user, project).documents().values_list("pk", flat=True)
        hidden |= by_project[project.pk] - set(there)
    return hidden


def _hidden_months(user, numbers):
    months = Month.objects.in_bulk(numbers)
    return numbers - {month.pk for month in only_judged_by(user, months.values())}


def mark_read(messages):
    """What is put away stays unread for its day."""
    unread = messages.filter(read_at=None, later_day=None)
    if unread.exists():  # otherwise nobody has to wait for the database
        unread.update(read_at=timezone.now())
