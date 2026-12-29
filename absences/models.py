"""Days on which people are away. absences.services is the only way to enter and to judge them."""

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from workshop.says import later, say


class Why(models.TextChoices):
    HOLIDAY = "holiday", later("holiday")
    TRAINING = "training", later("training")
    SICK = "sick", later("sick")


class State(models.TextChoices):
    """Only holidays have to be approved; everything else counts at once."""

    WAITING = "waiting", later("waiting")
    APPROVED = "approved", later("approved")
    REFUSED = "refused", later("refused")
    COUNTS = "counts", later("counts")


class AbsenceQuerySet(models.QuerySet):
    def counting(self):
        """Those on which the person really is away"""
        return self.filter(state__in=[State.APPROVED, State.COUNTS])

    def between(self, first, last):
        return self.filter(first__lte=last, last__gte=first)


class Absence(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="absences"
    )
    first = models.DateField()
    last = models.DateField()
    why = models.CharField(max_length=20, choices=Why)
    half = models.BooleanField(default=False)  # half a day on each of the days
    state = models.CharField(max_length=20, choices=State)
    # Who has approved or refused it
    judge = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )

    objects = AbsenceQuerySet.as_manager()

    class Meta:
        ordering = ["first", "pk"]
        indexes = [models.Index(fields=["user", "last"])]
        constraints = [
            models.CheckConstraint(
                condition=Q(last__gte=F("first")), name="absence_ends_after_begin"
            )
        ]

    @property
    def halves(self):
        """How many halves of a day it takes from each of its days"""
        return 1 if self.half else 2

    @property
    def days_text(self):
        first, last = say("{day}", day=self.first), say("{day}", day=self.last)
        days = first if first == last else say("{first} to {last}", first=first, last=last)
        return say("{days}, half days", days=days) if self.half else days
