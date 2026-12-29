"""The work of a day: tasks that come back, what is late or due tomorrow, reminders, the summaries,
saved tables, approvals whose last day is over, what clients accept by not reacting, and throwing
away what was read or deleted long ago.

It happens by itself when the first signed-in person opens a page on that day, see
inbox.middleware: before that nobody could have seen it. So days on which the server was off, or
nobody was there, are left out, and there is one message for a task and not one for each of them.
The administrator can do it by hand for any day. Whatever was told for a day isn't told again."""

import logging
from datetime import datetime, time, timedelta

from django.db import transaction
from django.utils import timezone

from approvals.services import decide_by_time
from clients.services import accept_by_time
from hooks.cleaning import throw_away_sent
from keep.cleaning import daily as clean
from projects.models import Member, Role
from projects.workdays import workdays_of_all
from tables.sending import send_tables
from tasks.bin import empty_bin
from tasks.models import Task
from tasks.repeats import make_due
from workshop.says import say

from .models import DailyRun, Message, Reason, Told
from .summary import monday_of, summary_of
from .tell import Teller

KEPT = timedelta(days=90)  # after it was read

log = logging.getLogger("django.inbox")
_done = None  # the last day that this process knows to be done


def by_itself():
    global _done
    today = timezone.localdate()
    if _done == today:
        return
    if not DailyRun.objects.filter(day=today).exists():
        with transaction.atomic():
            # Another process can have been quicker.
            if not DailyRun.objects.filter(day=today).exists():
                this_week = DailyRun.objects.filter(day__gte=monday_of(today), day__lt=today)
                run(today, summaries=not this_week.exists())
                DailyRun.objects.create(day=today)
    _done = today


def run(day, summaries=True):
    """Call it inside a transaction. Returns how much there was of everything: {what: number}"""
    throw_away_sent(timezone.localdate())
    came_back = make_due(day)  # first, because there can be something to tell about them
    teller = Teller(day=day)
    return {
        "tasks that came back": came_back,
        "deleted tasks thrown away": empty_bin(day),
        "approvals decided, because their last day is over": decide_by_time(day),
        "accepted, because no client has reacted": accept_by_time(day),
        "messages that came back": _bring_back(day, teller.now),
        "old messages deleted": _throw_away(day),
        "messages about late tasks": _tell_days(teller, Reason.LATE),
        "messages about tasks that are due tomorrow": _tell_days(teller, Reason.DUE_TOMORROW),
        "summaries": _tell_summaries(teller) if summaries else 0,
        "saved tables": send_tables(teller, Once(day)),
        # Never for a day that is still to come: what is gone can't be brought back.
        "finished projects cleaned": clean(min(day, timezone.localdate())),
    }


def _bring_back(day, now):
    waiting = Message.objects.filter(later_day__lte=day)
    return waiting.update(later_day=None, read_at=None, at=now, day=day)


def _throw_away(day):
    """What was made or came back for a day can't be older than that day, also if somebody has
    worked through days that are still to come."""
    limit = day - KEPT
    begin = timezone.make_aware(datetime.combine(limit, time.min))
    old = Message.objects.filter(read_at__lt=begin, day__lt=limit, later_day=None)
    count = old.count()
    old.delete()
    return count


class Once:
    """What was told for a day or a week already"""

    def __init__(self, day):
        self.begin = f"{day.isoformat()}|"
        keys = Told.objects.filter(key__gte=self.begin, key__lt=f"{day.isoformat()}}}")
        self.keys = set(keys.values_list("key", flat=True))

    def _key(self, person, reason, thing):
        return f"{self.begin}{reason}|{thing}|{person}"

    def was_told(self, person, reason, thing):
        return self._key(person, reason, thing) in self.keys

    def tell(self, teller, person, reason, thing, **more):
        """thing: the number of what it is about"""
        key = self._key(person, reason, thing)
        if key in self.keys or not teller.tell({person: {reason}}, **more):
            return 0
        Told.objects.create(key=key)
        return 1


def _tell_days(teller, reason):
    day, count = teller.day, 0
    days = {"due__lt": day} if reason == Reason.LATE else {"due": day + timedelta(days=1)}
    tasks = Task.objects.listed().open().filter(assignee__in=teller.people, **days)
    workdays, once = workdays_of_all(), Once(day)
    for task in tasks.select_related("project"):
        if workdays[task.project_id].works(day):
            line = say(
                f"Its last day {'was' if reason == Reason.LATE else 'is'} {{due}}.", due=task.due
            )
            count += once.tell(
                teller, task.assignee_id, reason, task.pk,
                project=task.project, task=task, lines=[line],
            )  # fmt: skip
    return count


def _tell_summaries(teller):
    """For each manager of a project. The administrator gets one only as such a manager."""
    once, count, lines = Once(monday_of(teller.day)), 0, {}
    managers = Member.objects.filter(
        role=Role.MANAGER, project__is_template=False, project__archived_at=None
    ).select_related("project")
    for one in managers.order_by("-project__name", "-project__key", "pk"):  # the last is on top
        if one.project_id not in lines:
            lines[one.project_id] = summary_of(one.project, teller.day)
        count += once.tell(
            teller, one.user_id, Reason.SUMMARY, one.project_id,
            project=one.project, lines=lines[one.project_id],
        )  # fmt: skip
    return count
