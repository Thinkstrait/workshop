"""A dashboard for each person, put together from blocks. Nothing that a block shows is kept: see
dashboards.blocks."""

from django.conf import settings
from django.db import models

from projects.models import Project
from workshop.says import later


class Kind(models.TextChoices):
    MY_TASKS = "my tasks", later("my tasks")
    LATE = "late tasks", later("late tasks")
    VIEW = "saved view", later("saved view")
    BY_STATUS = "tasks by status", later("tasks by status")
    BY_PERSON = "tasks by person", later("tasks by person")
    BY_TYPE = "tasks by type", later("tasks by type")
    HOURS = "hours", later("hours")
    BUDGET = "budget", later("budget")
    MILESTONES = "milestones", later("milestones")
    STRETCH = "stretch", later("stretch")
    ACTIVITY = "activity", later("activity")


class Dashboard(models.Model):
    """It is made when its person adds the first block."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="dashboard"
    )
    # Everybody who sees one of these projects can look at it.
    shared_with = models.ManyToManyField(Project, related_name="dashboards")


class Block(models.Model):
    dashboard = models.ForeignKey(Dashboard, on_delete=models.CASCADE, related_name="blocks")
    kind = models.CharField(max_length=20, choices=Kind)
    # None: about all projects that whoever looks at it sees
    project = models.ForeignKey(Project, null=True, on_delete=models.CASCADE, related_name="+")
    # The name of a saved view, as its owner knows it. A view can be saved anew under its name.
    view = models.CharField(max_length=100, blank=True)
    place = models.PositiveIntegerField()  # only which one is smaller means something

    class Meta:
        ordering = ["place", "pk"]
