"""Asking people for a decision about a task: clients or ours. approvals.services is the only way to
ask, to answer and to find out the result."""

from uuid import uuid4

from django.conf import settings
from django.db import models
from django.utils import timezone

from projects.models import Project
from tasks.models import Task
from workshop.says import later


class Rule(models.TextChoices):
    ALL = "all", later("all")
    ONE = "one", later("one")
    HALF = "more than half", later("more than half")


class Answer(models.TextChoices):
    AGREED = "agreed", later("agreed")
    REFUSED = "refused", later("refused")


class Result(models.TextChoices):
    OPEN = "open", later("open")
    AGREED = "agreed", later("agreed")
    REFUSED = "refused", later("refused")


def _person(**kwargs):
    return models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, **kwargs)


class Approval(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="approvals")
    # Where it was asked. If the task is moved, clients can still answer.
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="+")
    question = models.TextField()
    rule = models.CharField(max_length=20, choices=Rule)
    last_day = models.DateField(null=True)
    without_answer = models.CharField(max_length=10, choices=Answer)  # after the last day
    # The task can't be finished until this is agreed.
    is_condition = models.BooleanField(default=False)
    asked_by = _person(related_name="+")
    asked_at = models.DateTimeField(default=timezone.now)
    # As soon as it is certain it is written down, and never changed.
    result = models.CharField(max_length=10, choices=Result, default=Result.OPEN)
    decided_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ["pk"]

    def __str__(self):
        return self.question

    @property
    def is_open(self):
        return self.result == Result.OPEN


class Vote(models.Model):
    """One of those who were asked, with the answer as soon as there is one"""

    approval = models.ForeignKey(Approval, on_delete=models.CASCADE, related_name="votes")
    user = _person(related_name="votes")
    answer = models.CharField(max_length=10, choices=Answer, blank=True)
    reason = models.TextField(blank=True)
    at = models.DateTimeField(null=True)
    by_time = models.BooleanField(default=False)  # the last day was over without an answer

    class Meta:
        ordering = ["user__name", "user__email"]
        constraints = [
            models.UniqueConstraint(fields=["approval", "user"], name="one_vote_per_person")
        ]


def _random_path(file, filename):
    return f"{uuid4()}"


class ApprovalFile(models.Model):
    approval = models.ForeignKey(Approval, on_delete=models.CASCADE, related_name="files")
    file = models.FileField(upload_to=_random_path)
    name = models.CharField(max_length=255)
    size = models.PositiveBigIntegerField()

    class Meta:
        ordering = ["pk"]
