"""Tables that somebody has saved, and to whom they are sent by themselves"""

from django.conf import settings
from django.db import models

from projects.models import WEEKDAYS, Project
from workshop.says import later

FIRST = "first"
# In the order of the week; stored like in date.isoweekday
# {day: how it is called on the page and in what the page sends}
SEND_ON = {day: str(label) for day, label in WEEKDAYS} | {FIRST: str(later("first of the month"))}


class SavedTable(models.Model):
    name = models.CharField(max_length=100)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    # None: over all projects
    project = models.ForeignKey(Project, null=True, on_delete=models.CASCADE, related_name="+")
    # What stands in the address, but with the numbers of the administrator's fields, see tables.table
    entries = models.JSONField(default=dict)
    # On these days, see SEND_ON, everybody in send_to gets it into the inbox
    send_on = models.JSONField(default=list)
    send_to = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="+")

    class Meta:
        ordering = ["name", "pk"]
        constraints = [models.UniqueConstraint(fields=["owner", "name"], name="one_table_per_name")]

    def __str__(self):
        return self.name

    def is_due(self, day):
        return str(day.isoweekday()) in self.send_on or (day.day == 1 and FIRST in self.send_on)
