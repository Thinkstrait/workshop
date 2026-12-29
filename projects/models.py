from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q

from people.models import Team
from workshop.says import later


class Role(models.TextChoices):
    MANAGER = "manager", later("manager")
    WORKER = "worker", later("worker")
    READER = "reader", later("reader")


# Those who can change tasks, and to whom a task can be given.
WORKING_ROLES = [Role.MANAGER, Role.WORKER]


# As in date.isoweekday
WEEKDAYS = [
    ("1", later("Monday")),
    ("2", later("Tuesday")),
    ("3", later("Wednesday")),
    ("4", later("Thursday")),
    ("5", later("Friday")),
    ("6", later("Saturday")),
    ("7", later("Sunday")),
]


class Holiday(models.Model):
    """A day on which no project works."""

    day = models.DateField(unique=True)
    name = models.CharField(max_length=100)

    class Meta:
        ordering = ["day"]


class Project(models.Model):
    key = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    public = models.BooleanField(default=False)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    # The days of the week on which it works, see WEEKDAYS and projects.workdays. At least one.
    works_on = models.CharField(max_length=7, default="12345")
    # For new invoices. Like all about money only for managers; see money.models.
    surcharge = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal(0))  # percent
    tax = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal(19))  # percent
    client_address = models.TextField(blank=True)
    # New projects are made from it. Nobody works in it, so it is in no list, see projects.access.
    is_template = models.BooleanField(default=False)
    # Since when it is in the archive: then it can only be read. See projects.archive.
    archived_at = models.DateTimeField(null=True)
    cleaned_at = models.DateTimeField(
        null=True
    )  # its comments, files and persons are gone, see keep
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)  # of the fields above
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name", "key"]

    def __str__(self):
        return f"{self.name} ({self.key})"

    @property
    def archived(self):
        return self.archived_at is not None


# Those that are worked on
LISTED = Q(is_template=False, archived_at=None)
# The same for something that belongs to a task
OF_LISTED = Q(task__project__is_template=False, task__project__archived_at=None)


class Membership(models.Model):
    """A role that somebody was given on their own. Who has which role in the end is in Member."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships"
    )
    role = models.CharField(max_length=20, choices=Role)

    class Meta:
        ordering = ["user__name", "user__email"]
        constraints = [
            models.UniqueConstraint(fields=["project", "user"], name="one_role_per_project")
        ]


class TeamRole(models.Model):
    """A whole team is a member: everybody in it has this role, for as long as they are in it."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="team_roles")
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="roles")
    role = models.CharField(max_length=20, choices=Role)

    class Meta:
        ordering = ["team__name", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["project", "team"], name="one_role_per_team")
        ]


class Member(models.Model):
    """Everybody who has a role in a project, on their own or through teams; if there are several,
    the highest one. It can only be read: the database works it out from Membership, TeamRole and
    the people of the teams (a view, see the migration 0004_teams)."""

    project = models.ForeignKey(Project, on_delete=models.DO_NOTHING, related_name="members")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.DO_NOTHING, related_name="member_of"
    )
    role = models.CharField(max_length=20, choices=Role)

    class Meta:
        managed = False
        ordering = ["user__name", "user__email"]
