"""A meeting as one person sees it: the same for the page and for the PDF file."""

from dataclasses import dataclass, field

from tasks.models import Task
from workshop.says import later, shown

from .agenda import agenda_of, first_days, times_of
from .models import Entry, Point

HIDDEN = later("a task that you can't see")


@dataclass
class Row:
    """A point with everything that is shown of it"""

    point: Point
    begins: str
    title: str
    task: Task | None = None  # only if the person sees it
    then: str = ""  # what the task was when the minutes were closed, if it is different now
    since: str = ""  # for which day the point was made, if it was taken over
    entries: list = field(default_factory=list)
    # Only on the page, for those who write
    text_form: object = None
    entry_form: object = None
    unsaved: bool = False
    conflict: bool = False  # somebody else has changed the text


class Shown:
    def __init__(self, meeting, user):
        self.meeting = meeting
        self.people = list(meeting.participants.select_related("user"))
        self.present = [one.name for one in self.people if one.was_there]
        self.absent = [one.name for one in self.people if not one.was_there]
        agenda = agenda_of(meeting)
        times, self.too_long = times_of(meeting, agenda)
        numbers = [point.task_id for point in agenda if point.task_id]
        tasks = Task.objects.visible_to(user).select_related("status").in_bulk(numbers)
        since = first_days(agenda)
        self.rows = [
            self._row(point, begins, tasks.get(point.task_id), since)
            for point, begins in zip(agenda, times, strict=True)
        ]
        by_point = {row.point.pk: row for row in self.rows if row.point.pk}
        entries = Entry.objects.filter(point__in=by_point)
        for entry in entries.select_related("person", "task__status", "replaces", "newer"):
            by_point[entry.point_id].entries.append(entry)

    def _row(self, point, begins, task, since):
        title = point.title if not point.task_id else task.title if task else HIDDEN
        day = since.get(point.root) if point.carried else None
        row = Row(point, begins, title, task, since=shown(day) if day else "")
        if task and self.meeting.closed:
            then, now = (point.title, point.status_then), (task.title, task.status.name)
            if then != now:
                row.then = f"“{point.title}”, {point.status_then}"
        return row
