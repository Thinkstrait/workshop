"""Messages as rows of the inbox"""

from django.urls import reverse

from people.models import User
from tasks.fields import LABELS, here
from tasks.models import Comment
from workshop.says import month_text, say, shown

from .models import Reason

LONGEST = 300  # characters of a comment


def rows_of(messages):
    """Each message gets .title, .address, .open (the link to it), .names (for whom it was meant)
    and .details."""
    messages = list(
        messages.select_related(
            "actor", "project", "task", "document", "meeting", "month__user", "hook"
        )
    )
    comments = Comment.objects.in_bulk({pk for one in messages for pk in one.comments})
    people = User.objects.in_bulk({pk for one in messages for pk in one.instead_of})
    for one in messages:
        one.title, one.address = _thing(one)
        # The page of a task marks its messages as read by itself.
        one.open = one.address if one.task_id else reverse("open-message", args=[one.pk])
        one.names = ", ".join(people[pk].name for pk in one.instead_of if pk in people)
        one.details = [_change(*change) for change in one.changes] + one.lines
        found = [comments[pk] for pk in one.comments if pk in comments]
        one.quotes = [_short(comment.text) for comment in found]
        one.is_summary = one.reason == Reason.SUMMARY
    return messages


def _thing(message):
    if message.reason == Reason.ACCOUNT:
        return say("Your account"), reverse("security")
    if message.reason == Reason.KEEP:
        return say("Finished projects"), reverse("keep")
    if message.figures:
        return message.figures["name"], reverse("sent-table", args=[message.pk])
    if message.task_id:
        return message.task.title, reverse("task", args=[message.task_id])
    if message.document_id:
        return message.document.title, reverse("document", args=[message.document_id])
    if message.meeting_id:
        meeting = message.meeting
        title = f"{meeting.title}, {shown(meeting.day)}"
        return title, reverse("meeting", args=[meeting.pk])
    if message.month_id:
        month = message.month
        return say(
            "Hours of {name} in {first}", name=month.user.name, first=month_text(month.first)
        ), reverse("approve")
    if message.hook_id:
        return say("Messages to {address}", address=message.hook.address), reverse("hooks")
    return message.project.name, reverse("project", args=[message.project.key])


def _change(field, old, new):
    old, new = here(field, old), here(field, new)
    if old == new:
        return say("{label}: again {new}", label=LABELS[field], new=new or say("nothing"))
    return f"{LABELS[field]}: {old or say('nothing')} → {new or say('nothing')}"


def _short(text):
    text = " ".join(text.split())
    return text if len(text) <= LONGEST else f"{text[:LONGEST].rstrip()} …"
