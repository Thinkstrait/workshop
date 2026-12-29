"""Tasks that come back. A row begins with the task on which somebody has set it, and each new one is
made from the newest one that there is: so what is changed in that goes on in the next ones.

By the calendar, the daily work makes them (inbox.daily). The rhythm always counts from its first
day, never from the last task: so a date that falls on a free day moves only its own task, and the
31st stays the 31st after a shorter month. After done, services.update_task calls after_closing.

Call everything inside a transaction."""

from calendar import monthrange
from datetime import date, timedelta
from itertools import takewhile

from django.db import transaction
from django.utils import timezone

from inbox.models import Reason
from inbox.on_tasks import tell_new_task
from inbox.tell import Teller
from people.models import Team, User
from projects.access import managers_of
from projects.models import WEEKDAYS
from projects.workdays import workdays_of
from workshop.says import listed, say

from .copies import earliest_of, make_copies, with_subtasks
from .fields import TEAM, key_of
from .models import Repeat, Task
from .services import Refused

DAY = timedelta(days=1)
AT_ONCE = 100  # so many tasks of a row at most are made in one go
CALENDAR, AFTER = Repeat.Way.CALENDAR, Repeat.Way.AFTER


# The rhythm


def _in_month(day, months, wanted):
    """So many months after the day, on the wanted day or on the last one of a shorter month"""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    if not 1 <= year <= 9999:
        raise OverflowError
    return date(year, month + 1, min(wanted, monthrange(year, month + 1)[1]))


def _last_working_day(day, months, workdays):
    return workdays.on_or_before(_in_month(day, months, 31))


def _monday(day):
    return day.toordinal() - day.weekday()


def _dates(repeat, after, workdays):
    """The dates of the rhythm after this day, one by one. They can be free days."""
    begin, every, unit = repeat.begin, repeat.every, repeat.unit
    if unit in (Repeat.Unit.DAYS, Repeat.Unit.WEEKS):
        step = every * (7 if unit == Repeat.Unit.WEEKS else 1)
        number = max((after - begin).days // step + 1, 0)
        while True:
            yield begin + timedelta(days=number * step)
            number += 1
    elif unit == Repeat.Unit.WEEKDAYS:
        day = max(after + DAY, begin)
        while True:
            in_rhythm = (_monday(day) - _monday(begin)) // 7 % every == 0
            if in_rhythm and str(day.isoweekday()) in repeat.weekdays:
                yield day
            day += DAY
    else:
        months = 0
        while True:
            if unit == Repeat.Unit.LAST:
                day = _last_working_day(begin, months, workdays)
            else:
                day = _in_month(begin, months, begin.day)
            if day > after and day >= begin:
                yield day
            months += every


def upcoming(repeat, workdays, on=None):
    """(date of the rhythm, day on which its task begins) of the next one by the calendar, or None.
    on: the day of the daily work; what it has passed over while the row was paused is made only on
    the very day."""
    if repeat.times and repeat.made >= repeat.times:
        return None
    try:
        for day in _dates(repeat, repeat.last_date, workdays):
            if repeat.until and day > repeat.until:
                return None
            begins = workdays.on_or_after(day)
            if begins <= repeat.last_day:  # several dates on the same free days: one task
                continue
            if repeat.passed and begins <= repeat.passed and begins != on:
                continue
            return day, begins
    except OverflowError:
        return None


def _after(repeat, closed, workdays):
    """Like upcoming, for the task that comes after one that was closed on this day. Only this day
    counts then, not the first one of the row."""
    if repeat.times and repeat.made >= repeat.times:
        return None
    every, unit = repeat.every, repeat.unit
    try:
        if unit in (Repeat.Unit.DAYS, Repeat.Unit.WEEKS):
            day = closed + timedelta(days=every * (7 if unit == Repeat.Unit.WEEKS else 1))
        elif unit == Repeat.Unit.MONTHS:
            day = _in_month(closed, every, closed.day)
        elif unit == Repeat.Unit.WEEKDAYS:
            day = closed + timedelta(days=7 * (every - 1) + 1)
            while str(day.isoweekday()) not in repeat.weekdays:
                day += DAY
        else:
            day = _last_working_day(closed, every - 1, workdays)
            if day <= closed:
                day = _last_working_day(closed, every, workdays)
        if repeat.until and day > repeat.until:
            return None
        return day, workdays.on_or_after(day)
    except OverflowError:
        return None


# What the page of a task shows


def newest_of(repeat):
    """The task from which the next one is made; None if all were deleted"""
    return repeat.tasks.select_related("project", "status", "parent").order_by("-pk").first()


def next_day(task):
    """The day on which the next one begins, None if there is none or nobody can know it yet."""
    repeat = task.repeat
    if repeat.way == AFTER:
        following = repeat.tasks.filter(pk__gt=task.pk).order_by("pk").first()
        return following and (following.start or following.due)
    if repeat.paused:
        return None
    found = upcoming(repeat, workdays_of(task.project))
    return found and found[1]


def describe(repeat):
    """Like: every 2 weeks, from 2027-05-03 until 2027-12-31"""
    if repeat.unit == Repeat.Unit.LAST:
        text = say("on the last working day of ") + (
            say("the month")
            if repeat.every == 1
            else say("every {every} months", every=repeat.every)
        )
    elif repeat.unit == Repeat.Unit.WEEKDAYS:
        names = [name for number, name in WEEKDAYS if number in repeat.weekdays]
        weeks = "" if repeat.every == 1 else say(", every {every} weeks", every=repeat.every)
        text = say("on {names}{weeks}", names=listed(names), weeks=weeks)
    elif repeat.every == 1:
        text = say(f"every {repeat.unit.removesuffix('s')}")
    else:
        text = say(f"every {{every}} {repeat.unit}", every=repeat.every)
    if repeat.way == AFTER:
        text += say(", counted from when the last one is closed")
    until = say(" until {until}", until=repeat.until) if repeat.until else ""
    return say("{text}, from {begin}{until}", text=text, begin=repeat.begin, until=until)


# Setting it


def save_repeat(task, user, values):
    """values: every, unit, weekdays, way, begin, until, times. For a task that belongs to a row
    already, it changes how the row goes on. Returns the tasks that were made at once."""
    if task.project.is_template:
        raise Refused((None, say("In a template no task comes back, because nobody works on it.")))
    workdays, repeat = workdays_of(task.project), task.repeat or Repeat(made_by=user)
    for name, value in values.items():
        setattr(repeat, name, value)
    try:
        if repeat.made == 1:  # the first task is the one of the first day
            repeat.last_date, repeat.last_day = repeat.begin, workdays.on_or_after(repeat.begin)
        else:
            repeat.last_date = repeat.begin - DAY
    except OverflowError:
        raise Refused(("repeat_from", say("This day is too far away."))) from None
    if repeat.way == CALENDAR and _how_many(repeat, workdays) > AT_ONCE:
        raise Refused(
            (
                "repeat_from",
                say(
                    "More than {AT_ONCE} tasks would be made at once, because the first day is so long ago. Choose a later one.",
                    AT_ONCE=AT_ONCE,
                ),
            )
        )
    repeat.version += bool(repeat.pk)
    repeat.save()
    if task.repeat_id != repeat.pk:
        task.repeat = repeat
        Task.objects.filter(pk=task.pk).update(repeat=repeat)
    return _go_on(repeat, user)


def _how_many(repeat, workdays):
    """How many are due by today, but it doesn't count much further than AT_ONCE"""
    today, count = timezone.localdate(), 0
    dates = _dates(repeat, repeat.last_date, workdays)
    try:
        for day in takewhile(lambda day: day <= min(today, repeat.until or today), dates):
            count += workdays.on_or_after(day) > repeat.last_day
            if count > AT_ONCE:
                break
    except OverflowError:
        pass
    return min(count, repeat.times - repeat.made) if repeat.times else count


def pause(repeat):
    repeat.paused = True
    repeat.version += 1
    repeat.save()


def resume(repeat, user):
    """What fell on the days of the pause isn't made afterwards. Returns the tasks that were made at
    once."""
    if not repeat.paused:
        return []
    yesterday = timezone.localdate() - DAY
    repeat.paused, repeat.passed = False, max(repeat.passed or yesterday, yesterday)
    repeat.version += 1
    repeat.save()
    made = _go_on(repeat, user)
    if repeat.way == CALENDAR and (newest := newest_of(repeat)):
        # The daily work of today may be done already.
        today = timezone.localdate()
        found = upcoming(repeat, workdays_of(newest.project), on=today)
        if found and found[1] == today:
            made += _make(repeat, *found, user)
    return made


def stop(repeat):
    """Its tasks stay as they are."""
    repeat.delete()


def _go_on(repeat, user):
    """After done, and the newest one is closed already"""
    newest = newest_of(repeat)
    if repeat.way != AFTER or repeat.paused or not newest or newest.is_open:
        return []
    closed = timezone.localdate(newest.stays.last().begin)
    if found := _after(repeat, closed, workdays_of(newest.project)):
        day, begins = found
        if begins < timezone.localdate():
            begins = workdays_of(newest.project).on_or_after(timezone.localdate())
        return _make(repeat, day, begins, user)
    return []


# Making the next one


def after_closing(task, user):
    """The task was closed, and perhaps some above it. Returns sentences for the person."""
    notes = []
    while task:
        if task.repeat_id and not task.is_open:
            for made in _go_on(task.repeat, user):
                notes.append(
                    say(
                        "{number} “{title}” comes back: the next one is task {number_2}, and begins on {start}.",
                        number=task.pk,
                        title=task.title,
                        number_2=made.pk,
                        start=made.start or made.due,
                    )
                )
        task = task.parent
    return notes


def make_due(day):
    """Part of the daily work: makes what is due by this day. Returns how many."""
    count = 0
    for repeat in Repeat.objects.filter(way=CALENDAR).select_related("made_by").order_by("pk"):
        newest = newest_of(repeat)
        if newest is None:
            continue
        if repeat.paused or newest.project.archived or newest.project.is_template:
            if repeat.passed is None or repeat.passed < day:
                repeat.passed = day
                repeat.save()
            continue
        workdays = workdays_of(newest.project)
        for _ in range(AT_ONCE):
            found = upcoming(repeat, workdays, on=day)
            if not found or found[1] > day:
                break
            count += len(_make(repeat, *found, None, day))
    return count


def _make(repeat, date_of_rhythm, begins, actor, day=None):
    """Returns the new task in a list, which is empty if a rule forbids it: then the managers get to
    know why, and the row goes on with the next date. actor: who has caused it, None for the daily
    work; day: its day."""
    newest, teller = newest_of(repeat), Teller(actor, day)
    silent = Teller(None, day)  # so also a manager who does it gets the message
    repeat.last_date, repeat.last_day = date_of_rhythm, begins
    managers = managers_of(newest.project).values_list("pk", flat=True)
    waiting = {person: {Reason.WAITING} for person in managers}
    try:
        with transaction.atomic():
            copies = _copy(repeat, newest, begins)
    except Refused as refusal:
        repeat.save()
        reasons = " ".join(reason for _, reason in refusal.reasons)
        line = say(
            "It should have come back on {begins}, but that isn't possible: {reasons}",
            begins=begins,
            reasons=reasons,
        )
        silent.tell(waiting, project=newest.project, task=newest, lines=[line])
        return []
    made = copies.by_number[newest.pk]
    Task.objects.filter(pk=made.pk).update(repeat=repeat)
    made.repeat = repeat
    repeat.made += 1
    repeat.wanted = {str(number): key_of(who) for number, who in copies.without.items()}
    repeat.save()
    for copy in copies.by_number.values():
        tell_new_task(copy, actor, teller)
        if who := copies.without.get(copy.pk):
            line = say(
                "It came back without a person, because {who}. Please give it to somebody.",
                who=_why(who),
            )
            silent.tell(waiting, project=copy.project, task=copy, lines=[line])
    return [made]


def _why(who):
    if isinstance(who, Team):
        return say("the team “{name}” can't work in this project", name=who.name)
    if not who.is_active:
        return say("{name} is locked", name=who.name)
    return say("{name} can't work in this project any more", name=who.name)


def _wanted(key):
    """The person or the team with this key, see fields.key_of"""
    if key.startswith(TEAM):
        return Team.objects.filter(pk=key.removeprefix(TEAM)).first()
    return User.objects.filter(pk=key).first()


def _copy(repeat, newest, begins):
    originals, workdays = with_subtasks(newest), workdays_of(newest.project)
    for task in originals:
        if task.given_to is None and (key := repeat.wanted.get(str(task.pk))):
            task.given_to = _wanted(key)  # perhaps they can have it again
    parent, above = newest.parent, newest.parent
    while above:
        if above.status.finished:
            parent = None
        above = above.parent
    first = earliest_of(originals)
    steps = first and workdays.number(begins) - workdays.number(workdays.on_or_after(first))

    def days_of(task):
        if first is None:
            return begins, None, None
        try:
            days = [day and workdays.shift(day, steps) for day in (task.start, task.due)]
            if all(days):
                length = task.length or max(workdays.count(task.start, task.due), 1)
                return days[0], workdays.last_of(days[0], length), length
            return *days, None
        except OverflowError:
            raise Refused((None, say("it would be moved out of the calendar."))) from None

    return make_copies(originals, repeat.made_by, newest.project, days_of, under=parent)
