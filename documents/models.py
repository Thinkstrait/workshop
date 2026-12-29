from decimal import Decimal
from uuid import uuid4

from django.conf import settings
from django.db import models

from projects.models import Project
from tasks.models import Task
from workshop.says import later, say

MEGABYTE = 1024 * 1024


class Kind(models.TextChoices):
    DRAWING = "drawing", later("drawing")
    PERMIT = "permit", later("permit")
    PHOTO = "photo", later("photo")
    OFFER = "offer", later("offer")
    OTHER = "other", later("other")


class State(models.TextChoices):
    DRAFT = "draft", later("draft")
    CHECKING = "checking", later("being checked")
    RELEASED = "released", later("released")


def _person(**kwargs):
    return models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", **kwargs
    )


class InBin(models.Model):
    """What can be thrown into the bin of the project. Only the thing itself is marked, not what
    is inside: that is gone because the folder around it is, see access.Tree."""

    deleted_at = models.DateTimeField(null=True)
    deleted_by = _person(null=True)
    # Only for managers. For a folder with everything in it, at any depth. A document only has
    # it when it had to leave such a folder without anybody deciding that all may see it now.
    managers_only = models.BooleanField(default=False)
    edits = models.PositiveIntegerField(default=1)  # goes up when somebody saves its form

    class Meta:
        abstract = True


class Folder(InBin):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="folders")
    # None: at the top
    parent = models.ForeignKey("self", null=True, on_delete=models.CASCADE, related_name="+")
    # Different from all others in the same place, see services.
    name = models.CharField(max_length=200)
    # Clients see what is released in it, if the project shows them documents: see clients.access.
    # Only what lies directly in it; a folder inside has to be marked itself.
    for_clients = models.BooleanField(default=False)

    def __str__(self):
        return self.name


class Document(InBin):
    # The primary key is the number in the address. It is never used twice.
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="documents")
    # None: at the top
    folder = models.ForeignKey(Folder, null=True, on_delete=models.PROTECT, related_name="+")
    title = models.CharField(max_length=250)
    description = models.TextField(blank=True)
    kind = models.CharField(max_length=20, choices=Kind, default=Kind.OTHER)
    # As long as somebody has it, nobody else can change anything about the document.
    reserved_by = _person(null=True)
    reserved_at = models.DateTimeField(null=True)
    tasks = models.ManyToManyField(Task, related_name="documents")

    def __str__(self):
        return self.title


def _random_path(version, filename):
    return f"{uuid4()}"


class Version(models.Model):
    """One file of a document. The document has the state of its newest version; "the valid one"
    is the newest that is released."""

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="versions")
    number = models.PositiveIntegerField()  # 1, 2, 3 ... in the document
    file = models.FileField(upload_to=_random_path)
    name = models.CharField(max_length=255)
    size = models.PositiveBigIntegerField()
    fingerprint = models.CharField(max_length=64, db_index=True)  # SHA-256 of the content
    picture_type = models.CharField(max_length=50, blank=True)  # if a browser can show it
    note = models.TextField(blank=True)
    state = models.CharField(max_length=20, choices=State, default=State.DRAFT)
    uploaded_by = _person()
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-number"]
        constraints = [
            models.UniqueConstraint(fields=["document", "number"], name="one_version_per_number")
        ]

    @property
    def released(self):
        return self.state == State.RELEASED


class Content(models.Model):
    """The words in a text file, for the search: prepared by workshop.search.fold."""

    version = models.OneToOneField(Version, on_delete=models.CASCADE, related_name="content")
    text = models.TextField()


class Judgement(models.Model):
    """A version was handed in, released or sent back. Written once, never touched again."""

    version = models.ForeignKey(Version, on_delete=models.CASCADE, related_name="judgements")
    user = _person()
    at = models.DateTimeField(auto_now_add=True)
    state = models.CharField(max_length=20, choices=State)  # the one that it led to
    reason = models.TextField(blank=True)

    class Meta:
        ordering = ["pk"]

    @property
    def text(self):
        return {
            State.CHECKING: say("handed in"),
            State.RELEASED: say("released"),
            State.DRAFT: say("sent back"),
        }[self.state]


class Download(models.Model):
    version = models.ForeignKey(Version, on_delete=models.CASCADE, related_name="downloads")
    user = _person()
    at = models.DateTimeField(auto_now_add=True)
    in_zip = models.BooleanField(default=False)  # together with a whole folder

    class Meta:
        ordering = ["-pk"]


class Limits(models.Model):
    """In megabytes. There is one row at most, none as long as nobody has changed anything."""

    file = models.DecimalField(max_digits=16, decimal_places=6, default=Decimal(20))
    project = models.DecimalField(max_digits=16, decimal_places=6, default=Decimal(1000))

    @classmethod
    def now(cls):
        return cls.objects.first() or cls()
