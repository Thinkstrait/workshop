"""How tasks went from one status to another: when they were begun and closed. Only for reading;
what is written down in tasks.models.Stay says it."""

from dataclasses import dataclass
from datetime import datetime

from custom.models import Status

from .models import Stay

OPEN, FINISHED, CANCELLED = range(3)


@dataclass(slots=True)
class Course:
    begun_at: datetime | None = None  # the first time that it was “in progress”
    state: int = OPEN
    since: datetime | None = (
        None  # how long it has been open, finished or cancelled without a break
    )

    @property
    def closed_at(self):
        """The last closing. None as long as it is open, also when it was closed before. From one
        status that means finished to another it isn't closed again."""
        return None if self.state == OPEN else self.since


def courses_of(projects):
    """{number of the task: Course}, for all tasks of these projects"""
    found = {}
    stays = Stay.objects.filter(task__project__in=projects).order_by("pk")
    for task, begin, status, closed in stays.values_list(
        "task", "begin", "status", "status__closed"
    ):
        course = found.setdefault(task, Course())
        if status == Status.IN_PROGRESS and not course.begun_at:
            course.begun_at = begin
        state = CANCELLED if status == Status.CANCELLED else FINISHED if closed else OPEN
        if state != course.state or not course.since:
            course.state, course.since = state, begin
    return found
