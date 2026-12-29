"""Keys for other programs. api.middleware lets them in, api.usage counts their requests."""

import hashlib
from secrets import token_urlsafe

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from projects.models import Project

SHOWN = 6  # characters of a key that can be read afterwards


def digest_of(text):
    """What is kept of a key. It is long and by chance, so nobody finds it by trying."""
    return hashlib.sha256(text.encode()).hexdigest()


class KeyQuerySet(models.QuerySet):
    def valid(self):
        return self.filter(
            Q(last_day=None) | Q(last_day__gte=timezone.localdate()),
            owner__is_active=True,
            owner__kind="staff",
        )


class Key(models.Model):
    """What it allows is always worked out from its owner, see people.models.User.limited_to."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="keys"
    )
    name = models.CharField(max_length=100)
    start = models.CharField(max_length=SHOWN)
    digest = models.CharField(max_length=64, unique=True)
    may_write = models.BooleanField(default=False)
    # Only for certain projects. Not the same as "projects is empty": one of them can be deleted.
    limited = models.BooleanField(default=False)
    projects = models.ManyToManyField(Project, related_name="+")
    last_day = models.DateField(null=True)
    made_at = models.DateTimeField(default=timezone.now)

    objects = KeyQuerySet.as_manager()

    class Meta:
        ordering = ["-pk"]

    @property
    def over(self):
        return self.last_day is not None and self.last_day < timezone.localdate()

    @classmethod
    def make(cls, projects=(), **values):
        """Returns also its text, which nobody can find out any more afterwards."""
        text = token_urlsafe(32)
        key = cls.objects.create(
            start=text[:SHOWN], digest=digest_of(text), limited=bool(projects), **values
        )
        key.projects.set(projects)
        return key, text
