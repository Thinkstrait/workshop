from datetime import datetime, timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

from projects.models import Project
from tasks.models import Task
from workshop.says import SaidField, later, say

DAYS_TO_OBJECT = 7


def _person(**kwargs):
    return models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", **kwargs
    )


class Repeat(models.TextChoices):
    NONE = "none", later("none")
    WEEK = "every week", later("every week")
    TWO_WEEKS = "every 2 weeks", later("every 2 weeks")
    MONTH = "every month", later("every month")


class Series(models.Model):
    """Meetings that were made together. Which days come out is worked out in meetings.days."""

    repeat = models.CharField(max_length=20, choices=Repeat)
    until = models.DateField()


class LeftOut(models.Model):
    """A date of a series without a meeting, because it is a holiday."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="left_out")
    series = models.ForeignKey(Series, on_delete=models.CASCADE, related_name="left_out")
    day = models.DateField()
    holiday = models.CharField(max_length=100)
    title = models.CharField(max_length=200)  # of the meeting that would have been there

    class Meta:
        ordering = ["day", "pk"]


class Meeting(models.Model):
    """meetings.services changes it."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="meetings")
    title = models.CharField(max_length=200)
    # Times are those on the clock of the workshop, see settings.TIME_ZONE.
    day = models.DateField()
    begin = models.TimeField()
    minutes = models.PositiveIntegerField()
    place = models.CharField(max_length=200, blank=True)

    series = models.ForeignKey(Series, null=True, on_delete=models.PROTECT, related_name="meetings")
    slot = models.DateField(null=True)  # its date in the series; the day can be moved away from it

    writer = _person(null=True)  # who wrote the first text or entry of the minutes
    closed_at = models.DateTimeField(null=True)  # None: the minutes are not closed (any more)
    # The minutes were closed once: then the agenda takes nothing over any more, and every change
    # is written down (see Change).
    settled = models.BooleanField(default=False)

    version = models.PositiveIntegerField(default=1)  # of what the form of the meeting has
    created_by = _person()

    class Meta:
        ordering = ["day", "begin", "pk"]

    def __str__(self):
        return self.title

    @property
    def closed(self):
        return self.closed_at is not None

    @property
    def starts(self):
        return datetime.combine(self.day, self.begin)

    @property
    def ends(self):
        return self.starts + timedelta(minutes=self.minutes)

    @property
    def order(self):
        return self.day, self.begin, self.pk

    @property
    def last_day_to_object(self):
        return timezone.localdate(self.closed_at) + timedelta(days=DAYS_TO_OBJECT)

    @property
    def objections_open(self):
        return self.closed and timezone.localdate() <= self.last_day_to_object


class Happening(models.Model):
    """Somebody has done something with a meeting. Only for the page “what's going on”."""

    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE, related_name="happenings")
    user = _person()
    at = models.DateTimeField(default=timezone.now, db_index=True)
    text = SaidField()


class Answer(models.TextChoices):
    YES = "yes", later("yes")
    NO = "no", later("no")
    MAYBE = "maybe", later("maybe")


class Participant(models.Model):
    """Somebody who takes part: a person of the project, or a guest who has only a name."""

    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE, related_name="participants")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="meetings"
    )
    guest = models.CharField(max_length=100, blank=True)
    answer = models.CharField(max_length=10, choices=Answer, blank=True)
    was_there = models.BooleanField(default=False)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(fields=["meeting", "user"], name="takes_part_once"),
            models.CheckConstraint(
                condition=models.Q(user=None) ^ models.Q(guest=""), name="person_or_guest"
            ),
        ]

    @property
    def name(self):
        return self.user.name if self.user else self.guest


class Point(models.Model):
    """A point of an agenda. In a series, one that wasn't dealt with is taken over into the next
    meeting. That is worked out in meetings.agenda, and only kept here once somebody has changed
    something in that next meeting."""

    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE, related_name="points")
    # The number of the point that it was in the beginning. So it is the same in all meetings into
    # which it is taken over, and the addresses go by it.
    root = models.PositiveBigIntegerField(null=True)
    carried = models.BooleanField(default=False)  # taken over from the meeting before
    removed = models.BooleanField(default=False)  # taken over, but somebody took it out
    position = models.PositiveIntegerField(default=0)
    # If there is a task: its title when the point was made or the minutes were closed.
    title = models.CharField(max_length=250)
    task = models.ForeignKey(
        Task, null=True, on_delete=models.PROTECT, related_name="agenda_points"
    )
    status_then = models.CharField(max_length=100, blank=True)  # when the minutes were closed
    minutes = models.PositiveIntegerField(default=0)
    presenter = _person(null=True)
    presenter_guest = models.CharField(max_length=100, blank=True)
    dealt_with = models.BooleanField(default=False)
    text = models.TextField(blank=True)  # the minutes

    class Meta:
        ordering = ["position", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["meeting", "root"], name="once_on_an_agenda")
        ]

    @property
    def presenter_name(self):
        return self.presenter.name if self.presenter else self.presenter_guest


class EntryKind(models.TextChoices):
    INFORMATION = "information", later("information")
    DECISION = "decision", later("decision")
    TO_DO = "to do", later("to do")


class Entry(models.Model):
    """What came out of a point."""

    point = models.ForeignKey(Point, on_delete=models.CASCADE, related_name="entries")
    kind = models.CharField(max_length=20, choices=EntryKind)
    text = models.TextField()
    # Something to do
    person = _person(null=True)
    person_guest = models.CharField(max_length=100, blank=True)
    due = models.DateField(null=True)
    task = models.OneToOneField(
        Task, null=True, on_delete=models.PROTECT, related_name="from_entry"
    )
    # A decision. The numbers are counted for each project, see DecisionCount.
    number = models.PositiveIntegerField(null=True)
    replaces = models.OneToOneField(
        "self", null=True, on_delete=models.PROTECT, related_name="newer"
    )

    class Meta:
        ordering = ["pk"]

    @property
    def label(self):
        return f"D-{self.number}"

    @property
    def replaced_by(self):
        """The decision that took its place, or None"""
        return getattr(self, "newer", None)

    @property
    def person_name(self):
        return self.person.name if self.person else self.person_guest

    def as_text(self):
        """In one piece, for the list of the changes"""
        if self.kind == EntryKind.DECISION:
            instead = say(" (replaces {label})", label=self.replaces.label) if self.replaces else ""
            return f"{self.label}: {self.text}{instead}"
        if self.kind == EntryKind.TO_DO:
            return say(
                "To do: {text} ({person_name}, until {due})",
                text=self.text,
                person_name=self.person_name,
                due=self.due,
            )
        return say("Information: {text}", text=self.text)


class DecisionCount(models.Model):
    """The last number that a decision of the project got. No number is given twice, also when a
    decision is taken out again."""

    project = models.OneToOneField(Project, on_delete=models.CASCADE, related_name="+")
    last = models.PositiveIntegerField(default=0)


class Objection(models.Model):
    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE, related_name="objections")
    user = _person()
    at = models.DateTimeField(auto_now_add=True)
    text = models.TextField()

    class Meta:
        ordering = ["pk"]


class Reopening(models.Model):
    """A manager has opened closed minutes again."""

    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE, related_name="reopenings")
    user = _person()
    at = models.DateTimeField(auto_now_add=True)
    reason = models.TextField()

    class Meta:
        ordering = ["pk"]


class Change(models.Model):
    """Something was changed after that. Written once, never touched again."""

    reopening = models.ForeignKey(Reopening, on_delete=models.CASCADE, related_name="changes")
    user = _person()
    at = models.DateTimeField(auto_now_add=True)
    what = SaidField()
    before = SaidField(blank=True)
    after = SaidField(blank=True)

    class Meta:
        ordering = ["pk"]
