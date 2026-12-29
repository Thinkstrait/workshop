"""Tasks in a table: the rows and the columns are what the tasks have in two of their fields. Which
tasks are counted is worked out by tasks.lists, so the filters mean the same as above a list, and
everybody only gets what they see there."""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property
from urllib.parse import urlencode

from django.db.models import Sum
from django.utils import timezone

from custom.models import Field, Kind, find
from hours.amounts import as_decimal, show
from hours.models import Entry
from projects.access import rights_in
from tasks.columns import in_abc
from tasks.courses import courses_of
from tasks.fields import as_text, key_of
from tasks.lists import PARAMETERS, Scope, TaskList, all_labels
from tasks.models import Milestone, Priority, Task
from workshop.says import comma, later, listed, say, shown, word

NONE = "none"  # what is empty is called like this
NUMBER, ESTIMATE, HOURS = "number", "estimate", "hours"
SHOWS = {
    NUMBER: later("Number of tasks"),
    ESTIMATE: later("Estimate (hours)"),
    HOURS: later("Hours used"),
}

# Filters of a list that count here, too
FILTERS = [
    name
    for name in PARAMETERS
    if name.startswith(("filter_", "field_", "is_", "value_"))
    or name in ("status", "type", "assignee", "search", "with_inside")
]

BUILTIN = {
    "project": later("Project"),
    "type": later("Type"),
    "status": later("Status"),
    "priority": later("Priority"),
    "assignee": later("Assigned to"),
    "milestone": later("Milestone"),
    "created month": later("Month of creation"),
    "closed month": later("Month of closing"),
}


@dataclass(frozen=True)
class Dimension:
    """What the rows or the columns can be"""

    name: str
    label: str
    own: Field | None = None  # one of the administrator's, a choice

    @property
    def token(self):
        """How a saved table names it: this stays when the field gets another name."""
        return f"own:{self.own.pk}" if self.own else self.name


def dimensions_of(scope):
    """{name: Dimension}, those that this person can use"""
    found = {name: Dimension(name, label) for name, label in BUILTIN.items()}
    for own in scope.own_fields:
        if own.kind == Kind.CHOICE:
            name = own.name
            while name in found:
                name += " (own)"
            found[name] = Dimension(name, own.shown, own)
    return found


@dataclass
class Heading:
    key: str  # in the address; empty for what is empty
    name: str  # in the attributes data-row and data-across
    text: str
    order: tuple
    sum: object = 0


class Table:
    """given: {parameter of the address: text}, the filters and "rows", "across", "cell_shows".
    .missing: there is something in it that this person can't see, or that doesn't exist any more. If
    that is what stands in the rows or columns, there is no table: .found is False."""

    def __init__(self, user, given, project=None):
        self.user, self.project = user, project
        rights = rights_in(user, project) if project else None
        self.scope = scope = Scope(user, project, rights, archived=True)
        self.dimensions = dimensions_of(scope)
        given = {name: value for name, value in given.items() if value}
        self.down, self.beside = (self._dimension(given.get(name)) for name in ("rows", "across"))
        shows = given.get("cell_shows")
        self.shows = shows if shows in SHOWS else NUMBER
        # Other than in a list, where only open tasks are shown at first
        filters = {"status": "all"} | {name: given[name] for name in FILTERS if name in given}
        entries, unknown = scope.understand(filters)
        self.entries = entries
        self.missing = unknown or bool(given.get("filter_field") and "filter_field" not in entries)
        self.labels = all_labels()
        self.found = bool(self.down and self.beside)

    def _dimension(self, name):
        if not name:
            return None
        by_token = {one.token: one for one in self.dimensions.values()}
        return self.dimensions.get(name) or by_token.get(name)

    # Which tasks

    @cached_property
    def tasks(self):
        return TaskList(self.scope, self.entries, self.labels)

    @cached_property
    def _rows(self):
        # A person that isn't known here has no tasks, and that isn't the same as no filter.
        return [] if "assignee" in self.tasks.form.errors else self.tasks.rows

    # What they have in the fields

    @cached_property
    def _dates(self):
        found = Task.objects.filter(project__in=self.tasks.shown_projects)
        return dict(found.values_list("pk", "created_at"))

    @cached_property
    def _courses(self):
        return courses_of(self.tasks.shown_projects)

    @cached_property
    def _milestones(self):
        """{number of the task: the milestone}, and {number of the milestone: its text}"""
        tasks = Task.objects.filter(project__in=self.tasks.shown_projects).exclude(milestone=None)
        by_task = dict(tasks.values_list("pk", "milestone"))
        found = list(
            Milestone.objects.filter(pk__in=set(by_task.values())).select_related("project")
        )
        names = [milestone.name for milestone in found]
        texts = {}
        for one in found:
            texts[one.pk] = one.name
            if names.count(one.name) > 1:
                # Of a milestone of a project around it, that project can be hidden.
                key = one.project.key if one.project_id in self.scope.projects else one.day
                texts[one.pk] = f"{one.name} ({key})"
        return by_task, texts, {one.pk: (one.day, one.pk) for one in found}

    def _keys(self, dimension):
        """A function: row of the list -> key"""
        if dimension.own:
            own = dimension.own
            self.tasks.add_own_texts(self._rows, {own}, everywhere=True)
            texts = {row.pk: row.own_texts.get(own, "") for row in self._rows}
            return lambda row: texts[row.pk]
        if dimension.name == "milestone":
            by_task = self._milestones[0]
            return lambda row: str(by_task.get(row.pk, ""))
        if dimension.name == "created month":
            return lambda row: _month(self._dates.get(row.pk))
        if dimension.name == "closed month":
            return lambda row: _month(row.pk in self._courses and self._courses[row.pk].closed_at)
        return {
            "project": lambda row: row.project.key,
            "type": lambda row: str(row.type_id),
            "status": lambda row: str(row.status_id),
            "priority": lambda row: row.priority,
            "assignee": lambda row: key_of(row.given_to),
        }[dimension.name]

    def _heading(self, dimension, key, row):
        """row: a task that has it"""
        if not key:
            return Heading("", NONE, word(NONE), (1,))
        name = dimension.name
        text = title = key
        order = key
        if dimension.own:
            names = [entry.name for entry in dimension.own.entry_list]
            order = names.index(key) if key in names else len(names)
        elif name in ("type", "status"):
            thing = getattr(row, name)
            text, title = thing.name, thing
            order = thing.position, thing.pk
        elif name == "priority":
            order, title = Priority.values.index(key), word(key)
        elif name == "assignee":
            text = title = self.labels.get(row.assignee_id) or str(row.given_to)
            order = in_abc(text)
        elif name == "milestone":
            text = title = self._milestones[1][int(key)]
            order = self._milestones[2][int(key)]
        elif name == "project":
            title = f"{key} {row.project.name}"
        return Heading(key, text, title, (0, order))

    # The cells

    @cached_property
    def _amount(self):
        if self.shows == NUMBER:
            return lambda row: 1
        if self.shows == ESTIMATE:
            return lambda row: row.hours or Decimal(0)
        entries = Entry.objects.filter(task__project__in=self.tasks.shown_projects).order_by()
        minutes = dict(entries.values_list("task").annotate(Sum("minutes")))
        return lambda row: minutes.get(row.pk, 0)

    @cached_property
    def _counted(self):
        """The headings of the rows, those of the columns, and {(key, key): sum}"""
        down, across, cells = {}, {}, defaultdict(int)
        key_down, key_across = self._keys(self.down), self._keys(self.beside)
        for row in self._rows:
            a, b, amount = key_down(row), key_across(row), self._amount(row)
            if a not in down:
                down[a] = self._heading(self.down, a, row)
            if b not in across:
                across[b] = self._heading(self.beside, b, row)
            down[a].sum += amount
            across[b].sum += amount
            cells[a, b] += amount
        return *(sorted(one.values(), key=lambda h: h.order) for one in (down, across)), cells

    def _total(self):
        return sum(heading.sum for heading in self._counted[0])

    def in_cell(self, down, across):
        """The numbers of the tasks with these keys, and the names of the two headings"""
        key_down, key_across = self._keys(self.down), self._keys(self.beside)
        rows = [row for row in self._rows if (key_down(row), key_across(row)) == (down, across)]
        if not rows:
            return [], ()
        names = [
            f"{dimension.label}: {shown(self._heading(dimension, key, rows[0]).text)}"
            for dimension, key in ((self.down, down), (self.beside, across))
        ]
        return [row.pk for row in rows], names

    def _text(self, amount):
        return {NUMBER: str, ESTIMATE: _estimate, HOURS: show}[self.shows](amount)

    def figures(self, links=False):
        """Everything that the page shows, only made of texts, so that it can be kept."""
        down, across, cells = self._counted
        shown = [
            {
                "name": row.name,
                "text": row.text,
                "sum": self._text(row.sum),
                "cells": [
                    {
                        "across": column.name,
                        "text": self._text(cells.get((row.key, column.key), 0)),
                        "empty": not cells.get((row.key, column.key)),
                        "link": self.link("/table/tasks", row=row.key, column=column.key)
                        if links and (row.key, column.key) in cells
                        else "",
                    }
                    for column in across
                ],
            }
            for row in down
        ]
        return {
            "title": self.title,
            "about": self.about,
            "corner": word(str(self.down.label)),
            "at": say("{now}", now=timezone.localtime()),
            "columns": [
                {"name": one.name, "text": one.text, "sum": self._text(one.sum)} for one in across
            ],
            "rows": shown,
            "sum": self._text(self._total()),
            "missing": self.missing,
        }

    @property
    def title(self):
        return listed(
            [
                listed([say(SHOWS[self.shows]), self._label(self.down)], ": "),
                self._label(self.beside),
            ],
            " / ",
        )

    @staticmethod
    def _label(dimension):
        return dimension.own or say(dimension.label)

    @property
    def about(self):
        """Which tasks these are, in words"""
        entries = self.entries
        parts = [str(self.project) if self.project else say("all projects")]
        if entries["with_inside"] and self.scope.within:
            parts[0] = listed([parts[0], say(" with the projects inside")], "")
        if entries["status"] != "all":
            parts.append(
                say("status {status}", status=self._named(self.scope.statuses, entries["status"]))
            )
        if entries["type"]:
            parts.append(say("type {type}", type=self._named(self.scope.types, entries["type"])))
        if entries["assignee"]:
            choices = dict(self.tasks.form.fields["assignee"].choices)
            parts.append(
                say(
                    "assigned to {choices}",
                    choices=choices.get(entries["assignee"]) or say("somebody else"),
                )
            )
        if entries["search"]:
            parts.append(say("with “{search}”", search=entries["search"]))
        if entries.get("filter_field") and entries.get("filter_value"):
            parts.append(
                say(
                    "{filter_field} is {filter_value}",
                    filter_field=self.scope.columns.find(entries["filter_field"]).own,
                    filter_value=entries["filter_value"],
                )
            )
        for i in (1, 2, 3):
            if entries[f"field_{i}"]:
                column = self.scope.columns.by_name[entries[f"field_{i}"]]
                words = [
                    column.own or word(column.name),
                    word(entries[f"is_{i}"]),
                    entries[f"value_{i}"],
                ]
                parts.append(listed(filter(None, words), " "))
        return listed(parts)

    @staticmethod
    def _named(things, name):
        """Status or type, or a word like "open"."""
        return find(things, name) or word(name)

    @property
    def projects(self):
        """The numbers of the projects whose tasks are counted"""
        return sorted({row.project_id for row in self._rows})

    def as_rows(self):
        """For a file: rows of texts, hours as decimal numbers"""
        down, across, cells = self._counted
        text = as_decimal if self.shows == HOURS else self._text
        yield [str(self.down.label), *(str(column.text) for column in across), say("Sum")]
        for row in down:
            amounts = [cells.get((row.key, column.key), 0) for column in across]
            yield [str(row.text), *map(text, amounts), text(row.sum)]
        yield [say("Sum"), *(text(column.sum) for column in across), text(self._total())]

    # Addresses

    @property
    def query(self):
        """The parameters of the address, without what is empty anyway"""
        entries = {name: self.entries.get(name) for name in FILTERS}
        for i in (1, 2, 3):
            if not entries[f"field_{i}"]:
                entries[f"is_{i}"] = ""
        entries |= {
            "rows": self.down and self.down.name,
            "across": self.beside and self.beside.name,
            "cell_shows": self.shows,
            "for_project": self.project and self.project.key,
        }
        return {name: value for name, value in entries.items() if value}

    def link(self, address="/table", **more):
        return f"{address}?{urlencode(self.query | more)}"

    def to_be_saved(self):
        saved = self.scope.to_be_saved(
            {f"sort_{i}": "" for i in (1, 2)} | {"columns": ""} | self.entries
        )
        return {name: value for name, value in saved.items() if name in FILTERS} | {
            "rows": self.down.token,
            "across": self.beside.token,
            "cell_shows": self.shows,
        }


def _estimate(amount):
    return comma(as_text(amount))


def _month(moment):
    return f"{timezone.localtime(moment):%Y-%m}" if moment else ""
