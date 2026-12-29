from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q

from projects.models import Project
from tasks.models import Comment, Task

TITLE_LENGTH = 200


def _person():
    return models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")


def _wiki():
    """To which wiki something belongs. None: the one of the whole firm"""
    return models.ForeignKey(Project, null=True, on_delete=models.CASCADE, related_name="+")


def _one_per_wiki(name):
    # For a database, None is never the same as another None.
    return [
        models.UniqueConstraint(fields=["project", "key"], name=f"one_{name}_per_project"),
        models.UniqueConstraint(
            fields=["key"], condition=Q(project=None), name=f"one_{name}_in_the_firm"
        ),
    ]


class Page(models.Model):
    """wiki.services changes it."""

    project = _wiki()
    title = models.CharField(max_length=TITLE_LENGTH)
    key = models.TextField()  # what links go by, see text.key_of
    parent = models.ForeignKey("self", null=True, on_delete=models.PROTECT, related_name="children")
    text = models.TextField(blank=True)
    protected = models.BooleanField(default=False)  # only managers change it
    version = models.PositiveIntegerField(default=0)  # the number of the newest one

    class Meta:
        constraints = _one_per_wiki("page")

    def __str__(self):
        return self.title


class OldName(models.Model):
    """A page was called like that, and no other page has the name now."""

    project = _wiki()
    key = models.TextField()
    page = models.ForeignKey(Page, on_delete=models.CASCADE, related_name="old_names")

    class Meta:
        constraints = _one_per_wiki("old_name")


class Version(models.Model):
    """A page as somebody has saved it. Written once, never touched again."""

    page = models.ForeignKey(Page, on_delete=models.CASCADE, related_name="versions")
    number = models.PositiveIntegerField()  # 1, 2, 3 ... in the page
    title = models.CharField(max_length=TITLE_LENGTH)
    parent = models.ForeignKey(Page, null=True, on_delete=models.SET_NULL, related_name="+")
    text = models.TextField(blank=True)
    note = models.CharField(max_length=300, blank=True)
    user = _person()
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-number"]
        constraints = [
            models.UniqueConstraint(fields=["page", "number"], name="one_page_version_per_number")
        ]


class Link(models.Model):
    """In a text there is a link to a page, which perhaps doesn't exist. wiki.links keeps these up
    to date. Exactly one of page, task and comment is set: where the text stands."""

    project = _wiki()
    page = models.ForeignKey(Page, null=True, on_delete=models.CASCADE, related_name="links")
    task = models.ForeignKey(Task, null=True, on_delete=models.CASCADE, related_name="+")
    comment = models.ForeignKey(Comment, null=True, on_delete=models.CASCADE, related_name="+")
    key = models.TextField()
    title = models.TextField()  # as it is written there

    class Meta:
        indexes = [models.Index(fields=["project", "key"])]


def _random_path(file, filename):
    return f"{uuid4()}"


class PageFile(models.Model):
    page = models.ForeignKey(Page, on_delete=models.CASCADE, related_name="files")
    file = models.FileField(upload_to=_random_path)
    name = models.CharField(max_length=255)  # different from the others of the page
    size = models.PositiveBigIntegerField()
    picture_type = models.CharField(max_length=50, blank=True)  # if a browser can show it
    added_by = _person()
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]
