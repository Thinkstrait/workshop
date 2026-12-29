"""The list of tasks of a project, or of all projects: what is asked for, and what comes out.

What somebody wants to see is a dictionary of "entries" {parameter of the address: text}. It
comes from the address, from the form above the list or from a saved view, and always goes
through `understand`, which drops whatever this person can't see or what makes no sense.

Filtering, sorting and adding up happen here in memory, on few columns of all tasks: sums and
groups are for the whole list anyway, and the administrator's fields are kept as texts."""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from functools import cached_property
from urllib.parse import urlencode

from django.db.models import Q
from django.utils import timezone

from custom.models import Status, TaskType, all_fields, find, shown_values
from people.models import Team, User, choice_labels
from projects.access import (
    listed_projects,
    managed_projects,
    reported_projects,
    teams_that_work,
    visible_projects,
    working_projects,
)
from projects.models import WORKING_ROLES
from projects.tree import inside
from workshop.says import say
from workshop.search import words_in

from .columns import COMPARISONS, DAYS, WITHOUT_VALUE, Columns, People, Unclear, comparing
from .fields import as_text, key_of
from .forms import ListForm
from .models import SavedView, Stay, Task, Value, nights

PAGE = 50
FILTERS = (1, 2, 3)
SORTS = (1, 2)
GROUPS = ["status", "type", "priority", "assignee"]
PARAMETERS = [
    "status", "type", "assignee", "search", "filter_field", "filter_value", "with_inside",
    "columns", *(f"{part}_{i}" for i in SORTS for part in ("sort", "down")), "group",
    *(f"{part}_{i}" for i in FILTERS for part in ("field", "is", "value")),
]  # fmt: skip


class Scope:
    """The projects that a list is about, and what the person can do in them."""

    def __init__(self, user, project=None, rights=None, archived=False):
        """archived: also with the projects in the archive, for reports"""
        self.user, self.project, self.rights = user, project, rights
        if project and (project.is_template or project.archived):
            seen = list(visible_projects(user))
        else:
            seen = list(reported_projects(user) if archived else listed_projects(user))
        self.within = inside(project, seen) if project else []
        reach = [project, *self.within] if project else seen
        self.projects = {p.pk: p for p in reach}
        self.managed = self._those_in(managed_projects(user))
        self.working = self._those_in(working_projects(user))
        # Of a field that is only for managers, not even the name is shown to others.
        self.own_fields = [own for own in all_fields() if self.sees(own, self.projects)]
        self.columns = Columns(self.own_fields)
        self.statuses, self.types = list(Status.objects.all()), list(TaskType.objects.all())

    def _those_in(self, projects):
        return set(projects.values_list("pk", flat=True)) & set(self.projects)

    def sees(self, own, projects):
        """In at least one of the projects"""
        return any(own.in_project(pk) and own.seen_by(pk in self.managed) for pk in projects)

    @property
    def address(self):
        return f"/p/{self.project.key}/tasks" if self.project else "/tasks"

    @property
    def can_share(self):
        """Over all projects, only the administrator can do something for everybody."""
        return self.rights.manage if self.project else self.user.is_admin

    def shown_projects(self, with_inside):
        return [self.project.pk] if self.project and not with_inside else list(self.projects)

    @cached_property
    def people(self):
        """Those who can have a task here, or do have one."""
        reach = list(self.projects)
        return User.objects.filter(
            Q(member_of__project__in=reach, member_of__role__in=WORKING_ROLES)
            | Q(tasks__project__in=reach)
        ).distinct()

    @cached_property
    def workers(self):
        """Those to whom somebody can give a task here."""
        return User.objects.filter(
            is_active=True,
            member_of__project__in=list(self.projects),
            member_of__role__in=WORKING_ROLES,
        ).distinct()

    @cached_property
    def working_teams(self):
        """The teams to which somebody can give a task here."""
        by_project = teams_that_work(list(self.projects)).values()
        found = {team.pk: team for teams in by_project for team in teams}
        return sorted(found.values(), key=lambda team: (team.name, team.pk))

    @cached_property
    def teams(self):
        """Also those that have a task here"""
        present = Q(tasks__project__in=list(self.projects))
        return Team.objects.filter(
            present | Q(pk__in=[team.pk for team in self.working_teams])
        ).distinct()

    @cached_property
    def saved_views(self):
        """Those that the person can use: their own ones and the shared ones."""
        views = SavedView.objects.filter(project=self.project)
        return list(views.filter(Q(shared=True) | Q(owner=self.user)).select_related("owner"))

    def can_change(self, view):
        return view.owner_id == self.user.pk or (view.shared and self.can_share)

    def default_columns(self, with_inside):
        names = ["number", "title", "project", "type", "status", DAYS, "priority", "assignee"]
        names += ["due", "percent"]
        if self.project and not with_inside:
            names.remove("project")
        shown = self.shown_projects(with_inside)
        return [self.columns.by_name[name] for name in names] + [
            self.columns.own(own)
            for own in self.own_fields
            if own.in_list and self.sees(own, shown)
        ]

    def link(self, entries, end="", **more):
        query = {name: entries.get(name) for name in PARAMETERS} | more
        for i in FILTERS:  # without a field, the comparison means nothing
            if not query[f"field_{i}"]:
                query[f"is_{i}"] = ""
        return f"{self.address}{end}?{urlencode({k: v for k, v in query.items() if v})}"

    def understand(self, given):
        """The entries with the present names of everything, without what makes no sense or is
        hidden from the person; and whether something that was asked for is missing."""
        given = {name: str(value).replace("\0", "") for name, value in given.items()}
        given = defaultdict(str, given)
        entries = {
            name: given[name] for name in ("assignee", "search", "with_inside", "down_1", "down_2")
        }
        status = given["status"]
        if status not in ("open", "all"):
            status = getattr(find(self.statuses, status), "name", "open")
        entries["status"] = status
        entries["type"] = getattr(find(self.types, given["type"]), "name", "")
        columns, unknown = self.columns.read(given["columns"])
        entries["columns"] = ",".join(column.name for column in columns)
        if own := self._own_field(given["filter_field"]):
            entries |= {"filter_field": own.name, "filter_value": given["filter_value"]}
        for i in SORTS:
            column = self._usable(given[f"sort_{i}"])
            unknown += bool(given[f"sort_{i}"] and not column)
            entries[f"sort_{i}"] = column.name if column else ""
            if not column:
                entries[f"down_{i}"] = ""
        entries["group"] = given["group"] if given["group"] in GROUPS else ""
        for i in FILTERS:
            column = self._usable(given[f"field_{i}"])
            unknown += bool(given[f"field_{i}"] and not column)
            comparison = given[f"is_{i}"]
            entries |= {
                f"field_{i}": column.name if column else "",
                f"is_{i}": comparison if column and comparison in COMPARISONS else "is",
                f"value_{i}": given[f"value_{i}"].strip() if column else "",
            }
        return entries, bool(unknown)

    def _usable(self, name):
        """The column if one can sort and filter by it."""
        column = self.columns.find(name) if name.strip() else None
        return column if column and column.name in self.columns.names else None

    def _own_field(self, name):
        by_name = {own.name: own for own in self.own_fields}
        column = self.columns.by_token.get(name)
        return by_name.get(name) or (column and column.own)

    def to_be_saved(self, entries):
        """The administrator's fields get another name now and then, their numbers stay."""

        def token(name):
            return self.columns.by_name[name].token if name else ""

        columns, _ = self.columns.read(entries["columns"])
        own = self._own_field(entries.get("filter_field", ""))
        saved = entries | {
            "columns": ",".join(column.token for column in columns),
            "filter_field": self.columns.own(own).token if own else "",
            **{f"sort_{i}": token(entries[f"sort_{i}"]) for i in SORTS},
            **{f"field_{i}": token(entries[f"field_{i}"]) for i in FILTERS},
        }
        return {name: value for name, value in saved.items() if value}


class Row:
    """What a list needs to know of a task. Reads like a Task, but thousands are made quickly."""

    FIELDS = [
        "pk", "title", "priority", "start", "due", "estimate", "percent",
        "project_id", "type_id", "status_id", "assignee_id", "team_id",
    ]  # fmt: skip
    # hours: its part of the sum, see TaskList._add_up
    __slots__ = [
        *FIELDS, "project", "type", "status", "given_to", "own_texts", "status_since", "hours",
    ]  # fmt: skip

    def __init__(self, values):
        for name, value in zip(self.FIELDS, values, strict=True):
            setattr(self, name, value)
        self.own_texts = {}

    @property
    def days(self):
        return nights(self.status_since, timezone.now())


@dataclass
class Group:
    name: str
    page: int  # where it begins
    count: int = 0
    hours: Decimal = Decimal(0)
    rows: list = field(default_factory=list)  # its tasks on the page that is shown

    @property
    def hours_text(self):
        return as_text(self.hours)


class TaskList:
    """All tasks that fit, in their order."""

    def __init__(self, scope, entries, labels):
        """entries: from Scope.understand; labels: the names of the people, see choice_labels"""
        self.scope, self.entries, self.labels = scope, entries, labels
        self.reasons, self.hints = [], []
        self.form = ListForm(entries, scope=scope, groups=GROUPS)
        self.with_inside = self.form.cleaned_data.get("with_inside", False)
        self.shown_projects = scope.shown_projects(self.with_inside)
        self.columns = scope.columns.read(entries["columns"])[0] or scope.default_columns(
            self.with_inside
        )
        self.group = scope.columns.by_name.get(entries["group"])
        self.sorts = [
            (scope.columns.by_name[entries[f"sort_{i}"]], bool(entries[f"down_{i}"]))
            for i in SORTS
            if entries[f"sort_{i}"]
        ]
        filters = self._filters()
        wanted = self.form.wanted()
        self.rows = self._read()
        used = {own for own, _ in filters} | {column.own for column, _ in self.sorts}
        used |= {wanted[0]} if wanted else set()
        self.add_own_texts(self.rows, used - {None}, everywhere=True)
        if wanted:
            own, value = wanted
            self.rows = [row for row in self.rows if own.fits(row.own_texts.get(own, ""), value)]
        for _, fits in filters:
            self.rows = [row for row in self.rows if fits(row)]
        self._sort()
        self._add_up()

    # What is in it

    def _filters(self):
        found = []
        people = People(self.scope.user.pk, self.labels)
        things = {"status": self.scope.statuses, "type": self.scope.types}
        today = timezone.localdate()
        self.status_filter = False
        for i in FILTERS:
            column = self.scope.columns.by_name.get(self.entries[f"field_{i}"])
            comparison, value = self.entries[f"is_{i}"], self.entries[f"value_{i}"]
            if not column:
                continue
            if not value and comparison not in WITHOUT_VALUE:
                self.hints.append(say("Filter {i} has no value yet, so it isn't applied.", i=i))
                continue
            try:
                fits = comparing(column, comparison, value, people, things, today)
            except Unclear as why:  # better nothing than tasks that nobody has asked for
                self.reasons.append(
                    say("Filter {i}, {name}: {why}", i=i, name=column.name, why=why)
                )
                fits = lambda row: False  # noqa: E731
            found.append((column.own, fits))
            self.status_filter |= column.name == "status"
        return found

    def _read(self):
        tasks = Task.objects.filter(project__in=self.shown_projects)
        tasks = self.form.apply(tasks, also_closed=self.status_filter)
        tasks = tasks.filter(words_in(self.entries["search"], "title", "description"))
        statuses = {status.pk: status for status in self.scope.statuses}
        types = {kind.pk: kind for kind in self.scope.types}
        people, teams = User.objects.in_bulk(), Team.objects.in_bulk()
        rows = [Row(values) for values in tasks.order_by("pk").values_list(*Row.FIELDS)]
        for row in rows:
            row.project = self.scope.projects[row.project_id]
            row.status, row.type = statuses[row.status_id], types[row.type_id]
            row.given_to = people.get(row.assignee_id) or teams.get(row.team_id)
        return rows

    def add_own_texts(self, rows, fields, everywhere=False):
        """What the tasks have in these fields, as the person sees it. everywhere: the rows are
        so many that they can't be named one by one."""
        if not fields:
            return
        numbers = {part.pk for own in fields for part in (own, own.first, own.second) if part}
        values = Value.objects.filter(field__in=numbers)
        if everywhere:
            values = values.filter(task__project__in=self.shown_projects)
        else:
            values = values.filter(task__in=[row.pk for row in rows])
        raws = defaultdict(dict)
        for task, own, raw in values.values_list("task", "field", "raw"):
            raws[task][own] = raw
        for row in rows:
            manage = row.project_id in self.scope.managed
            row.own_texts = dict(
                shown_values(fields, row.type_id, row.project_id, raws[row.pk], manage)
            )

    # In which order, and the sums

    def _sort(self):
        """The least important first. Sorting keeps the order of those that are equal."""
        sorts = list(self.sorts)
        if self.group:
            down = next((down for column, down in sorts if column == self.group), False)
            sorts.insert(0, (self.group, down))
        for column, down in reversed(sorts):
            orders = {row.pk: column.order(row) for row in self.rows}
            filled = [row for row in self.rows if orders[row.pk] is not None]
            empty = [row for row in self.rows if orders[row.pk] is None]
            filled.sort(key=lambda row: orders[row.pk], reverse=down)
            self.rows = filled + empty
        if self.group and self.group.name == "assignee":  # two people can have the same name
            first = {}
            for i, row in enumerate(self.rows):
                first.setdefault(row.given_to, i)
            self.rows.sort(key=lambda row: first[row.given_to])

    def _add_up(self):
        """Every hour once: the estimate of a task with subtasks is their sum already, so it
        doesn't count if one of them, at any depth, is in the list as well."""
        parents = dict(
            Task.objects.filter(project__in=self.shown_projects)
            .exclude(parent=None)
            .values_list("pk", "parent_id")
        )
        above = set()
        for row in self.rows:
            up = parents.get(row.pk)
            while up and up not in above:
                above.add(up)
                up = parents.get(up)
        self.with_subtasks = set(parents.values())
        self.count, self.hours = len(self.rows), Decimal(0)
        self.pages = max(-(-self.count // PAGE), 1)
        groups = {}
        for i, row in enumerate(self.rows):
            hours = row.estimate if row.estimate and row.pk not in above else 0
            row.hours = hours
            self.hours += hours
            if self.group:
                key = self._group_key(row)
                if key not in groups:
                    groups[key] = Group(self._group_name(row), i // PAGE + 1)
                groups[key].count += 1
                groups[key].hours += hours
        self.groups = groups

    def _group_key(self, row):
        if self.group.name == "assignee":
            return key_of(row.given_to)
        return getattr(row, f"{self.group.name}_id", None) or self.group.text(row)

    def _group_name(self, row):
        if self.group.name == "assignee":
            return self.labels.get(row.assignee_id) or self.group.text(row) or say("— nobody —")
        return self.group.text(row)

    # One page, or all

    def page(self, number):
        """The groups with their tasks on this page; without groups, a single one. Those whose
        tasks are on other pages are there too, without tasks."""
        self.number = min(max(number, 1), self.pages)
        rows = self.rows[(self.number - 1) * PAGE : self.number * PAGE]
        tasks = Task.objects.filter(pk__in=[row.pk for row in rows]).for_list().in_bulk()
        shown = [tasks[row.pk] for row in rows if row.pk in tasks]  # one could be deleted by now
        self.add_own_texts(shown, {column.own for column in self.columns} - {None})
        if not self.group:
            return [Group("", 1, rows=shown)]
        keys = {row.pk: self._group_key(row) for row in rows}  # as it was when it was counted
        for task in shown:
            self.groups[keys[task.pk]].rows.append(task)
        return list(self.groups.values())

    def all_texts(self):
        """Every task as a list of texts, one for each column."""
        self.add_own_texts(
            self.rows, {column.own for column in self.columns} - {None}, everywhere=True
        )
        if any(column.name == DAYS for column in self.columns):
            stays = Stay.objects.filter(task__project__in=self.shown_projects).order_by("pk")
            since = dict(stays.values_list("task", "begin"))  # the last one wins
            for row in self.rows:
                row.status_since = since.get(row.pk, timezone.now())
        for row in self.rows:
            yield [column.text(row) for column in self.columns]

    @property
    def hours_text(self):
        return as_text(self.hours)

    def link(self, **more):
        return self.scope.link(self.entries, **more)


def all_labels():
    return choice_labels(User.objects.ours())
