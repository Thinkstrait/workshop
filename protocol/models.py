"""What the administrator can look up later: who signed in, changed rights, took out data ...

The entries themselves are in DATA_DIR/protocol.jsonl, see protocol.book. In the database is only what
it takes to notice that somebody has changed the file."""

from django.db import models
from django.utils import timezone

from workshop.says import later


class Kind(models.TextChoices):
    SIGNED_IN = "signed in", later("signed in")
    FAILED = "failed", later("failed")
    RIGHTS = "rights", later("rights")
    SETTINGS = "settings", later("settings")
    RATES = "rates", later("rates")
    PERSONAL = "personal data", later("personal data")


class Pending(models.Model):
    """An entry on its way into the file. It is written in the same transaction as the change that it
    tells of, so there is never one without the other."""

    at = models.DateTimeField(default=timezone.now)
    kind = models.CharField(max_length=20)
    person = models.BigIntegerField(null=True)  # a number, no name: an account can be deleted
    about = models.JSONField()  # what has happened, see protocol.book

    class Meta:
        ordering = ["pk"]


class Chain(models.Model):
    """The end of the file as it has to be. There is one row at most."""

    secret = models.CharField(max_length=64)
    count = models.PositiveBigIntegerField(default=0)
    seal = models.CharField(max_length=64, blank=True)  # of the last entry
    size = models.PositiveBigIntegerField(default=0)  # in bytes
