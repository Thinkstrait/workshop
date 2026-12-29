"""The door for clients: who may come in, what is open for them in a project, what they report, and
whether they accept what is finished. clients.access decides alone what a client sees;
clients.services is the only way to change any of it."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from custom.models import TaskType
from projects.models import Project
from tasks.models import Milestone, Task
from workshop.says import later, say


def _person(**kwargs):
    return models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, **({"related_name": "+"} | kwargs)
    )


class Door(models.Model):
    """What clients see of a project, and what becomes of their reports. Nothing is open until a
    manager opens it."""

    project = models.OneToOneField(Project, on_delete=models.CASCADE, related_name="door")
    show_milestones = models.BooleanField(default=False)
    show_documents = models.BooleanField(default=False)
    show_invoices = models.BooleanField(default=False)
    show_tasks = models.BooleanField(default=False)
    # None: the first type that the project uses
    report_type = models.ForeignKey(
        TaskType, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    # None, or somebody who can't work there any more: nobody has it, and the managers are told
    report_to = _person(null=True)
    public_form = models.BooleanField(default=False)
    # In the address of the form. It stays the same when the form is switched off and on again.
    form_secret = models.CharField(max_length=64, unique=True, null=True)

    @classmethod
    def of(cls, project):
        return cls.objects.filter(project=project).first() or cls(project=project)


class Access(models.Model):
    """A client may see a project. Until they have used the link of an invitation it isn't in force,
    see services.enter."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="access")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="access"
    )
    since = models.DateTimeField(null=True)  # None: invited, but not here yet

    class Meta:
        ordering = ["user__name", "user__email"]
        constraints = [
            models.UniqueConstraint(fields=["project", "user"], name="one_access_per_project")
        ]


class Invitation(models.Model):
    """The link that leads to choosing a password. It works once, and for some days."""

    access = models.OneToOneField(Access, on_delete=models.CASCADE, related_name="invitation")
    secret = models.CharField(max_length=64, unique=True)
    made_by = _person()
    until = models.DateTimeField()

    @property
    def expired(self):
        return self.until <= timezone.now()


class Report(models.Model):
    """What a client, or somebody without an account, has reported. It became a task; here is what
    they wrote, because the task can be changed by us."""

    task = models.OneToOneField(Task, on_delete=models.CASCADE, related_name="client_report")
    # Where they reported it. The task can be moved elsewhere, and they still see their report.
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="client_reports")
    user = _person()
    # Who has no account gets to it with this secret in the address.
    secret = models.CharField(max_length=64, unique=True, null=True)
    title = models.CharField(max_length=200)
    text = models.TextField()
    at = models.DateTimeField()  # the clocks begin here, see answers.clock

    # Written down when it is certain, so that later changes of the answer times don't touch it.
    # Whether it was in time is None if there was no time set.
    answered_at = models.DateTimeField(null=True)
    answer_kept = models.BooleanField(null=True)
    solved_at = models.DateTimeField(null=True)  # None again when the task is opened again
    solution_kept = models.BooleanField(null=True)

    class Meta:
        ordering = ["-at", "-pk"]


class Knock(models.Model):
    """Somebody has sent a public form from this address of the net. Only kept for an hour."""

    address = models.CharField(max_length=64, db_index=True)
    at = models.DateTimeField()


class Acceptance(models.Model):
    """What came of it when a task or milestone was finished. One for each time that it was
    finished: when it is opened again, that one is over."""

    class State(models.TextChoices):
        WAITING = "waiting", later("waiting")
        ACCEPTED = "accepted", later("accepted")
        REFUSED = "refused", later("refused")

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="acceptances")
    task = models.ForeignKey(Task, null=True, on_delete=models.CASCADE, related_name="acceptances")
    milestone = models.ForeignKey(
        Milestone, null=True, on_delete=models.CASCADE, related_name="acceptances"
    )
    state = models.CharField(max_length=10, choices=State, default=State.WAITING)
    since = models.DateTimeField()  # clients can see that it is finished
    current = models.BooleanField(default=True)  # False: it was opened again since
    at = models.DateTimeField(null=True)
    user = _person(null=True)  # None although accepted: nobody has reacted
    wrong = models.TextField(blank=True)
    stars = models.PositiveSmallIntegerField(null=True)
    stars_text = models.TextField(blank=True)
    rated_by = _person(null=True)

    class Meta:
        ordering = ["-pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(task=None, milestone__isnull=False)
                | Q(task__isnull=False, milestone=None),
                name="accepts_one_thing",
            ),
            models.UniqueConstraint(
                fields=["task"], condition=Q(current=True), name="one_acceptance_of_a_task"
            ),
            models.UniqueConstraint(
                fields=["milestone"],
                condition=Q(current=True),
                name="one_acceptance_of_a_milestone",
            ),
        ]

    @property
    def accepted(self):
        return self.state == self.State.ACCEPTED

    @property
    def text(self):
        """For everybody, once it is accepted"""
        day = timezone.localdate(self.at)
        if self.user:
            return say("Accepted by {name} on {day}", name=self.user.name, day=day)
        return say(
            "Counts as accepted since {day}, because nobody reacted for {DAYS_TO_REACT} days",
            day=day,
            DAYS_TO_REACT=DAYS_TO_REACT,
        )


DAYS_TO_REACT = 14
