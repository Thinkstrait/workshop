"""What a client sees. Every page for clients asks here, and nowhere else; the rest of the
application isn't there for them at all, see clients.middleware and projects.access.

Whatever is added to a project, a task or a document later isn't seen by clients until it is let
through here."""

from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import Http404

from approvals.models import Approval, Result
from custom.models import Status
from documents.access import Tree
from documents.models import Document, State, Version
from projects.access import ARCHIVED
from projects.models import Project
from tasks.models import Milestone, Task
from workshop.says import say

from .models import Acceptance, Access, Door, Report

FINISHED = Q(status__closed=True) & ~Q(status=Status.CANCELLED)


def projects_of(user):
    """Those that are open for this client, also in the archive"""
    own = Access.objects.filter(user=user, since__isnull=False).values("project")
    return Project.objects.filter(pk__in=own, is_template=False)


def open_room(user, key):
    """One project. One that isn't open for them looks like one that doesn't exist."""
    project = projects_of(user).filter(key=key.upper()).first()
    if project is None:
        raise Http404
    return Room(project, user)


class Room:
    """A project as a client sees it. user: None for what all clients of the project can see"""

    def __init__(self, project, user=None):
        self.project, self.user, self.door = project, user, Door.of(project)

    def require_open(self):
        if self.project.archived:
            raise PermissionDenied(ARCHIVED)

    def milestones(self):
        if not self.door.show_milestones:
            return Milestone.objects.none()
        return self.project.milestones.all()

    def tasks(self):
        """A cancelled one is neither planned nor done, so it isn't there."""
        if not self.door.show_tasks:
            return Task.objects.none()
        return self.project.tasks.filter(for_clients=True).exclude(status=Status.CANCELLED)

    def documents(self):
        """Each with .valid, the newest released version, and .place, the name of its folder"""
        if not self.door.show_documents:
            return []
        folders = {
            pk: folder
            for pk, folder in Tree(self.project).folders.items()
            if folder.for_clients and not folder.gone and not folder.limited
        }
        found = Document.objects.filter(
            project=self.project, folder__in=folders, deleted_at=None, managers_only=False
        )
        valid = {}
        versions = Version.objects.filter(document__in=found, state=State.RELEASED)
        for version in versions.order_by("number"):
            valid[version.document_id] = version
        rows = [one for one in found if one.pk in valid]
        for one in rows:
            one.valid, one.place = valid[one.pk], folders[one.folder_id].name
        return sorted(rows, key=lambda one: (one.place.casefold(), one.title.casefold(), one.pk))

    def invoices(self):
        """[(invoice, its state in simple words)]"""
        if not self.door.show_invoices:
            return []
        found = self.project.invoices.select_related("cancelled_by")
        words = {"overdue": say("open, overdue")}
        return [(one, words.get(one.state, one.state)) for one in found]

    # What they can accept, or not

    def finished_tasks(self):
        seen = Q(pk__in=self.tasks().values("pk"))
        reports = Report.objects.filter(project=self.project)
        if self.user:
            seen |= Q(client_report__in=reports.filter(user=self.user))
        else:
            clients = Access.objects.filter(project=self.project, since__isnull=False)
            clients = clients.filter(user__is_active=True)
            seen |= Q(client_report__in=reports.filter(user__in=clients.values("user")))
        return Task.objects.listed().filter(FINISHED).filter(seen)

    def finished_milestones(self):
        return self.milestones().exclude(closed_at=None)


def reports_of(user):
    found = Report.objects.filter(user=user, project__in=projects_of(user))
    return found.select_related("task__status", "task__project", "project")


def approvals_of(user):
    """Those in which this client is asked"""
    return Approval.objects.filter(votes__user=user, project__in=projects_of(user))


def waiting_approvals(user):
    """(without an answer yet, answered but still open: that can be changed)"""
    found = approvals_of(user).filter(result=Result.OPEN, project__archived_at=None)
    found = found.exclude(task__status=Status.CANCELLED).select_related("project", "task")
    rows = [(one, one.votes.get(user=user)) for one in found]
    return [one for one, vote in rows if not vote.answer], [
        (one, vote) for one, vote in rows if vote.answer
    ]


def simple_status(status):
    """In words for clients"""
    if status.closed:
        return "done" if status.finished else "cancelled"
    return "planned" if status.pk == Status.NEW else say("in work")


def with_acceptance(things, name):
    """Each gets .acceptance, the present one or None. name: task or milestone"""
    things = list(things)
    rows = Acceptance.objects.filter(current=True, **{f"{name}__in": things})
    found = {getattr(row, f"{name}_id"): row for row in rows.select_related("user")}
    for one in things:
        one.acceptance = found.get(one.pk)
    return things


def goes_out(task, user=None):
    """The comments that this client reads: those for clients. Of a report only the person who has
    written it. user: None for somebody with the secret link of the report"""
    report = getattr(task, "client_report", None)
    if user and report and report.user_id != user.pk:
        return task.comments.none()
    return task.comments.filter(for_client=True).select_related("author")
