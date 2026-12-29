from django.conf import settings
from django.db import models
from django.db.models.functions import Coalesce

from projects.models import Project


def _author():
    return models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")


class TopicQuerySet(models.QuerySet):
    def for_list(self):
        """The pinned ones first, and in both parts those on top that were answered last. A topic
        without an answer counts from when it was asked, so that a new question isn't overlooked."""
        found = self.annotate(
            replies_count=models.Count("replies"), answered=models.Max("replies__at")
        )
        return found.annotate(latest=Coalesce("answered", "at")).order_by(
            "-pinned", "-latest", "-pk"
        )


class Topic(models.Model):
    """Something that is talked about in a project."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="topics")
    title = models.CharField(max_length=200)
    text = models.TextField()
    author = _author()
    at = models.DateTimeField(auto_now_add=True)
    pinned = models.BooleanField(default=False)
    closed = models.BooleanField(default=False)  # nobody replies any more
    solution = models.ForeignKey("Reply", null=True, on_delete=models.SET_NULL, related_name="+")

    objects = TopicQuerySet.as_manager()

    def __str__(self):
        return self.title


class Reply(models.Model):
    topic = models.ForeignKey(Topic, on_delete=models.CASCADE, related_name="replies")
    text = models.TextField()
    author = _author()
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]
