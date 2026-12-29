"""What happened in a project in a week, in sentences for its managers"""

from datetime import datetime, time, timedelta

from django.db.models import Sum
from django.utils import timezone

from custom.models import Status
from hours.amounts import show
from hours.models import Entry
from tasks.models import Stay
from workshop.says import listed, say

MANY = 5  # more tasks than this are not listed by name


def monday_of(day):
    return day - timedelta(days=day.weekday())


def _begin_of(day):
    return timezone.make_aware(datetime.combine(day, time.min))


def summary_of(project, day):
    """About the week before that of the day; what is late, is so on the day itself."""
    monday = monday_of(day)
    first = monday - timedelta(days=7)
    week = _begin_of(first), _begin_of(monday)
    late = project.tasks.open().filter(due__lt=day)
    new = project.tasks.filter(created_at__gte=week[0], created_at__lt=week[1])
    hours = Entry.objects.filter(task__project=project, day__gte=first, day__lt=monday)
    minutes = hours.aggregate(sum=Sum("minutes"))["sum"] or 0
    return [
        say("The week from {first} to {monday}", first=first, monday=monday - timedelta(days=1)),
        _tasks(say("Finished"), _finished(project, *week)),
        _tasks(say("New"), new),
        _tasks(say("Late now"), late),
        say("Hours worked: {minutes}", minutes=show(minutes)),
    ]


def _finished(project, begin, end):
    """Those that are finished and became so in this time. From “done” to another status that also
    means finished doesn't count again."""
    done = project.tasks.filter(status__closed=True).exclude(status=Status.CANCELLED)
    changed = Stay.objects.filter(begin__gte=begin, begin__lt=end).values("task")
    since = {}  # {task: since when it is finished}
    stays = Stay.objects.filter(task__in=done.filter(pk__in=changed)).select_related("status")
    for stay in stays:  # the oldest first
        if not stay.status.finished:
            since.pop(stay.task_id, None)
        else:
            since.setdefault(stay.task_id, stay.begin)
    return done.filter(pk__in=[pk for pk, at in since.items() if begin <= at < end])


def _tasks(label, tasks):
    count = tasks.count()
    names = [f"{pk} “{title}”" for pk, title in tasks.values_list("pk", "title")[:MANY]]
    if count > MANY:
        names.append(say("{count} more", count=count - MANY))
    if not names:
        return listed([label, str(count)], ": ")
    return say("{label}: {count} ({names})", label=label, count=count, names=listed(names))
