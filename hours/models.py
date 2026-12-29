"""Hours that people have worked. hours.services is the only way to change an entry, because it
knows the rules and writes down what was changed; hours.clock is for the running clocks."""

from django.conf import settings
from django.db import models
from django.db.models import Q

from projects.models import Project
from tasks.models import Task
from workshop.says import SaidField, later

from .amounts import DAY, show


def person(**options):
    return models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, **options)


class WorkKind(models.Model):
    """Planning, craft, travel ... It is never deleted, because entries can have it."""

    name = models.CharField(max_length=100)
    active = models.BooleanField(default=True)  # False: taken out, can't be chosen any more

    class Meta:
        ordering = ["pk"]

    def __str__(self):
        return self.name


class Entry(models.Model):
    """What one person has worked on one task on one day, in one go."""

    # A task with hours can't be deleted, see tasks.services.
    task = models.ForeignKey(Task, on_delete=models.PROTECT, related_name="hours")
    user = person(related_name="hours")
    day = models.DateField()
    minutes = models.PositiveIntegerField()
    kind = models.ForeignKey(WorkKind, on_delete=models.PROTECT, related_name="+")
    note = models.CharField(max_length=500, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["-day", "-pk"]
        indexes = [models.Index(fields=["user", "day"])]
        constraints = [
            models.CheckConstraint(
                condition=Q(minutes__gte=1, minutes__lte=DAY), name="more_than_nothing_in_a_day"
            )
        ]

    @property
    def time(self):
        return show(self.minutes)


class EntryChange(models.Model):
    """An entry was made, changed or deleted. Written once, never touched again. Like in the
    history of a task, the values are kept as the text that people saw."""

    class What(models.TextChoices):
        ENTERED = "entered", later("entered")
        CHANGED = "changed", later("changed")
        DELETED = "deleted", later("deleted")

    at = models.DateTimeField(auto_now_add=True)
    user = person(related_name="+")  # who did it
    # Whose entry it is. If a manager gives it from one person to another: the first of the two
    # who isn't the manager.
    person = person(related_name="+")
    what = models.CharField(max_length=20, choices=What)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="+")
    number = models.BigIntegerField()  # of the task, which can be deleted by now
    title = models.CharField(max_length=250)
    old = SaidField(blank=True)
    new = SaidField(blank=True)

    class Meta:
        ordering = ["-pk"]


class Clock(models.Model):
    """Runs from pressing "start" to pressing "stop"; then it becomes an entry."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="clock"
    )
    task = models.ForeignKey(Task, on_delete=models.PROTECT, related_name="clocks")
    started_at = models.DateTimeField()


class SheetRow(models.Model):
    """Somebody wants this task in the sheet of this week, also as long as it has no hours."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    monday = models.DateField()
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "monday", "task"], name="one_row_per_task")
        ]


class Month(models.Model):
    """What has happened to the month of a person. As long as there is none, it is open."""

    OPEN, HANDED_IN, APPROVED = "open", later("handed in"), "approved"

    user = person(related_name="months")
    first = models.DateField()  # its first day
    handed_in_at = models.DateTimeField(null=True)
    approved_at = models.DateTimeField(null=True)
    # Who has approved it or given it back
    judge = person(null=True, related_name="+")
    reason = models.TextField(blank=True)  # why it was given back
    round = models.PositiveIntegerField(default=0)  # how often it was handed in

    class Meta:
        ordering = ["first"]
        constraints = [
            models.UniqueConstraint(fields=["user", "first"], name="one_month_per_person"),
            models.CheckConstraint(
                condition=Q(approved_at=None) | Q(handed_in_at__isnull=False),
                name="handed_in_before_approved",
            ),
        ]

    @property
    def state(self):
        if self.approved_at:
            return self.APPROVED
        return self.HANDED_IN if self.handed_in_at else self.OPEN


class WeekHours(models.Model):
    """How much somebody has to work in a week, from this day until the next one of these."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="week_hours"
    )
    valid_from = models.DateField()
    minutes = models.PositiveIntegerField()

    class Meta:
        ordering = ["valid_from"]
        constraints = [
            models.UniqueConstraint(fields=["user", "valid_from"], name="one_setting_per_day")
        ]

    @property
    def time(self):
        return show(self.minutes)
