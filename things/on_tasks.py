"""When tasks move, what is reserved for them moves along. tasks.services calls this."""

from collections import defaultdict

from projects.workdays import workdays_of_all

from .days import full_day, in_days, moved_along
from .models import Reservation


def move_along(numbers):
    """numbers: of the tasks that may have other days now. Returns two lists of reservations: those
    that moved, and those that couldn't, because the thing isn't free then."""
    found = Reservation.objects.filter(task__in=numbers).select_related("task", "thing")
    by_thing, moved, stuck = defaultdict(dict), [], []
    workdays = None
    for one in found:
        old, new = in_days(one.task_start, one.task_due), in_days(one.task.start, one.task.due)
        if new is None or old == new and not one.to_check:
            continue
        workdays = workdays or workdays_of_all()
        target = one.first, one.last
        if old and old != new:
            try:
                target = moved_along(target, old, new, workdays[one.task.project_id])
            except OverflowError:
                target = None
        by_thing[one.thing][one] = target
    for thing, targets in by_thing.items():
        placed = _place(thing, targets)
        for one, target in targets.items():
            if one in placed:
                one.task_start, one.task_due = one.task.start, one.task.due
                one.to_check = False
                if target != (one.first, one.last):
                    moved.append(one)
                one.first, one.last = target
            else:
                one.to_check = True
                stuck.append(one)
            one.save()
    return moved, stuck


def _place(thing, targets):
    """Which of the reservations can go to their new days. They move together, so they aren't in
    each other's way; but whoever can't move keeps the old days, and then others perhaps can't get
    those. So it begins anew without them, until everybody has a place."""
    others = Reservation.objects.filter(thing=thing).exclude(pk__in=[one.pk for one in targets])
    others = list(others.values_list("first", "last"))
    going = {one: target for one, target in targets.items() if target}
    while True:
        taken = others + [(one.first, one.last) for one in targets if one not in going]
        stuck = []
        for one, target in going.items():
            if full_day(*target, taken, thing.how_many):
                stuck.append(one)
            else:
                taken.append(target)
        if not stuck:
            return set(going)
        for one in stuck:
            del going[one]
