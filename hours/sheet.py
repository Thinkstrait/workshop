"""The week sheet: a person's tasks as rows, the days from Monday to Sunday as columns."""

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from django.utils import timezone

from custom.models import read_day
from projects.access import visible_projects, working_projects
from tasks.models import Task
from tasks.services import Refused
from workshop.says import in_format, say

from .amounts import HOW, read_minutes, show
from .models import Entry, Month, SheetRow
from .services import change, check_sum_of, delete, enter, kind_for, why_closed


def monday_of(text):
    """Of the week with the day in the address, otherwise of the present one"""
    raw = read_day(text or "")
    day = date.fromisoformat(raw) if raw else timezone.localdate()
    if not date(1, 1, 8) <= day <= date(9999, 12, 19):  # so that there is a week before and after
        day = timezone.localdate()
    return day - timedelta(days=day.weekday())


@dataclass
class Day:
    day: date
    sum: str
    free: bool  # there is nothing to enter: it is in the future, or its month is closed
    today: bool


@dataclass
class Cell:
    day: Day
    name: str
    text: str
    count: int  # of the entries in it
    wrong: bool


class Sheet:
    def __init__(self, user, monday):
        self.user, self.monday = user, monday
        self.dates = [monday + timedelta(days=n) for n in range(7)]
        self.visible = set(visible_projects(user).values_list("pk", flat=True))
        self.working = set(working_projects(user).values_list("pk", flat=True))
        self.entries = defaultdict(list)  # {(number of the task, day): [Entry]}
        entries = Entry.objects.filter(user=user, day__range=(self.dates[0], self.dates[-1]))
        for entry in entries.select_related("task__project", "kind", "user"):
            self.entries[entry.task_id, entry.day].append(entry)
        self.wished = set(
            SheetRow.objects.filter(user=user, monday=monday).values_list("task", flat=True)
        )

    def minutes(self, number, day):
        return sum(entry.minutes for entry in self.entries.get((number, day), ()))

    def tasks(self):
        """Those with hours in this week, those that were added, and what the person has to do."""
        with_hours = {number for number, _ in self.entries}
        tasks = Task.objects.select_related("project", "status")
        mine = tasks.open().filter(assignee=self.user, project__in=self.working)
        wished = tasks.filter(pk__in=self.wished, project__in=self.working)
        found = {t.pk: t for t in [*mine, *wished, *tasks.filter(pk__in=with_hours)]}
        return sorted(found.values(), key=lambda t: (t.project.name, t.project_id, t.pk))

    def add(self, *numbers):
        SheetRow.objects.bulk_create(
            [SheetRow(user=self.user, monday=self.monday, task_id=number) for number in numbers],
            ignore_conflicts=True,
        )
        self.wished |= set(numbers)

    def add_task(self, number):
        task = Task.objects.filter(pk=number, project__in=self.visible)
        task = task.select_related("project").first()
        if task is None:
            raise Refused((None, say("There is no task {number}.", number=number)))
        if task.project_id not in self.working:
            raise Refused((None, _reader(task)))
        self.add(number)

    def drop(self, number):
        SheetRow.objects.filter(user=self.user, monday=self.monday, task=number).delete()
        self.wished.discard(number)

    def add_last_week(self):
        """The tasks of the week before that the person can still use. Returns how many are new."""
        before = Sheet(self.user, self.monday - timedelta(days=7))
        there = {number for number, _ in before.entries} | before.wished
        tasks = Task.objects.filter(pk__in=there, project__in=self.working)
        new = set(tasks.values_list("pk", flat=True)) - {task.pk for task in self.tasks()}
        self.add(*new)
        return len(new)

    # For the page

    def closed_days(self):
        """{day: why it is closed}"""
        firsts = {day.replace(day=1) for day in self.dates}
        months = Month.objects.filter(user=self.user, first__in=firsts)
        states = {month.first: month.state for month in months}
        reasons = {
            day: why_closed(self.user, self.user, day, states.get(day.replace(day=1), Month.OPEN))
            for day in self.dates
        }
        return {day: reason for day, reason in reasons.items() if reason}

    def show(self, typed=None, seen=None, wrong=()):
        """Prepares .days, .rows ... for the template. typed: {(number, day): text}, what was
        entered and isn't saved; it stands in the cells instead of what is saved."""
        typed, seen, today = typed or {}, seen or {}, timezone.localdate()
        self.typed_in = False
        # A task that was taken from the person meanwhile keeps its row, so nothing typed is lost.
        self.wished |= {key[0] for key, text in typed.items() if _minutes_in(text)}
        closed = self.closed_days()
        self.notes = list(dict.fromkeys(closed.values()))
        tasks = self.tasks()
        self.days = []
        for day in self.dates:
            total = sum(self.minutes(task.pk, day) for task in tasks)
            self.days.append(Day(day, show(total), day in closed or day > today, day == today))
        self.rows = []
        for task in tasks:
            task.cells = []
            for day in self.days:
                key = (task.pk, day.day)
                minutes = self.minutes(*key)
                text = saved = show(minutes) if minutes else ""
                if key in typed and _minutes_in(typed[key]) != seen.get(key, minutes):
                    text = typed[key]
                    self.typed_in |= text != saved
                count = len(self.entries.get(key, ()))
                name = f"cell-{task.pk}-{day.day.isoformat()}"
                task.cells.append(Cell(day, name, text, count, key in wrong))
            task.sum = show(sum(self.minutes(task.pk, day) for day in self.dates))
            task.hidden = task.project_id not in self.visible
            task.can_drop = task.pk in self.wished and not any(c.count for c in task.cells)
            self.rows.append(task)
        self.sum = show(sum(entry.minutes for part in self.entries.values() for entry in part))
        self.seen = json.dumps(
            {
                f"{number}-{day.isoformat()}": sum(entry.minutes for entry in entries)
                for (number, day), entries in self.entries.items()
            }
        )
        self.previous, self.next = (self.monday + timedelta(days=n) for n in (-7, 7))
        return self

    def offered(self):
        """Tasks to choose from while typing a number: the newest open ones."""
        rows = {task.pk for task in self.rows}
        tasks = Task.objects.open().filter(project__in=self.working).exclude(pk__in=rows)
        return tasks.select_related("project").order_by("-pk")[:300]

    # Saving

    def save(self, typed, seen):
        """All or nothing. seen: {(number, day): minutes} as they were when the page was made. Only
        what differs from that was typed, so an old page doesn't undo what came later. Returns
        how many cells were changed. The first parts of the reasons are the keys of the cells."""
        typed = {
            key: text
            for key, text in typed.items()
            if _minutes_in(text) != seen.get(key, self.minutes(*key))
        }
        tasks = Task.objects.select_related("project").in_bulk({number for number, _ in typed})
        refusals, days, changed = [], {}, 0
        for key, text in sorted(typed.items(), key=lambda item: (item[0][1], item[0][0])):
            try:
                if self._write(tasks.get(key[0]), key, text, seen.get(key)):
                    changed += 1
                    days.setdefault(key[1], key)
            except Refused as refusal:
                where = say(
                    "Task {number}, {weekday}: ", number=key[0], weekday=in_format(key[1], "l")
                )
                refusals += [(key, where + reason) for _, reason in refusal.reasons]
        for day, key in days.items():  # only now, because hours can move from one task to another
            try:
                check_sum_of(self.user, self.user, day)
            except Refused as refusal:
                refusals += [(key, reason) for _, reason in refusal.reasons]
        if refusals:
            raise Refused(*refusals)
        return changed

    def _write(self, task, key, text, seen):
        number, day = key
        minutes, now = _minutes_in(text), self.minutes(number, day)
        entries = self.entries.get(key, [])
        if minutes is None:
            raise Refused(
                (
                    None,
                    say(
                        "“{text}” can't be understood. Enter the hours {HOW}.",
                        text=text.strip(),
                        HOW=HOW,
                    ),
                )
            )
        if minutes == now:
            return False
        if seen is not None and seen != now:
            raise Refused(
                (
                    None,
                    say(
                        "This has changed since you opened the page, it is {now} now. Please check it and save again.",
                        now=show(now),
                    ),
                )
            )
        if len(entries) > 1:
            raise Refused(
                (
                    None,
                    say(
                        "There are {entries} entries on this day, so it isn't clear which one is meant. Change them on the page of the task.",
                        entries=len(entries),
                    ),
                )
            )
        if entries and minutes:
            return change(self.user, entries[0], check_sum=False, minutes=minutes)
        if entries:
            delete(self.user, entries[0])
            return True
        if task is None or task.project_id not in self.visible:
            raise Refused((None, say("This task doesn't exist, or you can't see it.")))
        if task.project_id not in self.working:
            raise Refused((None, _reader(task)))
        kind = kind_for(self.user, task)
        enter(self.user, task, self.user, day, minutes, kind, check_sum=False)
        return True


def _reader(task):
    if task.project.archived:
        return say(
            "The project of task {number} is in the archive, so nobody can enter hours for it.",
            number=task.pk,
        )
    return say(
        "Only managers and workers of its project can enter hours for task {number}, and you aren't one of them.",
        number=task.pk,
    )


def _minutes_in(text):
    return read_minutes(text) if text.strip() else 0


def _key(text):
    match = re.fullmatch(r"([0-9]{1,18})-([0-9]{4}-[0-9]{2}-[0-9]{2})", text)
    day = match and read_day(match[2])
    return (int(match[1]), date.fromisoformat(day)) if day else None


def read_cells(data, dates):
    """What stands in the cells of a page that was sent"""
    keys = {name: _key(name.removeprefix("cell-")) for name in data if name.startswith("cell-")}
    return {key: data[name] for name, key in keys.items() if key and key[1] in dates}


def read_seen(text, typed):
    """What stood in them when the page was made: for all of them, also those that were empty."""
    try:
        seen = json.loads(text)
    except ValueError:
        return {}
    if not isinstance(seen, dict):
        return {}
    there = {_key(name): minutes for name, minutes in seen.items() if isinstance(minutes, int)}
    return {key: there.get(key, 0) for key in typed}
