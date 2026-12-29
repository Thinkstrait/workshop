"""What has happened, put together from what the parts of the application write down anyway. So a
page can never show something else than the things themselves, and it shows only what the person
sees there.

Each source gives its newest rows; the page puts them together."""

from dataclasses import dataclass, field
from datetime import datetime
from itertools import groupby

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from custom.models import all_fields
from documents.access import Shelf
from documents.models import Judgement, State
from meetings.models import Happening
from people.models import User
from projects.access import managed_projects
from projects.models import Project
from tasks.models import Attachment, Change, Comment, Task
from topics.models import Reply, Topic
from wiki.access import Wiki
from wiki.models import Version as PageVersion
from workshop.says import say, shown

LONGEST = 300  # characters of a text


@dataclass
class Row:
    at: datetime
    kind: str
    who: str
    what: str
    title: str
    address: str
    project: Project | None = None  # None: the firm
    details: list = field(default_factory=list)

    @property
    def day(self):
        return timezone.localdate(self.at)


def short(text):
    text = " ".join(text.split())
    return text if len(text) <= LONGEST else f"{text[:LONGEST].rstrip()} …"


class Scope:
    """What the page is about: one project or everything, as one person sees it"""

    def __init__(self, user, projects, whole_firm):
        """projects: a query of projects that the person sees"""
        self.user, self.projects, self.whole_firm = user, projects, whole_firm

    # Each part: a query with everything that this person may see. The name of the person in it is
    # in PERSON below.

    def tasks(self):
        return Task.objects.filter(project__in=self.projects)

    def changes(self):
        """Without the fields that are only for managers"""
        found = Change.objects.filter(task__project__in=self.projects)
        hidden = [own.pk for own in all_fields() if own.hidden]
        if not hidden:
            return found
        seen = Q(own_field=None) | ~Q(own_field__in=hidden)
        return found.filter(seen | Q(task__project__in=managed_projects(self.user)))

    def attachments(self):
        return Attachment.objects.filter(task__project__in=self.projects)

    def comments(self):
        return Comment.objects.filter(task__project__in=self.projects)

    def topics(self):
        return Topic.objects.filter(project__in=self.projects)

    def replies(self):
        return Reply.objects.filter(topic__project__in=self.projects)

    def versions(self):
        """[(query, query of what was decided about them)], for the documents of each project. Who
        can't work there only sees that a version was released, not the way to it."""
        with_documents = self.projects.filter(documents__isnull=False).distinct()
        found = []
        for project in with_documents:
            shelf = Shelf(self.user, project)
            there = list(shelf.documents().values_list("pk", flat=True))
            for i in range(0, len(there), 5000):  # a query can't have any number of them
                versions = shelf.versions().filter(document__in=there[i : i + 5000])
                judgements = Judgement.objects.filter(version__in=versions)
                if not shelf.rights.reads_work:
                    judgements = judgements.filter(state=State.RELEASED)
                found.append((versions, judgements))
        return found

    def pages(self):
        of_project = Q(page__project__in=self.projects)
        firm = Q(page__project=None) if self.whole_firm else Q(pk__in=())
        return PageVersion.objects.filter(of_project | firm)

    def happenings(self):
        return Happening.objects.filter(meeting__project__in=self.projects)

    def people(self):
        """The members, and everybody who has done something that this person sees"""
        parts = [
            self.projects.values_list("members__user", flat=True),
            self.tasks().values_list("created_by", flat=True),
            self.changes().values_list("user", flat=True),
            self.attachments().values_list("added_by", flat=True),
            self.comments().values_list("author", flat=True),
            self.topics().values_list("author", flat=True),
            self.replies().values_list("author", flat=True),
            self.pages().values_list("user", flat=True),
            self.happenings().values_list("user", flat=True),
        ]
        for versions, judgements in self.versions():
            parts.append(versions.values_list("uploaded_by", flat=True))
            parts.append(judgements.values_list("user", flat=True))
        numbers = {pk for part in parts for pk in part.order_by().distinct()}
        return User.objects.filter(pk__in=numbers - {None})


def _newest(query, time, count, person, field, *related):
    if person:
        query = query.filter(**{field: person})
    return query.select_related(*related).order_by(f"-{time}", "-pk")[:count]


# The sources. Each one: (scope, person or None, how many) -> rows


def _tasks(scope, person, count):
    for task in _newest(scope.tasks(), "created_at", count, person, "created_by", "project", "created_by"):  # fmt: skip
        yield _on_task(task, task.created_at, task.created_by.name, say("New task"))


def _on_task(task, at, who, what, details=(), kind="task"):
    address = reverse("task", args=[task.pk])
    title = f"{task.pk} {task.title}"
    return Row(at, kind, who, what, title, address, task.project, list(details))


def _changes(scope, person, count):
    """What was saved together is one row."""
    found = scope.changes()
    if person:
        found = found.filter(user=person)
    found = found.select_related("task__project", "user", "own_field")
    found = found.order_by("-at", "task_id", "pk").iterator(chunk_size=500)
    for number, (_, group) in enumerate(groupby(found, lambda one: (one.at, one.task_id, one.user_id))):  # fmt: skip
        if number == count:
            break
        group = list(group)
        details = [
            f"{one.label}: {short(one.old_here) or say('nothing')} → {short(one.new_here) or say('nothing')}"
            for one in group
        ]
        yield _on_task(group[0].task, group[0].at, group[0].who, say("Changed"), details)


def _attachments(scope, person, count):
    for one in _newest(scope.attachments(), "added_at", count, person, "added_by", "task__project", "added_by"):  # fmt: skip
        yield _on_task(one.task, one.added_at, one.added_by.name, say("New file"), [one.name])


def _comments(scope, person, count):
    for one in _newest(scope.comments(), "created_at", count, person, "author", "task__project", "author"):  # fmt: skip
        row = _on_task(one.task, one.created_at, one.author.name, say("Comment"), [short(one.text)], "comment")  # fmt: skip
        row.address += f"#comment-{one.pk}"
        yield row


def _topics(scope, person, count):
    for one in _newest(scope.topics(), "at", count, person, "author", "project", "author"):
        address = reverse("topic", args=[one.project.key, one.pk])
        yield Row(one.at, "comment", one.author.name, say("New topic"), one.title, address, one.project, [short(one.text)])  # fmt: skip


def _replies(scope, person, count):
    for one in _newest(scope.replies(), "at", count, person, "author", "topic__project", "author"):
        topic = one.topic
        address = reverse("topic", args=[topic.project.key, topic.pk]) + f"#reply-{one.pk}"
        yield Row(one.at, "comment", one.author.name, say("Reply"), topic.title, address, topic.project, [short(one.text)])  # fmt: skip


def _versions(scope, person, count):
    for versions, judgements in scope.versions():
        for one in _newest(versions, "uploaded_at", count, person, "uploaded_by", "document__project", "uploaded_by"):  # fmt: skip
            what = (
                say("New document")
                if one.number == 1
                else say("New version {number}", number=one.number)
            )
            details = [short(one.note)] if one.note else []
            yield _on_document(one, one.uploaded_at, one.uploaded_by.name, what, details)
        for one in _newest(judgements, "at", count, person, "user", "version__document__project", "user"):  # fmt: skip
            what = say("Version {number} {text}", number=one.version.number, text=one.text)
            details = [short(one.reason)] if one.reason else []
            yield _on_document(one.version, one.at, one.user.name, what, details)


def _on_document(version, at, who, what, details):
    document = version.document
    address = reverse("document", args=[document.pk])
    return Row(at, "document", who, what, document.title, address, document.project, details)


def _pages(scope, person, count):
    for one in _newest(scope.pages(), "at", count, person, "user", "page__project", "user"):
        what = say("New page") if one.number == 1 else say("Changed")
        address = Wiki(scope.user, one.page.project, None).page_address(one.page)
        details = [one.note] if one.note else []
        yield Row(one.at, "page", one.user.name, what, one.page.title, address, one.page.project, details)  # fmt: skip


def _meetings(scope, person, count):
    for one in _newest(scope.happenings(), "at", count, person, "user", "meeting__project", "user"):
        meeting = one.meeting
        title = f"{meeting.title}, {shown(meeting.day)}"
        address = reverse("meeting", args=[meeting.pk])
        yield Row(one.at, "meeting", one.user.name, one.text, title, address, meeting.project)


SOURCES = {
    "task": [_tasks, _changes, _attachments],
    "comment": [_comments, _topics, _replies],
    "document": [_versions],
    "page": [_pages],
    "meeting": [_meetings],
}


def newest(scope, count, person=None, kind=""):
    """The rows, the newest first"""
    kinds = [kind] if kind else SOURCES
    rows = [row for one in kinds for source in SOURCES[one] for row in source(scope, person, count)]
    rows.sort(key=lambda row: row.at, reverse=True)
    return rows[:count]
