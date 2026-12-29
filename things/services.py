"""Reserving things. Everything that does it must come through here, inside a transaction."""

from django.utils import timezone

from tasks.services import Refused
from workshop.says import say

from .days import full_day
from .models import Reservation, Thing


def _taken(thing, first, last):
    found = thing.reservations.filter(first__lte=last, last__gte=first).order_by()
    return list(found.values_list("first", "last"))


def reserve(user, task, thing, first, last):
    if day := full_day(first, last, _taken(thing, first, last), thing.how_many):
        what = (
            say("“{thing}” is reserved already", thing=thing)
            if thing.how_many == 1
            else say(
                "All {how_many} of “{thing}” are reserved already",
                how_many=thing.how_many,
                thing=thing,
            )
        )
        raise Refused(("from", say("{what} on {day}.", what=what, day=day)))
    return Reservation.objects.create(
        thing=thing,
        task=task,
        first=first,
        last=last,
        task_start=task.start,
        task_due=task.due,
        made_by=user,
    )


def keep(reservation):
    """Somebody has checked it: it is right as it is, also with the new days of the task."""
    task = reservation.task
    reservation.task_start, reservation.task_due = task.start, task.due
    reservation.to_check = False
    reservation.save()


def save_thing(name, how_many):
    """With the name of one that is there, it sets how many of it there are."""
    thing = next((t for t in Thing.objects.all() if t.name.casefold() == name.casefold()), Thing())
    if thing.pk and how_many < thing.how_many:
        today = timezone.localdate()
        coming = list(thing.reservations.filter(last__gte=today).values_list("first", "last"))
        for first, _ in coming:
            day = max(first, today)
            count = sum(begin <= day <= end for begin, end in coming)
            if count > how_many:
                raise Refused(
                    (
                        "how_many",
                        say(
                            "On {day} there are {count} of “{thing}” reserved. Take reservations out first.",
                            day=day,
                            count=count,
                            thing=thing,
                        ),
                    )
                )
    thing.name, thing.how_many = name, how_many
    thing.save()
    return thing
