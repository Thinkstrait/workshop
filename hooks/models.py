"""Other systems that are told when something happens. hooks.note writes down what there is to tell,
hooks.sending sends it."""

from secrets import token_hex
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from projects.models import Project
from workshop.says import later, say


class Event(models.TextChoices):
    TASK_MADE = "task made", later("task made")
    TASK_CHANGED = "task changed", later("task changed")
    TASK_CLOSED = "task closed", later("task closed")
    COMMENT = "comment", later("comment")
    MILESTONE_CLOSED = "milestone closed", later("milestone closed")
    INVOICE_ISSUED = "invoice issued", later("invoice issued")


# So many failures in a row, and it is switched off.
MOST_FAILURES = 20


def new_secret():
    return token_hex(32)


class Hook(models.Model):
    # It sends what this person can see, and only as long as they manage the project.
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="hooks"
    )
    address = models.CharField(max_length=1000)
    # None: for everything, only for the administrator
    project = models.ForeignKey(Project, null=True, on_delete=models.CASCADE, related_name="hooks")
    events = models.JSONField(default=list)
    # Readable, because every message is signed with it
    secret = models.CharField(max_length=64, default=new_secret)
    is_on = models.BooleanField(default=True)
    failures = models.PositiveIntegerField(default=0)  # in a row
    made_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["pk"]

    @property
    def state(self):
        return "on" if self.is_on else "off"


class Sent(models.Model):
    """A message to another system, before and after it is sent."""

    class State(models.TextChoices):
        WAITING = "waiting", later("waiting")
        ARRIVED = "arrived", later("arrived")
        GIVEN_UP = "given up", later("given up")

    hook = models.ForeignKey(Hook, on_delete=models.CASCADE, related_name="sent")
    # So that a receiver can notice if it gets the same one twice
    number = models.UUIDField(default=uuid4, unique=True)
    event = models.CharField(max_length=20, choices=Event)
    # Like "task 12". What is about the same thing arrives in the order in which it happened.
    about = models.CharField(max_length=40)
    thing = models.PositiveBigIntegerField()  # number of the task, comment, milestone or invoice
    at = models.DateTimeField(default=timezone.now)
    # Exactly what is signed and sent, also when it is sent again. Empty: not written yet
    body = models.TextField(blank=True)
    state = models.CharField(max_length=10, choices=State, default=State.WAITING)
    attempts = models.PositiveIntegerField(default=0)
    by_hand = models.BooleanField(default=False)  # sent again: then also while the hook is off
    next_at = models.DateTimeField(default=timezone.now)
    tried_at = models.DateTimeField(null=True)
    status = models.PositiveIntegerField(null=True)  # of the last answer; None: there was none
    problem = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-pk"]
        indexes = [
            models.Index(
                fields=["hook", "about", "id"], condition=Q(state="waiting"), name="hooks_waiting"
            ),
            models.Index(fields=["hook", "-id"], name="hooks_newest"),
        ]

    @property
    def about_text(self):
        kind, _, number = self.about.partition(" ")
        kinds = {"task": say("task"), "milestone": say("milestone"), "invoice": say("invoice")}
        return f"{kinds[kind]} {number}"
