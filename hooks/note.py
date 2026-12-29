"""Something has happened that other systems want to hear of. The services call note(), in the
transaction of the change itself: so nothing is told that was undone, and nothing is forgotten when
the server stops. Afterwards the messages are written with what is true then, and sent by
hooks.sending."""

import json

from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from projects.access import managed_projects
from projects.models import Project
from workshop.says import in_english

from .models import Event, Hook, Sent

__all__ = ["Event", "note", "write_bodies"]


class _After:
    """What is done after the transaction. It also remembers whom there is to tell, so that a change
    of thousands of tasks doesn't look that up for each of them."""

    def __init__(self):
        hooks = Hook.objects.filter(is_on=True, owner__is_active=True).select_related("owner")
        self.hooks = [
            hook
            for hook in hooks
            if hook.owner.is_admin
            or managed_projects(hook.owner).filter(pk=hook.project_id).exists()
        ]
        # Nobody works in them, so nothing happens there.
        templates = (
            Project.objects.filter(is_template=True) if self.hooks else Project.objects.none()
        )
        self.templates = set(templates.values_list("pk", flat=True))

    def __call__(self):
        if self.hooks:
            write_bodies()


def _after():
    for _, function, _ in reversed(connection.run_on_commit):
        if isinstance(function, _After):
            return function
    return None


def note(event, project, thing, task=None):
    """project: it or its number; thing: the number of the task, comment, milestone or invoice; task:
    the number of the task that a comment belongs to"""
    project = getattr(project, "pk", project)
    after = _after()
    known = after is not None
    after = after or _After()
    kind = {Event.MILESTONE_CLOSED: "milestone", Event.INVOICE_ISSUED: "invoice"}.get(event, "task")
    Sent.objects.bulk_create(
        Sent(hook=hook, event=event, about=f"{kind} {task or thing}", thing=thing)
        for hook in after.hooks
        if event in hook.events
        and hook.project_id in (None, project)
        and project not in after.templates
    )
    if not known:
        # Taken back with everything else, if only a part of the transaction is undone.
        transaction.on_commit(after, robust=True)


@in_english
def write_bodies(before=None):
    """Writes the messages that have no text yet. If a task was changed several times in one go,
    the receiver would get the same several times: so there is only the first message then, and
    for a new task none about changes. before: only those that are older"""
    with transaction.atomic():
        empty = Sent.objects.filter(Q(body=""), state=Sent.State.WAITING)
        if before:
            empty = empty.filter(at__lt=before)
        rows = list(empty.order_by("pk"))
        found = {(row.hook_id, row.event, row.thing) for row in rows}
        kept, seen = [], set()
        for row in rows:
            key = row.hook_id, row.event, row.thing
            new = row.event == Event.TASK_CHANGED and (
                (row.hook_id, Event.TASK_MADE, row.thing) in found
            )
            if key not in seen and not new:
                kept.append(row)
            seen.add(key)
        contents = _contents(kept)
        written = []
        for row in kept:
            content = contents.get((_kind(row.event), row.thing))
            if content is not None:  # otherwise it was deleted at once
                now = timezone.localtime(row.at).isoformat(timespec="seconds")
                about = {"event": row.event, "at": now, _kind(row.event): content}
                row.body = json.dumps(about, ensure_ascii=False, cls=DjangoJSONEncoder)
                written.append(row)
        Sent.objects.bulk_update(written, ["body"], batch_size=200)
        left = {row.pk for row in rows} - {row.pk for row in written}
        for some in _parts(sorted(left)):
            Sent.objects.filter(pk__in=some).delete()


def _parts(numbers, size=500):
    return (numbers[i : i + size] for i in range(0, len(numbers), size))


def _kind(event):
    """Under which name the thing stands in the message"""
    return {
        Event.COMMENT: "comment",
        Event.MILESTONE_CLOSED: "milestone",
        Event.INVOICE_ISSUED: "invoice",
    }.get(event, "task")


def _contents(rows):
    """{(kind, number): what to send}. Whoever has a hook is a manager, so sees everything."""
    # Here, because the services of tasks use this file.
    from api import shown
    from money.models import Invoice
    from tasks.models import Comment, Milestone, Task

    numbers = {}
    for row in rows:
        numbers.setdefault(_kind(row.event), set()).add(row.thing)
    found = {}
    tasks = Task.objects.select_related("project", "type", "status", "assignee")
    for some in _parts(sorted(numbers.get("task", ()))):
        for content in shown.tasks(list(tasks.filter(pk__in=some)), lambda project: True):
            found["task", content["number"]] = content
    for some in _parts(sorted(numbers.get("comment", ()))):
        for one in Comment.objects.filter(pk__in=some).select_related("author", "task__project"):
            found["comment", one.pk] = shown.comment(one) | {"project": one.task.project.key}
    milestones = Milestone.objects.select_related("project")
    for one in milestones.filter(pk__in=numbers.get("milestone", ())):
        found["milestone", one.pk] = shown.milestone(one, sees_all=True)
    invoices = Invoice.objects.select_related("project", "cancels", "issued_by")
    for one in invoices.filter(pk__in=numbers.get("invoice", ())):
        found["invoice", one.pk] = shown.invoice(one)
    return found
