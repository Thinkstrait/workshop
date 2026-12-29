"""Within how many working hours a report of a client has to be answered and solved. answers.clock
measures the time."""

from django.db import models

from tasks.models import Priority


class AnswerTime(models.Model):
    """For the reports with one priority. None: nothing is promised"""

    priority = models.CharField(max_length=20, choices=Priority, unique=True)
    first_answer = models.DecimalField(max_digits=7, decimal_places=2, null=True)  # hours
    solution = models.DecimalField(max_digits=7, decimal_places=2, null=True)
