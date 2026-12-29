"""Each line of a file on its own: which task it is, and what its cells mean. Reads only, so nobody
has to wait for the database meanwhile."""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from functools import cached_property

from custom.models import Kind, Status, find
from tasks.fields import CALCULATED, entries_of, key_of, number_in
from tasks.forms import EditTaskForm, TaskForm
from tasks.models import Priority, Task, Value
from workshop.says import say

from .reading import FIELDS

LONGEST_REFERENCE = 200
YES = {"yes", "y", "true", "1", "x", "ja", "j", "wahr", "✓"}
NO = {"no", "n", "false", "0", "nein", "falsch", "-", ""}
# These have no "nothing": without an entry they stay as they are, or as in any new task. So does a
# reference, because otherwise a file without them would take them away.
NEVER_EMPTY = ("type", "status", "priority", "percent")


@dataclass
class Row:
    """A line on its way to a task"""

    line: int
    texts: dict  # {name of the field: what stands in the cell}
    errors: list = field(default_factory=list)
    task: Task | None = None  # the one that is to be changed
    values: dict = field(default_factory=dict)
    own_values: dict = field(default_factory=dict)
    status: Status | None = None  # of a new task, if there is one in the file
    parent: object = None  # a Task, or another Row
    not_taken: list = field(default_factory=list)  # names of calculated fields

    @property
    def is_new(self):
        return self.task is None

    @property
    def reference(self):
        return self.texts.get("reference", "")

    def refuse(self, sentence):
        if sentence not in self.errors:
            self.errors.append(sentence)


def value_of(own):
    """How one of the administrator's fields is called among those of the API"""
    return own.key if own.name.strip() in FIELDS else own.name


class Checking:
    def __init__(self, project, rights, columns, lines):
        """columns: for each column the name of a field, or an empty text"""
        self.project, self.rights = project, rights
        self.form = TaskForm({}, project=project, manage=rights.manage)
        self.statuses = list(Status.objects.all())
        self.priorities = {value.casefold(): value for value in Priority.values}
        self.own = {value_of(own): own for own in self.form.own if not own.calculated}
        self.columns = columns
        self._people()
        self.rows = [self._row(line) for line in lines]
        self._find_tasks()
        self._find_parents()
        for row in self.rows:
            if row.task or not row.texts.get("number"):  # otherwise nothing is known about it
                self._check(row)

    def _people(self):
        """Those to whom a task can be given here, by e-mail and by name"""
        self.by_email, self.by_name = {}, defaultdict(list)
        for key, one in self.form.fields["assignee"].found.items():
            self.by_name[_plain(str(one))].append(key)
            if hasattr(one, "email"):
                self.by_email[one.email.casefold()] = key
            else:
                self.by_name[_plain(one.name)].append(key)

    def _row(self, line):
        row = Row(line.number, {})
        for i, cell in enumerate(line.cells):
            if i >= len(self.columns):
                if cell.strip():
                    row.refuse(
                        say(
                            "There are {cells} cells in this line, but only {columns} headings. Is a text with the separator in it without quotes?",
                            cells=len(line.cells),
                            columns=len(self.columns),
                        )
                    )
                    break
            elif self.columns[i]:
                row.texts[self.columns[i]] = cell.strip()
        for name in filter(None, self.columns):
            row.texts.setdefault(name, "")
        return row

    # Which tasks and which parents

    def _find_tasks(self):
        tasks = Task.objects.filter(project=self.project).select_related(
            "project", "type", "status", "assignee", "team", "created_by", "stretch", "milestone"
        )
        references = {row.reference for row in self.rows if row.reference}
        numbers = {number_in(row.texts.get("number", "")) for row in self.rows} - {None}
        self.by_number = _in_parts(tasks, "pk", numbers)
        self.by_reference = {
            task.reference: task for task in _in_parts(tasks, "reference", references).values()
        }
        lines, lines_by_reference = {}, {}
        for row in self.rows:
            if len(row.reference) > LONGEST_REFERENCE:
                row.refuse(
                    say(
                        "Reference: at most {LONGEST_REFERENCE} characters, please.",
                        LONGEST_REFERENCE=LONGEST_REFERENCE,
                    )
                )
                continue
            if typed := row.texts.get("number"):
                number = number_in(typed)
                row.task = self.by_number.get(number)
                if number is None:
                    row.refuse(
                        say("Number: “{typed}” isn't the number of a task.", typed=typed[:40])
                    )
                elif not row.task:
                    row.refuse(
                        say("Number: there is no task {number} in this project.", number=number)
                    )
                other = self.by_reference.get(row.reference)
                if row.task and other and other.pk != row.task.pk:
                    row.refuse(
                        say(
                            "Reference: task {number} has “{reference}” already.",
                            number=other.pk,
                            reference=row.reference,
                        )
                    )
            elif row.reference:
                row.task = self.by_reference.get(row.reference)
            if row.reference in lines_by_reference:
                row.refuse(
                    say(
                        "Reference: “{reference}” stands in line {line} already.",
                        reference=row.reference,
                        line=lines_by_reference[row.reference].line,
                    )
                )
            elif row.reference:
                lines_by_reference[row.reference] = row
            if row.task and lines.setdefault(row.task.pk, row) is not row:
                row.refuse(
                    say(
                        "Task {number} stands in line {line} already.",
                        number=row.task.pk,
                        line=lines[row.task.pk].line,
                    )
                )
        self.in_file = lines_by_reference
        self.row_of = lines

    def _find_parents(self):
        wanted = {row.texts.get("parent", "") for row in self.rows} - {"", *self.in_file}
        tasks = Task.objects.filter(project=self.project).select_related(
            "project", "type", "status", "stretch", "milestone"
        )
        by_reference = {t.reference: t for t in _in_parts(tasks, "reference", wanted).values()}
        by_number = _in_parts(tasks, "pk", {number_in(text) for text in wanted} - {None})
        for row in self.rows:
            text = row.texts.get("parent")
            if not text:
                continue
            found = self.in_file.get(text) or by_reference.get(text)
            found = found or by_number.get(number_in(text))
            if not found:
                row.refuse(
                    say(
                        "Parent task: there is no task “{text}”, neither here nor in the file.",
                        text=text[:60],
                    )
                )
            elif isinstance(found, Task) and found.pk in self.row_of:
                found = self.row_of[found.pk]  # then both mean the same task
            row.parent = found
        for row in self.rows:
            way, above = [row], row.parent
            while isinstance(above, Row) and above not in way:
                way.append(above)
                above = above.parent
            if above is row:
                names = " – ".join(str(one.line) for one in way)
                row.refuse(
                    say("Parent task: a task can't be its own parent.")
                    if len(way) == 1
                    else say(
                        "Parent task: these lines would be inside each other: {names}.", names=names
                    )
                )

    # What stands in the cells

    def _check(self, row):
        if len(row.texts) < len(set(filter(None, self.columns))):
            return
        entries = {name: self._entry(row, name, text) for name, text in row.texts.items()}
        entries = {name: entry for name, entry in entries.items() if entry is not None}
        for name in ("number", "parent", "reference"):
            entries.pop(name, None)
        if row.is_new:
            self._check_new(row, entries)
        else:
            self._check_changed(row, entries)

    def _entry(self, row, name, text):
        """What would be typed into the form for it; None: nothing"""
        own = self.own.get(name)
        if own:
            if own.kind == Kind.DATE:
                return _day(text)
            if own.kind == Kind.YES_NO:
                word = text.casefold()
                return "yes" if word in YES else "no" if word in NO else text
            return text
        if not text and name in NEVER_EMPTY:
            return None
        if name in ("start", "due"):
            return _day(text)
        if name == "percent":
            return text.removesuffix("%").strip()
        if name == "priority":
            return self.priorities.get(text.casefold(), text)
        if name == "status" and not find(self.statuses, text):
            row.refuse(say("Status: there is no status “{text}”.", text=text[:60]))
        if name == "assignee" and text:
            return self._person(row, text)
        return text

    def _person(self, row, text):
        found = self.by_email.get(text.casefold())
        if not found and row.task and row.task.assignee:  # whoever has it can keep it
            now = row.task.assignee
            if text.casefold() == now.shown_email.casefold() or _plain(text) == _plain(now.name):
                return key_of(now)
        keys = [found] if found else self.by_name.get(_plain(text), [])
        if len(set(keys)) == 1:
            return keys[0]
        row.refuse(
            say(
                "Assigned to: there are several people called “{text}”, use the e-mail address.",
                text=text[:60],
            )
            if keys
            else say(
                "Assigned to: “{text}” is nobody to whom a task can be given in this project.",
                text=text[:60],
            )
        )
        return None

    def _check_new(self, row, entries):
        """The same form for all of them, because making one takes long"""
        form = self.form
        if status := entries.pop("status", None):
            row.status = find(self.statuses, status)
        kind = find(form.types, entries["type"]) if entries.get("type") else form.types[0]
        if not kind:
            row.refuse(
                say("Type: there is no type “{type}” in this project.", type=entries["type"][:60])
            )
            return
        entries["type"] = kind.name
        entries.setdefault("priority", Priority.NORMAL.value)
        entries.setdefault("description", kind.text)
        form.type, form.data, form._errors = kind, self._named(form, kind, entries), None
        if self._take(row, form):
            row.values |= {"reference": row.reference}

    def _check_changed(self, row, entries):
        task = row.task
        if task.pk in self._with_subtasks:
            # They follow from the subtasks, also from those that stand in this file.
            row.not_taken = [name for name in CALCULATED if name in entries]
            entries = {name: entry for name, entry in entries.items() if name not in CALCULATED}
        now = entries_of(task)
        kind = find(self.form.types, entries.get("type", "")) or task.type
        typed = self._named(self.form, kind, entries)
        own_now = self._own_now.get(task.pk, {})
        texts = now | {own.key: own.show(own_now.get(own.pk, "")) for own in self.own.values()}
        typed = {name: entry for name, entry in typed.items() if texts.get(name) != entry}
        if typed and not self._change_quickly(row, now, typed):
            form = EditTaskForm(
                now | {"version": task.version} | typed, task=task, rights=self.rights
            )
            locked = [form.locked[name] for name in typed if name in form.locked]
            for reason in locked:
                row.refuse(reason)
            if locked or not self._take(row, form):
                return
            for name in ("version", "step_comment", "skill_reason", "parent"):
                row.values.pop(name, None)
        if row.reference:
            row.values["reference"] = row.reference
        if "parent" in row.texts:
            row.values["parent"] = row.parent  # put right by imports.apply

    def _change_quickly(self, row, now, typed):
        """With the form for new tasks, which is there already, and only what is different: making
        the form of a task takes long. Returns whether that was enough. If something is wrong, or
        the type changes, the form of the task has the last word."""
        form, kind = self.form, row.task.type
        if "type" in typed or kind not in form.types:
            return False
        unused = dict.fromkeys(("parent", "assignee", "stretch", "milestone", "points"), "")
        form.type, form._errors, form.data = kind, None, now | unused | {"type": kind.name} | typed
        form.is_valid()
        if any(name in form.errors for name in (*typed, "due", "__all__")):
            return False
        for name in typed:
            if name in form.cleaned_data:
                row.values[name] = form.cleaned_data[name]
        row.own_values = {own: raw for own, raw in form.own_values.items() if own.key in typed}
        if status := typed.get("status"):
            row.values["status"] = find(self.statuses, status)
        return True

    def _named(self, form, kind, entries):
        """With the names of the form instead of those of the administrator's fields. What the type
        doesn't have is only a mistake when something stands in the cell."""
        named = {}
        for name, entry in entries.items():
            own = self.own.get(name)
            if not own:
                named[name] = entry
            elif own.in_type(kind.pk):
                named[own.key] = entry
        return named

    def _take(self, row, form):
        for name, text in row.texts.items():
            own = self.own.get(name)
            if own and text and not own.in_type(form.type.pk):
                row.refuse(
                    say("{name}: a {type} has no such field.", name=own.name, type=form.type)
                )
        if not form.is_valid():
            for reason in form.reasons():
                row.refuse(reason)
            return False
        row.values, row.own_values = dict(form.cleaned_data), dict(form.own_values)
        return True

    @cached_property
    def _with_subtasks(self):
        inside = Task.objects.filter(project=self.project).exclude(parent=None)
        return set(inside.values_list("parent", flat=True))

    @cached_property
    def _own_now(self):
        """{number of the task: {number of the field: raw value}}"""
        values, now = Value.objects.filter(task__project=self.project), defaultdict(dict)
        for task, own, raw in values.values_list("task", "field", "raw"):
            now[task][own] = raw
        return now


def _plain(name):
    return " ".join(name.split()).casefold()


def _in_parts(tasks, name, values, size=500):
    """{number: task}. SQLite doesn't take any number of values at once."""
    values, found = list(values), {}
    for i in range(0, len(values), size):
        found |= {task.pk: task for task in tasks.filter(**{f"{name}__in": values[i : i + size]})}
    return found


def _day(text):
    """14.05.2027 as well as 2027-05-14; everything else is left for the form to refuse"""
    match = re.fullmatch(r"(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4})", text, re.ASCII)
    if not match:
        return text
    try:
        return date(int(match[3]), int(match[2]), int(match[1])).isoformat()
    except ValueError:
        return text
