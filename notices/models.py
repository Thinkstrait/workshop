from django.conf import settings
from django.db import models
from django.db.models import Q

from people.models import User
from projects.models import Project


class NoticeQuerySet(models.QuerySet):
    def waiting_for(self, user):
        """Those that are for this person, and not clicked away yet"""
        own = user.member_of.values("project")
        found = self.filter(Q(project=None) | Q(project__in=own))
        return found.exclude(pk__in=Seen.objects.filter(user=user).values("notice"))


class Notice(models.Model):
    """Stands on top of every page until each one has clicked it away. For everybody, also those
    who sign up later, or for all who are members of the project at the time."""

    text = models.TextField()
    project = models.ForeignKey(Project, null=True, on_delete=models.CASCADE, related_name="+")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    objects = NoticeQuerySet.as_manager()

    class Meta:
        ordering = ["-pk"]

    def people(self):
        """[(person, when they have clicked it away or None)]: those for whom it is, and everybody
        who has seen it before they left"""
        seen = dict(self.seen.values_list("user", "at"))
        people = User.objects.working()
        if self.project_id:
            people = people.filter(member_of__project=self.project_id)
        people = User.objects.filter(Q(pk__in=people.values("pk")) | Q(pk__in=list(seen)))
        return [(person, seen.get(person.pk)) for person in people]


class Seen(models.Model):
    notice = models.ForeignKey(Notice, on_delete=models.CASCADE, related_name="seen")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["notice", "user"], name="seen_once")]
