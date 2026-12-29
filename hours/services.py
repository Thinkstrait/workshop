"""Entering, changing and deleting hours. Everything that does it must come through here.

As in tasks.services: call it inside a transaction, with what was read in that same transaction.
The rules are partly checked after writing, so a Refused must end the transaction and undo it."""

from datetime import date

from django.core.exceptions import PermissionDenied
from django.db.models import Sum
from django.utils import timezone

from tasks.services import Refused
from workshop.says import listed, month_text, say

from .amounts import DAY, show
from .models import Entry, EntryChange, Month, WorkKind

EARLIEST = date(2000, 1, 1)  # before that it is a slip of the pen, like 0207


def enter(user, task, person, day, minutes, kind, note="", check_sum=True):
    """The caller has made sure that the user can work on the task, that they manage its project if
    the person is somebody else, and that this person can work on it."""
    _check_day(user, person, day)
    _check_minutes(minutes)
    entry = Entry.objects.create(
        task=task, user=person, day=day, minutes=minutes, kind=kind, note=note
    )
    _record(user, task, EntryChange.What.ENTERED, person, person, new=_as_text(entry))
    if check_sum:
        check_sum_of(user, person, day)
    return entry


def change(user, entry, /, check_sum=True, **values):
    """values: those of user, day, minutes, kind and note that are to be set. Returns whether
    anything is different now."""
    if all(getattr(entry, name) == value for name, value in values.items()):
        return False
    _check_not_billed(entry)
    _check_day(user, entry.user, entry.day)
    before, owner = _as_text(entry), entry.user
    for name, value in values.items():
        setattr(entry, name, value)
    _check_day(user, entry.user, entry.day)
    _check_minutes(entry.minutes)
    entry.version += 1
    entry.save()
    after = _as_text(entry)
    if owner != entry.user:
        before = say("{name}: {entry}", name=owner.name, entry=before)
        after = say("{name}: {entry}", name=entry.user.name, entry=after)
    _record(user, entry.task, EntryChange.What.CHANGED, owner, entry.user, before, after)
    if check_sum:
        check_sum_of(user, entry.user, entry.day)
    return True


def delete(user, entry):
    _check_not_billed(entry)
    _check_day(user, entry.user, entry.day)
    text = _as_text(entry)
    _record(user, entry.task, EntryChange.What.DELETED, entry.user, entry.user, old=text)
    entry.delete()


def require_change(user, entry, rights):
    if entry.user != user and not rights.manage:
        raise PermissionDenied(
            say("Only a manager of this project can change the hours of others.")
        )


def _record(user, task, what, owner, new_owner, old="", new=""):
    EntryChange.objects.create(
        user=user,
        person=owner if owner != user else new_owner,
        what=what,
        project_id=task.project_id,
        number=task.pk,
        title=task.title,
        old=old,
        new=new,
    )


def _as_text(entry):
    note = f", “{entry.note}”" if entry.note else ""
    return listed([say("{day}", day=entry.day), entry.time, f"{entry.kind}{note}"])


# The rules


def _check_minutes(minutes):
    if minutes < 1:
        raise Refused(("time", say("Enter more than 0 hours.")))
    if minutes > DAY:
        raise Refused(("time", say("A day has only 24 hours.")))


def _check_day(user, person, day):
    if day > timezone.localdate():
        raise Refused(
            ("day", say("{day} is in the future. Enter hours when they are done.", day=day))
        )
    if day < EARLIEST:
        raise Refused(("day", say("{day} is too long ago. Is the year right?", day=day)))
    if reason := why_closed(user, person, day, state_of(person, day)):
        raise Refused(("day", reason))


def why_billed(entry):
    """Why nobody can change this entry, whatever its month; "" if it isn't on an invoice."""
    if hasattr(entry, "billed"):  # see money.models
        return say("These hours are on an invoice, so nobody can change or delete them any more.")
    return ""


def _check_not_billed(entry):
    if reason := why_billed(entry):
        raise Refused((None, reason))


def state_of(person, day):
    month = Month.objects.filter(user=person, first=day.replace(day=1)).first()
    return month.state if month else Month.OPEN


def why_closed(user, person, day, state):
    """Why this user can't change the hours of the person in the month of the day; "" if they can.
    What is handed in, a manager can still correct, until it is approved."""
    month = month_text(day) + ("" if user == person else say(" of {name}", name=person.name))
    if state == Month.APPROVED:
        return say("{month} is approved, so nobody can change its hours any more.", month=month)
    if state == Month.HANDED_IN and user == person:
        return say(
            "You have handed in {month}, so you can't change it any more. A manager can give it back to you.",
            month=month,
        )
    return ""


def check_sum_of(user, person, day):
    """All projects together, also those that the user can't see: so others only learn that it is
    too much, and not how much it is."""
    total = Entry.objects.filter(user=person, day=day).aggregate(sum=Sum("minutes"))["sum"] or 0
    if total > DAY:
        who = (
            say("you would have {total} hours", total=show(total))
            if user == person
            else f"{person.name} would"
        )
        have = "" if user == person else say(" have more than 24 hours")
        raise Refused(
            (
                "time",
                say(
                    "On {day} {who}{have}, all projects together. More than 24 hours on a day aren't possible.",
                    day=day,
                    who=who,
                    have=have,
                ),
            )
        )


def kind_for(person, task):
    """The kind of work when nobody chooses one, in the week sheet and with the clock: the one that
    the person had last on this task, otherwise the first in the list."""
    kinds = list(WorkKind.objects.filter(active=True))
    last = Entry.objects.filter(user=person, task=task).order_by("-pk").first()
    return last.kind if last and last.kind in kinds else kinds[0]
