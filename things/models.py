"""Things that are reserved for tasks: a crane, two vans ..."""

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from tasks.models import Task
from workshop.says import say


class Thing(models.Model):
    name = models.CharField(max_length=100)
    how_many = models.PositiveIntegerField()  # 0: there is none any more

    class Meta:
        ordering = ["name", "pk"]

    def __str__(self):
        return self.name


class Reservation(models.Model):
    """One of the things, for all these days. On no day are there more of them than there are
    things; that is also so for those that have to be checked."""

    thing = models.ForeignKey(Thing, on_delete=models.PROTECT, related_name="reservations")
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="reservations")
    first = models.DateField()
    last = models.DateField()
    # The days of the task to which those above belong. When the task has others, it has moved.
    task_start = models.DateField(null=True)
    task_due = models.DateField(null=True)
    # The task has moved, but on its new days the thing wasn't free: these are still the old ones.
    to_check = models.BooleanField(default=False)
    made_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["first", "pk"]
        indexes = [models.Index(fields=["thing", "last"])]
        constraints = [
            models.CheckConstraint(
                condition=Q(last__gte=F("first")), name="reservation_ends_after_begin"
            )
        ]

    @property
    def days_text(self):
        first, last = say("{day}", day=self.first), say("{day}", day=self.last)
        return first if first == last else say("{first} to {last}", first=first, last=last)
