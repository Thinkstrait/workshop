"""What people can do, and what a task asks for"""

from django.conf import settings
from django.db import models

from tasks.models import Task
from workshop.says import say

LEVELS = [1, 2, 3]


class Skill(models.Model):
    name = models.CharField(max_length=100)

    class Meta:
        ordering = ["name", "pk"]

    def __str__(self):
        return self.name


class PersonSkill(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="skills"
    )
    skill = models.ForeignKey(Skill, on_delete=models.CASCADE, related_name="people")
    level = models.PositiveSmallIntegerField()
    valid_until = models.DateField(null=True, blank=True)  # and on that day; None: it never ends

    class Meta:
        ordering = ["user__name", "user__email", "skill__name", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["user", "skill"], name="each_skill_once"),
            models.CheckConstraint(condition=models.Q(level__in=LEVELS), name="level_1_to_3"),
        ]


class NeededSkill(models.Model):
    """Only somebody with at least this level can do the task."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="needed_skills")
    skill = models.ForeignKey(Skill, on_delete=models.PROTECT, related_name="tasks")
    level = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["skill__name", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["task", "skill"], name="needed_once"),
            models.CheckConstraint(
                condition=models.Q(level__in=LEVELS), name="needed_level_1_to_3"
            ),
        ]

    def __str__(self):
        return say("{skill} (at least {level})", skill=self.skill, level=self.level)
