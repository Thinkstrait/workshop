"""Status reports: how a manager sees a project, with the figures of that moment. reports.services is
the only way to change one; as soon as it is published, nothing changes it any more."""

from django.conf import settings
from django.db import models
from django.db.models import F
from django.utils import timezone

from hours.amounts import in_minutes, show
from projects.models import Project
from workshop.amounts import show_money
from workshop.says import later

OLD = 35  # days; a report that is older than this is marked


class Colour(models.TextChoices):
    """From the best to the worst"""

    GREEN = "green", later("green")
    YELLOW = "yellow", later("yellow")
    RED = "red", later("red")

    @property
    def rank(self):
        return list(Colour).index(self)


ASPECTS = ["time", "money", "quality"]


def trend(before, now):
    before, now = Colour(before).rank, Colour(now).rank
    return "same" if before == now else "better" if now < before else "worse"


def _colour(**kwargs):
    return models.CharField(max_length=10, choices=Colour, **kwargs)


def _person(**kwargs):
    return models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", **kwargs
    )


class Report(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="reports")

    # What the manager writes
    time = _colour()
    money = _colour()
    quality = _colour()
    why_better = models.TextField(blank=True)  # than what was suggested
    text = models.TextField(blank=True)
    next_steps = models.TextField(blank=True)

    # What the system adds, see reports.figures. It isn't worked out again later. What is about money
    # is only for managers, and so is the suggested colour.
    figures_at = models.DateTimeField()
    suggested_time = _colour()
    suggested_money = _colour()
    progress = models.PositiveSmallIntegerField()  # percent
    open_tasks = models.PositiveIntegerField()
    late_tasks = models.PositiveIntegerField()
    finished_tasks = models.PositiveIntegerField()
    minutes_used = models.PositiveBigIntegerField()
    hours_estimated = models.DecimalField(max_digits=16, decimal_places=2)
    milestone_name = models.CharField(max_length=200, blank=True)
    milestone_day = models.DateField(null=True)
    budget_cents = models.PositiveBigIntegerField()  # 0: there is none
    forecast_cents = models.PositiveBigIntegerField()

    written_by = _person()
    published_by = _person(null=True)
    published_at = models.DateTimeField(null=True)  # None: a draft
    version = models.PositiveIntegerField(default=1)

    class Meta:
        # The drafts on top, then the newest first
        ordering = [F("published_at").desc(nulls_first=True), "-pk"]
        indexes = [models.Index(fields=["project", "published_at"])]

    @property
    def is_draft(self):
        return self.published_at is None

    @property
    def state(self):
        return "draft" if self.is_draft else "published"  # a word for the pages, too

    @property
    def colours(self):
        """[(name of the aspect, its colour)]"""
        return [(aspect, getattr(self, aspect)) for aspect in ASPECTS]

    @property
    def age(self):
        """In days, since it was published"""
        return max((timezone.localdate() - timezone.localdate(self.published_at)).days, 0)

    @property
    def old(self):
        return self.age > OLD

    @property
    def hours_used(self):
        return show(self.minutes_used)

    @property
    def estimated_text(self):
        """Like on the page of a task"""
        return show(in_minutes(self.hours_estimated))

    @property
    def budget(self):
        return show_money(self.budget_cents)

    @property
    def forecast(self):
        return show_money(self.forecast_cents)
