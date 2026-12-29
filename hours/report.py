"""Hours added up by two things, like person and month."""

from collections import defaultdict
from dataclasses import dataclass

from django.db.models import Case, F, Q, Sum, When
from django.db.models.functions import TruncMonth

from people.models import User, choice_labels
from projects.access import managed_projects, visible_projects
from tasks.models import Task
from workshop.says import in_format, later, say, word

from .amounts import as_decimal, show
from .models import Entry, WorkKind

COLUMNS = {
    "person": "shown_user",
    "project": "task__project",
    "task": "task",
    "kind": "kind",
    "month": TruncMonth("day"),
}
NOBODY = "removed person"
HIDDEN = str(later("projects that you can't see"))


def entries_seen_by(user):
    """Everybody sees their own hours, managers also those in their projects. Templates don't count."""
    entries = Entry.objects.filter(task__project__is_template=False)
    if user.is_admin:
        return entries
    return entries.filter(Q(user=user) | Q(task__project__in=managed_projects(user)))


@dataclass
class Heading:
    name: str  # in the attributes data-row and data-across
    text: str
    sum: int = 0

    @property
    def sum_text(self):
        return show(self.sum)


class Report:
    def __init__(self, user, rows, across, first=None, last=None):
        self.user = user
        entries = entries_seen_by(user)
        if first:
            entries = entries.filter(day__gte=first)
        if last:
            entries = entries.filter(day__lte=last)
        # Who has worked in a project isn't shown any more after keep.cleaning, except to themselves.
        named = Q(task__project__cleaned_at=None) | Q(user=user)
        entries = entries.annotate(shown_user=Case(When(named, then=F("user")), default=None))
        found = entries.order_by().values_list(COLUMNS[rows], COLUMNS[across])
        found = [(a, b, minutes) for a, b, minutes in found.annotate(Sum("minutes"))]
        self.down = self._headings(rows, {a for a, _, _ in found})
        self.across = self._headings(across, {b for _, b, _ in found})
        self.sum, cells = 0, defaultdict(int)
        for a, b, minutes in found:
            row, column = self.down[a], self.across[b]
            cells[row.name, column.name] += minutes
            row.sum += minutes
            column.sum += minutes
            self.sum += minutes
        # Several keys can lead to the same heading, see _projects.
        self.columns = list({h.name: h for h in self.across.values()}.values())
        self.rows = [
            (
                row,
                [
                    (column, minutes := cells[row.name, column.name], show(minutes))
                    for column in self.columns
                ],
            )
            for row in {h.name: h for h in self.down.values()}.values()
        ]

    @property
    def sum_text(self):
        return show(self.sum)

    def _headings(self, kind, keys):
        """{key: Heading}, in the order in which they are shown"""
        if kind == "month":
            return {key: Heading(f"{key:%Y-%m}", in_format(key, "Y-m")) for key in sorted(keys)}
        if kind == "project":
            return self._projects(keys)
        if kind == "task":
            return self._tasks(keys)
        if kind == "person":
            labels = choice_labels(User.objects.ours()) | {None: NOBODY}
        else:
            labels = dict(WorkKind.objects.values_list("pk", "name"))
        return {key: Heading(name, name) for key, name in labels.items() if key in keys}

    def _projects(self, keys):
        """People can have hours in a project that they don't see any more: these are together."""
        projects = list(visible_projects(self.user))
        names = [project.name for project in projects]
        found = {}
        for project in projects:
            if project.pk in keys:
                name = str(project) if names.count(project.name) > 1 else project.name
                found[project.pk] = Heading(name, name)
        hidden = Heading(HIDDEN, word(HIDDEN))
        return found | {key: hidden for key in keys if key not in found}

    def _tasks(self, keys):
        titles = dict(
            Task.objects.visible_to(self.user).filter(pk__in=keys).values_list("pk", "title")
        )
        return {
            key: Heading(
                str(key), f"{key} {titles.get(key, say('(in a project that you can’t see)'))}"
            )
            for key in sorted(keys)
        }

    def as_table(self, corner):
        """For a file: rows of texts, hours as decimal numbers"""
        yield [corner, *(column.text for column in self.columns), say("Sum")]
        for row, cells in self.rows:
            yield [row.text, *(as_decimal(minutes) for _, minutes, _ in cells), as_decimal(row.sum)]
        yield [
            say("Sum"),
            *(as_decimal(column.sum) for column in self.columns),
            as_decimal(self.sum),
        ]
