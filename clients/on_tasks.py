"""What tasks.services tells the part for clients: that something was finished, opened again, or
answered."""

from django.utils import timezone

from answers.clock import note_answer, note_status

from .models import Acceptance, Access

WAITING = Acceptance.State.WAITING


def status_changed(task, now):
    """Something is waiting for the clients as soon as they can see that it is finished."""
    if report := getattr(task, "client_report", None):
        report.task = task
        note_status(report, now)
    if task.status.finished:
        _finished(task.project, now, task=task)
    else:
        _opened(task=task)


def milestone_changed(milestone):
    if milestone.closed:
        _finished(milestone.project, milestone.closed_at, milestone=milestone)
    else:
        _opened(milestone=milestone)


def _finished(project, now, **thing):
    from .access import Room  # it uses the documents, and those use tasks.services

    if not Access.objects.filter(project=_home(project, thing), since__isnull=False).exists():
        return
    room = Room(_home(project, thing))
    one = thing.get("task")
    seen = (
        room.finished_tasks().filter(pk=one.pk)
        if one
        else room.finished_milestones().filter(pk=thing["milestone"].pk)
    )
    if seen.exists():
        Acceptance.objects.get_or_create(
            current=True, **thing, defaults={"project": project, "since": now}
        )


def _home(project, thing):
    """Clients see a report where they have written it, also when the task was moved."""
    report = getattr(thing.get("task"), "client_report", None)
    return report.project if report else project


def _opened(**thing):
    rows = Acceptance.objects.filter(current=True, **thing)
    rows.filter(state=WAITING).delete()
    rows.update(current=False)


def comment_written(comment):
    """The first thing that we write for the client is the answer."""
    report = getattr(comment.task, "client_report", None)
    if report and comment.for_client and comment.author.is_staff:
        report.task = comment.task
        note_answer(report, comment.created_at or timezone.now())
