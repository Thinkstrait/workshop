from django.db import models

from custom.models import Status
from projects.models import Project
from workshop.says import later


class Lanes(models.TextChoices):
    NONE = "none", later("none")
    PERSON = "person", later("person")
    PRIORITY = "priority", later("priority")
    TYPE = "type", later("type")


class Board(models.Model):
    """How somebody wants to see the tasks of a project. The cards aren't kept here: they are the
    tasks, and their order is theirs (Task.board_place), so it is the same on all boards."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="boards")
    name = models.CharField(max_length=100)
    lanes = models.CharField(max_length=10, choices=Lanes, default=Lanes.NONE)
    # The one of the running stretch. It always has all statuses, only its limits are kept; it
    # is made when somebody sets the first one.
    for_stretch = models.BooleanField(default=False)

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["project"], condition=models.Q(for_stretch=True), name="one_stretch_board"
            )
        ]

    def __str__(self):
        return self.name


class Column(models.Model):
    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name="columns")
    status = models.ForeignKey(Status, on_delete=models.PROTECT, related_name="+")
    position = models.PositiveIntegerField(default=0)
    # So many cards at most, None: as many as you like
    limit = models.PositiveIntegerField(null=True)

    class Meta:
        ordering = ["position", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["board", "status"], name="status_once_on_a_board")
        ]
