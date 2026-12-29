"""Files with tasks. imports.reading reads them, imports.apply makes and changes tasks from them,
imports.undo takes that back."""

from django.conf import settings
from django.db import models
from django.utils import timezone

from projects.models import Project


class Import(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="imports")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=255)  # of the file
    text = models.TextField(blank=True)  # what is in it, until it is brought in
    at = models.DateTimeField(default=timezone.now)
    done_at = models.DateTimeField(null=True)  # None: only uploaded until now
    undone_at = models.DateTimeField(null=True)
    undone_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    new = models.PositiveIntegerField(default=0)  # how many tasks
    changed = models.PositiveIntegerField(default=0)
    left_out = models.PositiveIntegerField(default=0)  # lines with errors
    # What is needed to take it back, see imports.undo
    before = models.JSONField(default=dict)

    class Meta:
        ordering = ["-pk"]
