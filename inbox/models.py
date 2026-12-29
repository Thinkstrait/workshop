"""What the application tells people. inbox.tell writes the messages, inbox.daily those that come
once a day; inbox.access decides which of them somebody can still see."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from documents.models import Document
from hooks.models import Hook
from hours.models import Month
from meetings.models import Meeting
from projects.models import Project
from tasks.models import Task
from workshop.says import SaidJSONField, later


class Reason(models.TextChoices):
    """Why somebody gets a message, the most important reason first: if there are several for the
    same thing, that one counts."""

    MENTIONED = "mentioned", later("mentioned")
    GIVEN = "given to me", later("given to me")
    WAITING = "waiting for me", later("waiting for me")
    WATCHED = "watched", later("watched")
    LATE = "late", later("late")
    DUE_TOMORROW = "due tomorrow", later("due tomorrow")
    NEW_PROJECT = "new project", later("new project")
    SUMMARY = "summary", later("summary")
    REPORT = "report", later("report")
    ACCOUNT = "my account", later("my account")  # can't be switched off
    KEEP = "finished projects", later("finished projects")  # nor this one


# What also goes to the person who stands in for somebody
COPIED = {Reason.GIVEN, Reason.WAITING}


def _owner(**kwargs):
    return models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, **kwargs)


def _about(model):
    return models.ForeignKey(model, null=True, on_delete=models.CASCADE, related_name="+")


class Message(models.Model):
    """It has no title: that is read from the thing itself, for those who may still see it."""

    user = _owner(related_name="messages")
    reason = models.CharField(max_length=20, choices=Reason)
    # What it is about: a task, a document, a meeting, the month of a person, a hook to another system,
    # or else the project. All but a month and a hook belong to a project. A saved table has .figures instead, and only sometimes a
    # project.
    project = _about(Project)
    task = _about(Task)
    document = _about(Document)
    meeting = _about(Meeting)
    month = _about(Month)
    hook = _about(Hook)
    # Who has caused it. None: the time that has passed
    actor = _owner(null=True, related_name="+")
    # The numbers of the people for whom this person stands in, if it was meant for them
    instead_of = models.JSONField(default=list)
    own = models.BooleanField(default=True)  # False: it is only a copy for them

    # What has happened
    is_change = models.BooleanField(default=False)  # later changes can come into the same message
    changes = SaidJSONField(default=list)  # of a task: [[name of the field, old, new]]
    comments = models.JSONField(default=list)  # numbers of comments
    lines = SaidJSONField(default=list)  # other sentences
    # Of a saved table as it was on that day, see tables.table.Table.figures; and the numbers of the
    # projects that are counted in it
    figures = SaidJSONField(null=True)
    figures_of = models.JSONField(default=list)

    begun_at = models.DateTimeField(default=timezone.now)
    at = models.DateTimeField(default=timezone.now)  # when something was last added; the order
    # The day for which it was made, see inbox.daily: with that by hand it needn't be today.
    day = models.DateField()
    read_at = models.DateTimeField(null=True)  # None: unread
    later_day = models.DateField(null=True)  # put away until this day

    class Meta:
        ordering = ["-at", "-pk"]
        indexes = [
            models.Index(fields=["user", "read_at"]),
            models.Index(fields=["actor", "begun_at"]),
        ]


class Wanted(models.Model):
    """Whether somebody wants messages for a reason. Where there is none, it is yes."""

    user = _owner(related_name="+")
    reason = models.CharField(max_length=20, choices=Reason)
    # None: in general. One for a project counts more.
    project = models.ForeignKey(Project, null=True, on_delete=models.CASCADE, related_name="+")
    wanted = models.BooleanField()

    class Meta:
        ordering = ["project__key", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "reason", "project"], name="wanted_once_per_project"
            ),
            models.UniqueConstraint(
                fields=["user", "reason"], condition=Q(project=None), name="wanted_once_in_general"
            ),
        ]


class Mute(models.Model):
    """Until this day, and also on it, nothing comes from the project except mentions."""

    user = _owner(related_name="+")
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="+")
    until = models.DateField()

    class Meta:
        ordering = ["project__key"]
        constraints = [models.UniqueConstraint(fields=["user", "project"], name="muted_once")]


class StandIn(models.Model):
    """The person who gets copies for somebody else, from the first to the last day."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="stand_in"
    )
    person = _owner(related_name="stands_in_for")
    first = models.DateField()
    last = models.DateField()


class Told(models.Model):
    """Something that is only told once, also when the message is gone by now."""

    key = models.CharField(max_length=100, unique=True)


class DailyRun(models.Model):
    """On this day the daily work was done by itself."""

    day = models.DateField(primary_key=True)
