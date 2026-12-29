"""The clock of a person: start, stop, and what it becomes. Call inside a transaction."""

from datetime import UTC, datetime, time, timedelta

from django.utils import timezone

from tasks.services import Refused

from .amounts import DAY
from .models import Clock
from .services import enter, kind_for, state_of, why_closed

MINUTE = timedelta(minutes=1)


def clock_of(user):
    clocks = Clock.objects.select_related("task__project", "task__status")
    return clocks.filter(user=user).first()


def start_clock(user, task):
    """Returns the entries that come from the clock that ran until now."""
    running = clock_of(user)
    if running and running.task == task:
        return []
    entries = stop_clock(running) if running else []
    today = timezone.localdate()
    if reason := why_closed(user, user, today, state_of(user, today)):
        raise Refused((None, reason))
    Clock.objects.create(user=user, task=task, started_at=timezone.now())
    return entries


def stop_clock(clock):
    """Whoever could start it can stop it, also if they can't work in the project any more. If that
    is refused, it runs on."""
    kind = kind_for(clock.user, clock.task)
    entries = [
        enter(clock.user, clock.task, clock.user, day, minutes, kind)
        for day, minutes in parts(clock.started_at, timezone.now())
    ]
    clock.delete()
    return entries


def parts(begin, end):
    """[(day, minutes)] for each day on which it ran. Parts of a minute are rounded up. A day has at
    most 24 hours, also the one on which the clocks are put back."""
    begin, end = begin.astimezone(UTC), end.astimezone(UTC)
    if end <= begin:  # pressed twice in the same moment, or somebody has set the server's clock
        end = begin + MINUTE
    zone, found = timezone.get_current_timezone(), []
    day = begin.astimezone(zone).date()
    while begin < end:
        midnight = datetime.combine(day + timedelta(days=1), time.min, tzinfo=zone).astimezone(UTC)
        until = min(end, midnight)
        found.append((day, min(-((begin - until) // MINUTE), DAY)))
        begin, day = until, day + timedelta(days=1)
    return found
