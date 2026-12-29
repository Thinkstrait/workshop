"""The months of a person: what was worked, what was due, how much is over, and handing them in."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q, Sum
from django.utils import timezone

from inbox.tell import tell_waiting
from people.models import User
from projects.access import managed_projects
from projects.models import Role
from projects.workdays import weekdays
from tasks.services import Refused
from workshop.says import month_text, say, word

from .amounts import show
from .models import Clock, Entry, Month, WeekHours


def next_month(first):
    return (first + timedelta(days=32)).replace(day=1)


def last_of(first):
    return next_month(first) - timedelta(days=1)


def this_month():
    return timezone.localdate().replace(day=1)


def last_month():
    return (this_month() - timedelta(days=1)).replace(day=1)


class Due:
    """What people have to work: for each day from Monday to Friday that isn't a holiday, a fifth of
    the weekly hours that are set for that day."""

    def __init__(self, users):
        """users: people or their numbers"""
        self.workdays = weekdays()
        self.settings = defaultdict(list)  # {number of the person: [(valid from, minutes)]}
        for setting in WeekHours.objects.filter(user__in=users).order_by("valid_from"):
            self.settings[setting.user_id].append((setting.valid_from, setting.minutes))

    def begin(self, user_id):
        """The day of the first setting, or None"""
        settings = self.settings.get(user_id)
        return settings[0][0] if settings else None

    def in_month(self, user_id, first):
        """In whole minutes. Also for the present month this is that of all its days."""
        settings, end = self.settings.get(user_id, []), last_of(first)
        weeks = 0  # added up first and divided at the end, so that nothing is lost by rounding
        for i, (begin, minutes) in enumerate(settings):
            until = end
            if i + 1 < len(settings):
                until = min(end, settings[i + 1][0] - timedelta(days=1))
            begin = max(begin, first)
            if begin <= until:
                weeks += self.workdays.count(begin, until) * minutes
        return int((Decimal(weeks) / 5).quantize(Decimal(1), ROUND_HALF_UP))


@dataclass
class MonthRow:
    first: date
    worked: int
    due: int
    balance: int | None  # None: before the first setting there is nothing to compare with
    record: Month | None

    @property
    def name(self):
        return f"{self.first:%Y-%m}"

    @property
    def state(self):
        return self.record.state if self.record else Month.OPEN

    @property
    def is_open(self):
        return self.state == Month.OPEN

    @property
    def is_over(self):
        return self.first < this_month()

    @property
    def worked_text(self):
        return show(self.worked)

    @property
    def due_text(self):
        return show(self.due)

    @property
    def balance_text(self):
        return "–" if self.balance is None else show(self.balance)


def months_of(user):
    """Those that have hours, are due or were handed in, the newest first."""
    due = Due([user.pk])
    begin = due.begin(user.pk)
    worked, counted = defaultdict(int), defaultdict(int)
    days = Entry.objects.filter(user=user).order_by().values_list("day").annotate(Sum("minutes"))
    for day, minutes in days:
        first = day.replace(day=1)
        worked[first] += minutes
        if begin and day >= begin:  # what was worked before isn't overtime
            counted[first] += minutes
    records = {record.first: record for record in user.months.select_related("judge")}
    starts = [*worked, *records]
    if begin and begin <= last_of(this_month()):
        starts.append(begin.replace(day=1))
    rows, balance = [], 0
    first = min(starts, default=next_month(this_month()))
    end = max([this_month(), *starts])
    while first <= end:
        hours_due = due.in_month(user.pk, first)
        balance += counted[first] - hours_due
        if worked[first] or hours_due or first in records:
            compared = bool(begin) and begin <= last_of(first)
            rows.append(
                MonthRow(
                    first,
                    worked[first],
                    hours_due,
                    balance if compared else None,
                    records.get(first),
                )
            )
        first = next_month(first)
    return rows[::-1]


# Handing in and approving. Call inside a transaction.


def hand_in(user, first):
    row = next((row for row in months_of(user) if row.first == first), None)
    if row is None or first > this_month():
        raise Refused(
            (None, say("There is nothing to hand in for {first}.", first=month_text(first)))
        )
    if not row.is_open:
        raise Refused(
            (
                None,
                say("{first} is {state} already.", first=month_text(first), state=word(row.state)),
            )
        )
    clock = Clock.objects.filter(user=user).first()
    if clock and timezone.localdate(clock.started_at) <= last_of(first):
        raise Refused(
            (
                None,
                say(
                    "Your clock is running, and its hours belong to {first}. Stop it first.",
                    first=month_text(first),
                ),
            )
        )
    month = row.record or Month(user=user, first=first)
    month.handed_in_at, month.judge, month.reason = timezone.now(), None, ""
    month.round += 1
    month.save()
    # The Teller itself leaves out those who don't judge it.
    judges = User.objects.filter(Q(is_admin=True) | Q(member_of__role=Role.MANAGER)).distinct()
    tell_waiting(
        user, judges.values_list("pk", flat=True), say("Please approve them."), month=month
    )


def to_be_judged_by(user):
    """The months that were handed in and that this person can approve: they manage a project in
    which there are hours of that month. The administrator can do it for all, also their own."""
    waiting = Month.objects.filter(handed_in_at__isnull=False, approved_at=None)
    waiting = waiting.select_related("user").order_by("first", "user__name", "user__email")
    return only_judged_by(user, waiting)


def only_judged_by(user, months):
    """Those of the months that are this person's business, whatever their state"""
    if user.is_admin:
        return list(months)
    months = [month for month in months if month.user_id != user.pk]
    if not months:
        return []
    days = Entry.objects.filter(
        user__in={month.user_id for month in months}, task__project__in=managed_projects(user)
    ).values_list("user", "day")
    here = {(person, day.replace(day=1)) for person, day in days.distinct()}
    return [month for month in months if (month.user_id, month.first) in here]


def approve(user, month):
    month.approved_at, month.judge = timezone.now(), user
    month.save()


def give_back(user, month, reason):
    if not reason:
        raise Refused(
            (None, say("Please give the reason, so that the person knows what to change."))
        )
    month.handed_in_at, month.judge, month.reason = None, user, reason
    month.save()


def not_handed_in(first):
    """[(person, worked, due)] for everybody who has to hand in this month and hasn't."""
    entries = Entry.objects.filter(day__range=(first, last_of(first))).order_by()
    worked = dict(entries.values_list("user").annotate(Sum("minutes")))
    done = set(
        Month.objects.filter(first=first, handed_in_at__isnull=False).values_list("user", flat=True)
    )
    people = User.objects.staff().exclude(pk__in=done)
    due = Due([person.pk for person in people])
    rows = [(p, worked.get(p.pk, 0), due.in_month(p.pk, first)) for p in people]
    return [row for row in rows if row[1] or row[2]]
