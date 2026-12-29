from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Case, Count, F, OuterRef, Q, Subquery, When
from django.db.models import Value as Fixed
from django.db.models.functions import Coalesce
from django.utils import timezone

from custom.models import Field, Named, Status, TaskType
from people.models import Team
from projects.access import visible_projects
from projects.models import Project
from workshop.amounts import hundredths, show_money
from workshop.says import SaidField, is_german, later, say


class Priority(models.TextChoices):
    LOW = "low", later("low")
    NORMAL = "normal", later("normal")
    HIGH = "high", later("high")
    URGENT = "urgent", later("urgent")


POINTS = [0, 1, 2, 3, 5, 8, 13]


class Stretch(Named):
    """A section of the work in a project, mostly two weeks. It is planned, then it runs, then it
    is finished; tasks.services starts and finishes it."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="stretches")
    first = models.DateField()
    last = models.DateField()
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)
    # In points. Written down when it starts and when it is finished, and never touched again.
    planned = models.PositiveIntegerField(null=True)
    finished = models.PositiveIntegerField(null=True)
    added = models.PositiveIntegerField(null=True)

    class Meta:
        ordering = ["first", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(last__gte=F("first")), name="stretch_ends_after_it_begins"
            ),
            models.UniqueConstraint(
                fields=["project"],
                condition=models.Q(started_at__isnull=False, finished_at=None),
                name="one_running_stretch",
            ),
        ]

    @property
    def is_planned(self):
        return self.started_at is None

    @property
    def is_running(self):
        return self.started_at is not None and self.finished_at is None

    @property
    def is_finished(self):
        return self.finished_at is not None

    @property
    def days_text(self):
        return say("{first} to {last}", first=self.first, last=self.last)


class Milestone(models.Model):
    """A point that a project reaches, and then perhaps the client pays. tasks.services changes
    it, tasks.milestones works out how far it is."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="milestones")
    name = models.CharField(max_length=200)
    day = models.DateField()
    description = models.TextField(blank=True)
    for_inside = models.BooleanField(default=False)  # also for tasks of the projects inside
    # In euros, due when it is closed. Only managers of the project may ever see it.
    amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    closed_at = models.DateTimeField(null=True)  # None: open
    version = models.PositiveIntegerField(default=1)  # of the fields above

    class Meta:
        ordering = ["day", "pk"]

    def __str__(self):
        return self.name

    @property
    def closed(self):
        return self.closed_at is not None

    @property
    def late(self):
        return not self.closed and self.day < timezone.localdate()

    @property
    def amount_text(self):
        return euros(self.amount)


def euros(amount):
    """Like: 12500 € or 12500.50 €"""
    if amount is None:
        return ""
    plain = f"{amount:.2f}".removesuffix(".00")
    if is_german():
        plain = show_money(hundredths(amount)).removesuffix(",00")
    return f"{plain} €"


class MilestoneChange(models.Model):
    """The day of a milestone was changed. Written once, never touched again."""

    milestone = models.ForeignKey(Milestone, on_delete=models.CASCADE, related_name="changes")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(auto_now_add=True)
    old = models.DateField()
    new = models.DateField()
    reason = models.TextField(blank=True)

    class Meta:
        ordering = ["-pk"]


class TaskQuerySet(models.QuerySet):
    def open(self):
        return self.filter(status__closed=False)

    def listed(self):
        """Neither those in templates nor in the archive"""
        return self.filter(project__is_template=False, project__archived_at=None)

    def visible_to(self, user):
        return self.filter(project__in=visible_projects(user))

    def by_urgency(self):
        """The earliest last day first, tasks without one at the end."""
        rank = Case(
            *(When(priority=p, then=Fixed(i)) for i, p in enumerate(Priority.values)),
            output_field=models.IntegerField(),
        )
        return self.order_by(F("due").asc(nulls_last=True), rank.desc(), "pk")

    def for_list(self):
        """With everything that a row of a list shows."""
        points = CheckPoint.objects.filter(task=OuterRef("pk")).order_by().values("task")
        stays = Stay.objects.filter(task=OuterRef("pk")).order_by("-pk")
        return self.select_related("project", "type", "status", "assignee", "team").annotate(
            status_since=Subquery(stays.values("begin")[:1]),
            check_total=Coalesce(Subquery(points.annotate(n=Count("pk")).values("n")), 0),
            check_done=Coalesce(
                Subquery(points.filter(checked=True).annotate(n=Count("pk")).values("n")), 0
            ),
        )


class Repeat(models.Model):
    """A row of tasks that come back: the tasks themselves have it as their .repeat. The newest one
    is what the next one is made from. tasks.repeats does everything with it."""

    class Unit(models.TextChoices):
        DAYS = "days", later("days")
        WEEKS = "weeks", later("weeks")
        MONTHS = "months", later("months")
        WEEKDAYS = "weekdays", later("weekdays")
        LAST = "last working day", later("last working day")

    class Way(models.TextChoices):
        CALENDAR = "by calendar", later("by calendar")
        AFTER = "after done", later("after done")

    every = models.PositiveIntegerField(default=1)  # days, weeks or months
    unit = models.CharField(max_length=20, choices=Unit)
    weekdays = models.CharField(max_length=7, blank=True)  # like "135", Monday is 1
    way = models.CharField(max_length=20, choices=Way)
    begin = models.DateField()  # the rhythm is counted from here
    until = models.DateField(null=True)  # there is no date of the rhythm after it
    times = models.PositiveIntegerField(null=True)  # so many tasks in all, with the first one
    paused = models.BooleanField(default=False)
    made = models.PositiveIntegerField(default=1)  # so many tasks until now
    # The last date of the rhythm that has had its task, and the day on which that one began: a
    # later one, if the date was a free day.
    last_date = models.DateField()
    last_day = models.DateField()
    # The daily work has gone over the days until this one while it was paused. They don't come back.
    passed = models.DateField(null=True)
    # {number of the newest task or a subtask of it: number of the person who should have it}, where
    # it was made without that person because they couldn't have it
    wanted = models.JSONField(default=dict)
    made_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)


class Task(models.Model):
    # The primary key is the number that people see. It is never used twice.
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="tasks")
    # In the same project. With subtasks, the fields in tasks.fields.CALCULATED follow from them.
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="subtasks"
    )
    title = models.CharField(max_length=250)
    description = models.TextField(blank=True)
    type = models.ForeignKey(TaskType, on_delete=models.PROTECT, related_name="+")
    # Whenever it changes there is also a new Stay and a new Trace, see tasks.services.
    status = models.ForeignKey(
        Status, on_delete=models.PROTECT, related_name="+", default=Status.NEW
    )
    priority = models.CharField(max_length=20, choices=Priority, default=Priority.NORMAL)
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="tasks",
    )
    # Instead of a person: then one of its people can take it. See given_to.
    team = models.ForeignKey(
        Team, null=True, blank=True, on_delete=models.PROTECT, related_name="tasks"
    )
    start = models.DateField(null=True, blank=True)
    due = models.DateField(null=True, blank=True)
    # In working days, as it was when the two days were last set: with holidays that come later
    # there can be fewer between them. None if a day is missing; without meaning for a parent.
    length = models.PositiveIntegerField(null=True, blank=True)
    # People enter at most 8 digits; the sum over many subtasks can have more.
    estimate = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    percent = models.PositiveSmallIntegerField(default=0)
    # Its size, one of POINTS. Whenever points or stretch change there is also a new Planning.
    points = models.PositiveSmallIntegerField(null=True, blank=True)
    # None: it lies in the store
    stretch = models.ForeignKey(
        Stretch, null=True, blank=True, on_delete=models.PROTECT, related_name="tasks"
    )
    # One of its project, or of a project around that one, see tasks.milestones.usable_in
    milestone = models.ForeignKey(
        Milestone, null=True, blank=True, on_delete=models.PROTECT, related_name="tasks"
    )
    client_text = models.TextField(blank=True)  # what the client reads instead of the title
    # Whether clients see it, if the project shows them tasks at all: see clients.access.
    for_clients = models.BooleanField(default=False)
    # What another program or a file calls it. In a project there is only one with the same.
    reference = models.CharField(max_length=200, blank=True)
    # Its place among the tasks of the project, on the boards (compared within a status) and in
    # the store. Only which one is smaller means something, see tasks.services.put_before.
    board_place = models.IntegerField(default=0)
    store_place = models.IntegerField(default=0)

    # If it is one of a row of tasks that come back
    repeat = models.ForeignKey(
        Repeat, null=True, blank=True, on_delete=models.SET_NULL, related_name="tasks"
    )

    # Goes up when somebody who has the form open must not simply save it any more: with every
    # change of the fields above (except calculated values), see tasks.services.
    version = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TaskQuerySet.as_manager()

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(start=None) | models.Q(due=None) | models.Q(due__gte=F("start")),
                name="due_not_before_start",
            ),
            models.CheckConstraint(
                condition=~models.Q(status=Status.DONE) | models.Q(percent=100),
                name="done_is_100_percent",
            ),
            models.CheckConstraint(
                condition=models.Q(points=None) | models.Q(points__in=POINTS),
                name="points_of_the_scale",
            ),
            models.CheckConstraint(
                condition=models.Q(assignee=None) | models.Q(team=None),
                name="given_to_a_person_or_a_team",
            ),
            models.UniqueConstraint(
                fields=["project", "reference"],
                condition=~models.Q(reference=""),
                name="reference_once_in_a_project",
            ),
        ]

    def __str__(self):
        return f"{self.pk} {self.title}"

    @property
    def given_to(self):
        """The person or the team that has it, or None"""
        return self.assignee or self.team

    @given_to.setter
    def given_to(self, who):
        is_team = isinstance(who, Team)
        self.assignee, self.team = (None, who) if is_team else (who, None)

    @property
    def is_open(self):
        return not self.status.closed

    @property
    def late(self):
        return self.is_open and self.due is not None and self.due < timezone.localdate()

    @property
    def last_day(self):
        """When it ends at the earliest, as far as its days are known."""
        return self.due or self.start

    @property
    def too_late(self):
        """Still open, and it ends after the day of its milestone."""
        return bool(
            self.milestone_id
            and self.is_open
            and self.last_day
            and self.last_day > self.milestone.day
        )

    @property
    def days(self):
        """How long it has been in the present status; only for tasks from for_list."""
        return nights(self.status_since, timezone.now())

    def durations(self):
        """[(status, days in it altogether)], in the order in which it first got there"""
        stays = list(self.stays.select_related("status"))
        ends = [stay.begin for stay in stays[1:]] + [timezone.now()]
        days = {}
        for stay, end in zip(stays, ends, strict=True):
            days[stay.status] = days.get(stay.status, 0) + nights(stay.begin, end)
        return list(days.items())


def nights(begin, end):
    """Days are counted like in a hotel: from today to today is 0."""
    return max((timezone.localdate(end) - timezone.localdate(begin)).days, 0)


class BinnedTask(models.Model):
    """A deleted task. Its rows are gone from all tables, so nothing else has to know about the bin;
    here is what tasks.bin needs to put them back. Its files stay where they are meanwhile."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="binned_tasks")
    number = models.PositiveBigIntegerField(unique=True)
    title = models.CharField(max_length=250)
    rows = models.JSONField()  # as Django serializes them, the task first
    parent = models.PositiveBigIntegerField(null=True)
    subtasks = models.JSONField(default=list)  # [number, new parent] of those that moved up
    files = models.JSONField(default=list)  # the names of the attached files
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    deleted_at = models.DateTimeField()

    class Meta:
        ordering = ["-deleted_at", "-pk"]


class Stay(models.Model):
    """The time that a task is in a status: until the next one of the task begins."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="stays")
    status = models.ForeignKey(Status, on_delete=models.PROTECT, related_name="+")
    begin = models.DateTimeField()
    # Who has set the task to it; None: the system
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["pk"]


class Trace(models.Model):
    """What there was of a task from this moment until its next trace: in which project it was, and in
    which status. Unlike a Stay it isn't deleted together with the task, so past.over_time can still
    count the task for the days on which it was there. Written once, never touched again."""

    number = models.PositiveBigIntegerField(db_index=True)  # of the task
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="+")
    status = models.ForeignKey(  # None: it was deleted
        Status, null=True, on_delete=models.PROTECT, related_name="+"
    )
    at = models.DateTimeField()

    class Meta:
        ordering = ["at", "pk"]

    @classmethod
    def leave(cls, task, at, deleted=False):
        cls.objects.create(
            number=task.pk,
            project_id=task.project_id,
            status_id=None if deleted else task.status_id,
            at=at,
        )


class Planning(models.Model):
    """The points that a task has and the stretch it is in: until the next one of the task begins.
    Before the first one it had neither."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="plannings")
    begin = models.DateTimeField()
    points = models.PositiveSmallIntegerField(null=True)
    stretch = models.ForeignKey(Stretch, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["pk"]


class Value(models.Model):
    """What a task has in one of the administrator's fields. It stays when the task gets a type
    without that field. An empty one is kept too: then nobody wants the value from the start."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="values")
    field = models.ForeignKey(Field, on_delete=models.CASCADE, related_name="values")
    raw = models.TextField(blank=True)  # see custom.models

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["task", "field"], name="one_value_per_field")
        ]


class SavedView(models.Model):
    """How somebody wants to see a list of tasks, see tasks.lists."""

    name = models.CharField(max_length=100)
    # None: over all projects
    project = models.ForeignKey(
        Project, null=True, on_delete=models.CASCADE, related_name="saved_views"
    )
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    shared = models.BooleanField(default=False)
    # The one that everybody sees first. Only shared ones, at most one in a project.
    first = models.BooleanField(default=False)
    # What stands in the address, but with the numbers of the administrator's fields (their names
    # can change), see tasks.lists.to_be_saved.
    entries = models.JSONField(default=dict)

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(first=False) | Q(shared=True), name="first_is_shared"
            )
        ]

    def __str__(self):
        return self.name


class Relation(models.Model):
    """The second task depends on the first one."""

    class Kind(models.TextChoices):
        BLOCKS = "blocks"  # the second can't be done while the first is open
        FOLLOWS = "follows"  # the second starts after the last day of the first, plus the gap

    kind = models.CharField(max_length=20, choices=Kind)
    first = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="relations_out")
    second = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="relations_in")
    gap = models.PositiveIntegerField(default=0)  # days between the two, only for "follows"

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(fields=["kind", "first", "second"], name="one_of_each_kind"),
            models.CheckConstraint(condition=~Q(first=F("second")), name="not_on_itself"),
        ]


class SavedPlan(models.Model):
    """The days of all tasks of a project as they were at some time, to compare with them later."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="saved_plans")
    name = models.CharField(max_length=100)
    saved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    saved_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]

    def __str__(self):
        return self.name


class PlannedTask(models.Model):
    plan = models.ForeignKey(SavedPlan, on_delete=models.CASCADE, related_name="tasks")
    number = models.BigIntegerField()  # of the task, which can be deleted by now
    title = models.CharField(max_length=250)
    start = models.DateField(null=True)
    due = models.DateField(null=True)

    class Meta:
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(fields=["plan", "number"], name="planned_once_in_a_plan")
        ]


class CheckPoint(models.Model):
    """A small step inside a task."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="checklist")
    text = models.CharField(max_length=500)
    checked = models.BooleanField(default=False)

    class Meta:
        ordering = ["pk"]


class Watcher(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="watchers")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")

    class Meta:
        ordering = ["user__name", "user__email"]
        constraints = [models.UniqueConstraint(fields=["task", "user"], name="watch_once")]


class Change(models.Model):
    """One changed field of a task. Written once, never touched again.

    The values are kept as the text people saw, so they stay true when somebody is
    renamed later or a kind of field no longer exists."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="changes")
    version = models.PositiveIntegerField()  # the version of the task that this change led to
    user = models.ForeignKey(  # None: the system
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    at = models.DateTimeField()
    field = models.CharField(max_length=100)
    # If it is one of the administrator's fields; "field" is then its name at that time.
    own_field = models.ForeignKey(
        Field, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    old = SaidField(blank=True)
    new = SaidField(blank=True)

    class Meta:
        ordering = ["-pk"]
        indexes = [models.Index(fields=["at"])]  # for the page “what's going on”

    @property
    def who(self):
        return self.user.name if self.user else say("the system")

    @property
    def label(self):
        from .fields import IN_HISTORY

        return self.own_field.shown if self.own_field else str(IN_HISTORY[self.field])

    def _here(self, text):
        from .fields import here

        return self.own_field.here(text) if self.own_field else here(self.field, text)

    @property
    def old_here(self):
        """In the language of whoever reads it"""
        return self._here(self.old)

    @property
    def new_here(self):
        return self._here(self.new)

    @property
    def key(self):
        """The name of the field in the form of the task."""
        return self.own_field.key if self.own_field else self.field

    @property
    def hidden(self):
        """Only for managers"""
        return self.own_field is not None and self.own_field.hidden


class Comment(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    text = models.TextField()
    # Goes out to clients. Decided when it is written, and never changed: what was meant for us
    # stays with us.
    for_client = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    edited_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["pk"]


def _random_path(attachment, filename):
    return f"{uuid4()}"


class Attachment(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to=_random_path)
    name = models.CharField(max_length=255)
    size = models.PositiveBigIntegerField()
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]
