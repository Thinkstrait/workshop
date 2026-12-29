"""Putting a project in the archive, and bringing it back. What it means to be there is decided in
projects.access: everybody reads as before, and nobody can change anything."""

from django.db import transaction
from django.utils import timezone

from hours.clock import stop_clock
from hours.models import Clock, Entry, Month
from tasks.services import Refused
from workshop.says import month_text, say

from .access import visible_projects
from .models import Project
from .tree import around, inside

MANY = 5  # more than this are not listed by name


def _some(names):
    more = [say("{count} more", count=len(names) - MANY)] if len(names) > MANY else []
    return ", ".join(names[:MANY] + more)


def _open_inside(project, user):
    """The names of the projects inside that are still open. Templates aren't worked on, so they
    don't count."""
    within = inside(project, Project.objects.all())
    left = [one for one in within if not one.archived and not one.is_template]
    seen = set(visible_projects(user).values_list("pk", flat=True))
    names = [str(one) for one in left if one.pk in seen]
    if hidden := len(left) - len(names):
        names.append(say("{hidden} that you can't see", hidden=hidden))
    return names


def _not_approved(project):
    """Whose hours of which months: like ["Wim (May 2027)"]"""
    approved = set(Month.objects.filter(approved_at__isnull=False).values_list("user", "first"))
    entries = Entry.objects.filter(task__project=project).order_by("user__name", "user", "day")
    found = {}
    for person, name, day in entries.values_list("user", "user__name", "day"):
        first = day.replace(day=1)
        if (person, first) not in approved:
            found[person, first] = f"{name} ({month_text(first)})"
    return list(found.values())


def archive(project, user):
    """Call it inside a transaction. Returns sentences for the manager."""
    reasons = []
    if project.is_template:
        reasons.append(say("A template can't be put in the archive."))
    if names := _open_inside(project, user):
        reasons.append(
            say("There are projects inside it that are still open: {names}.", names=_some(names))
        )
    if names := _not_approved(project):
        reasons.append(
            say("There are hours that haven't been approved yet: {names}.", names=_some(names))
        )
    if reasons:
        raise Refused(*((None, reason) for reason in reasons))
    notes = _stop_clocks(project)
    project.archived_at, project.archived_by = timezone.now(), user
    project.version += 1
    project.save()
    return notes


def _stop_clocks(project):
    """Their time becomes hours, as if everybody had stopped their own. It was worked before the
    project was closed, so it doesn't count as hours that nobody has approved: that is done with
    the rest of the month."""
    notes = []
    for clock in Clock.objects.filter(task__project=project).select_related(
        "user", "task__project"
    ):
        who = say(
            "The clock of {name} for task {task_id} is stopped",
            name=clock.user.name,
            task_id=clock.task_id,
        )
        try:
            with transaction.atomic():
                entries = stop_clock(clock)
        except Refused as refusal:
            Clock.objects.filter(pk=clock.pk).delete()
            reasons = " ".join(reason for _, reason in refusal.reasons)
            notes.append(
                say("{who}, but no hours were entered: {reasons}", who=who, reasons=reasons)
            )
        else:
            notes.append(f"{who}: {' and '.join(entry.time for entry in entries)}.")
    return notes


def bring_back(project):
    if not project.archived:
        raise Refused((None, say("{project} isn't in the archive any more.", project=project)))
    closed = Project.objects.filter(pk__in=around(project)).exclude(archived_at=None)
    if above := closed.first():
        raise Refused(
            (
                None,
                say(
                    "{project} is inside {above}, which is in the archive. Bring that back first.",
                    project=project,
                    above=above,
                ),
            )
        )
    project.archived_at = project.archived_by = project.cleaned_at = None
    project.version += 1
    project.save()
