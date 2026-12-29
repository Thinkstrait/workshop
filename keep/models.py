"""How long finished projects keep their comments, files and persons. See keep.cleaning."""

from django.db import models

from projects.models import Project


class KeepRule(models.Model):
    """There is one row at most, none as long as nobody has decided anything."""

    # Since the project was put in the archive. None: everything stays for ever
    years = models.PositiveSmallIntegerField(null=True)
    excluded = models.ManyToManyField(Project, related_name="+")  # for example because of a lawsuit

    @classmethod
    def now(cls):
        return cls.objects.first() or cls()


class Announced(models.Model):
    """The administrator was told that it will be removed by itself, on this day at the earliest."""

    project = models.OneToOneField(Project, on_delete=models.CASCADE, related_name="+")
    day = models.DateField()
