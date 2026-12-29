"""Types, fields, statuses and steps that the administrator makes.

The value of a field is kept as a text in one fixed form ("raw"): a number like 12.5, a day like
2027-05-14, "yes" or nothing, the number of an entry. Field.read makes it from what somebody
typed and Field.show makes it readable again; nothing else needs to know that form. So a renamed
entry shows its new name everywhere, and numbers stay exact (SQLite would round decimals)."""

import re
from decimal import ROUND_HALF_UP, Decimal, localcontext
from functools import cached_property

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from projects.models import Project, Role
from workshop import says
from workshop.says import comma, german, is_german, later, plain_number, say, word

LONGEST_TEXT = 5000


class Named(says.Named, models.Model):
    """Something that is chosen by its name in forms and addresses. Also its former names are
    understood, because somebody can have a form open while it is renamed. Its .name is what everything
    works with; people read .shown, which is the German name in German if there is one."""

    name = models.CharField(max_length=100)
    former = models.JSONField(default=list)

    class Meta:
        abstract = True

    def __str__(self):
        return self.name

    def rename(self, name):
        if name != self.name:
            self.former = [*self.former, self.name]
            self.name = name


def find(things, name):
    """The one with this name, in upper or lower case, or None."""
    names = {
        thing.german_name.casefold(): thing for thing in things if getattr(thing, "german_name", "")
    }
    names |= {old.casefold(): thing for thing in things for old in thing.former}
    names |= {thing.name.casefold(): thing for thing in things}
    return names.get(name.strip().casefold())


class Status(Named):
    # Those from the start (see the migration). They always stay as they are, because the
    # application itself uses them: a new task is "new", an opened one "in progress" ...
    NEW, IN_PROGRESS, WAITING, DONE, CANCELLED = range(1, 6)

    german_name = models.CharField(max_length=100, blank=True)
    closed = models.BooleanField(default=False)
    # We wait for somebody else: the clock for the solution of a report stops, see answers.clock.
    waiting = models.BooleanField(default=False)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["position", "pk"]

    @property
    def from_start(self):
        return self.pk is not None and self.pk <= self.CANCELLED

    @property
    def finished(self):
        """The work is done, so nothing that belongs to it can be open."""
        return self.closed and self.pk != self.CANCELLED


class TaskType(Named):
    german_name = models.CharField(max_length=100, blank=True)
    text = models.TextField(blank=True)  # stands in the description of a new task
    position = models.PositiveIntegerField(default=0)
    # The other way round, so that a new type can be used everywhere at once.
    unused_in = models.ManyToManyField(Project, related_name="unused_types")
    # Where a task goes by itself when its last open subtask is closed
    after_subtasks = models.ForeignKey(
        Status, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["position", "pk"]


class Kind(models.TextChoices):
    TEXT = "text", later("text")
    NUMBER = "number", later("number")
    DATE = "date", later("date")
    YES_NO = "yes/no", later("yes/no")
    CHOICE = "choice", later("choice")
    CALCULATED = "calculated", later("calculated")


class Operation(models.TextChoices):
    PLUS = "plus", later("plus")
    MINUS = "minus", later("minus")
    TIMES = "times", later("times")


class Field(says.Named, models.Model):
    name = models.CharField(max_length=100)
    german_name = models.CharField(max_length=100, blank=True)
    kind = models.CharField(max_length=20, choices=Kind, default=Kind.TEXT)
    types = models.ManyToManyField(TaskType, related_name="+")  # none: all
    projects = models.ManyToManyField(Project, related_name="+")  # none: all
    required = models.BooleanField(default=False)
    in_list = models.BooleanField(default=False)
    managers_only = models.BooleanField(default=False)
    from_start = models.TextField(blank=True)  # raw
    # For numbers, raw
    smallest = models.CharField(max_length=30, blank=True)
    largest = models.CharField(max_length=30, blank=True)
    # For texts
    longest = models.PositiveIntegerField(null=True, blank=True)
    # For calculated ones: two number fields
    first = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    operation = models.CharField(max_length=10, choices=Operation, blank=True)
    second = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["pk"]

    def __str__(self):
        return self.name

    @property
    def key(self):
        """Its name in the form of a task."""
        return f"field-{self.pk}"

    @property
    def calculated(self):
        return self.kind == Kind.CALCULATED

    @property
    def is_number(self):
        return self.kind in (Kind.NUMBER, Kind.CALCULATED)

    @cached_property
    def hidden(self):
        """Only for managers. A result would give away the secret number that is in it."""
        return self.managers_only or (
            self.calculated and (self.first.managers_only or self.second.managers_only)
        )

    @cached_property
    def entry_list(self):
        return list(self.entries.all())

    @cached_property
    def _entries_by_raw(self):
        return {entry.raw: entry for entry in self.entry_list}

    @cached_property
    def _type_ids(self):
        return {t.pk for t in self.types.all()}

    @cached_property
    def _project_ids(self):
        return {p.pk for p in self.projects.all()}

    def in_type(self, type_id):
        return not self._type_ids or type_id in self._type_ids

    def in_project(self, project_id):
        return not self._project_ids or project_id in self._project_ids

    def applies(self, type_id, project_id):
        return self.in_type(type_id) and self.in_project(project_id)

    def seen_by(self, manage):
        """Whether somebody sees it who can (or can't) manage the project."""
        return manage or not self.hidden

    @property
    def hint(self):
        """The rules, for the person who fills it in."""
        parts = []
        if self.required and self.kind not in (Kind.YES_NO, Kind.CALCULATED):
            parts.append(say("has to be filled in"))
        if self.smallest and self.largest:
            parts.append(
                say(
                    "{smallest} to {largest}",
                    smallest=comma(self.smallest),
                    largest=comma(self.largest),
                )
            )
        elif self.smallest or self.largest:
            parts.append(
                say("at least {smallest}", smallest=comma(self.smallest))
                if self.smallest
                else say("at most {largest}", largest=comma(self.largest))
            )
        if self.longest:
            parts.append(say("at most {longest} characters", longest=self.longest))
        if self.calculated:
            parts.append(f"{self.first.shown} {word(self.operation)} {self.second.shown}")
        if self.hidden:
            parts.append(say("only managers see this"))
        return ", ".join(parts)

    def show(self, raw):
        """As people read it, and as it stands in the form."""
        if self.kind == Kind.YES_NO:
            return raw or "no"
        if self.kind == Kind.CHOICE and raw:
            return self._entries_by_raw[raw].name
        return raw

    def here(self, shown):
        """What show() has made, in the present language"""
        if not is_german() or not shown:
            return shown
        if self.kind == Kind.YES_NO:
            return word(shown)
        if self.is_number:
            return comma(shown)
        return says.shown(says.read_day(shown)) if self.kind == Kind.DATE else shown

    @property
    def start_text(self):
        return self.show(self.from_start) if self.from_start else ""

    @property
    def start_here(self):
        return self.here(self.start_text)

    def read(self, text, now=""):
        """The raw value of what somebody typed or chose. Raises ValidationError.
        An entry that was taken out can only stay where it is now."""
        text = text.replace("\0", "").strip()
        if self.kind == Kind.YES_NO:
            text = {"ja": "yes", "nein": "no"}.get(text.casefold(), text) if is_german() else text
            if text.casefold() not in ("yes", "no", ""):
                raise ValidationError(say("{name}: enter yes or no.", name=self.shown))
            return "yes" if text.casefold() == "yes" else ""
        if not text:
            return ""
        if self.kind == Kind.NUMBER:
            return self._read_number(text)
        if self.kind == Kind.DATE:
            day = read_day(text)
            if not day:
                raise ValidationError(say("{name}: enter a day like 2027-05-14.", name=self.shown))
            return day
        if self.kind == Kind.CHOICE:
            entry = find([e for e in self.entry_list if e.active or e.raw == now], text)
            if not entry:
                raise ValidationError(say("{name}: choose one from the list.", name=self.shown))
            return entry.raw
        longest = self.longest or LONGEST_TEXT
        if len(text) > longest:
            raise ValidationError(
                say(
                    "{name}: at most {longest} characters, please.",
                    name=self.shown,
                    longest=longest,
                )
            )
        return text

    def _read_number(self, text):
        raw = read_number(text)
        if raw is None:
            raise ValidationError(
                say(
                    "{name}: enter a number, like 8 or 2.5 (at most 12 digits before the point and 6 after it).",
                    name=self.shown,
                )
            )
        if self.smallest and Decimal(raw) < Decimal(self.smallest):
            raise ValidationError(
                say(
                    "{name}: the smallest possible value is {smallest}.",
                    name=self.shown,
                    smallest=comma(self.smallest),
                )
            )
        if self.largest and Decimal(raw) > Decimal(self.largest):
            raise ValidationError(
                say(
                    "{name}: the largest possible value is {largest}.",
                    name=self.shown,
                    largest=comma(self.largest),
                )
            )
        return raw

    def calculate(self, first, second):
        """From two raw numbers. app.js does the same while somebody is typing."""
        if not first or not second:
            return ""
        with localcontext(prec=60):
            a, b = Decimal(first), Decimal(second)
            result = {Operation.PLUS: a + b, Operation.MINUS: a - b, Operation.TIMES: a * b}[
                self.operation
            ].quantize(Decimal("0.01"), ROUND_HALF_UP)
        return format(result or abs(result), "f")  # never -0.00

    def fits(self, shown, wanted):
        """Does a value, as it is shown, fit what was typed into the filter?"""
        wanted = wanted.strip()
        if not shown:
            return False
        if self.is_number:
            number = read_number(wanted)
            return number is not None and Decimal(shown) == Decimal(number)
        if self.kind == Kind.DATE:
            return shown == read_day(wanted)
        shown, wanted = shown.casefold(), wanted.casefold()
        if self.kind == Kind.YES_NO:  # a saved view can be from somebody with the other language
            return wanted in (shown, german().get(shown))
        if self.kind == Kind.TEXT:
            return all(word in shown for word in wanted.split())
        return shown == wanted


class Entry(Named):
    """One of the possible values of a choice. It is never deleted, because tasks can have it."""

    field = models.ForeignKey(Field, on_delete=models.CASCADE, related_name="entries")
    active = models.BooleanField(default=True)  # False: taken out, can't be chosen any more

    class Meta:
        ordering = ["pk"]

    @property
    def raw(self):
        return str(self.pk)


class SomeField(models.Model):
    """Names one field of a task: one that every task has, or one of the administrator's."""

    builtin = models.CharField(max_length=20, blank=True)
    own = models.ForeignKey(
        Field, null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )

    class Meta:
        abstract = True

    @property
    def field_name(self):
        return self.own.name if self.own else self.builtin

    @property
    def field_shown(self):
        return self.own.shown if self.own else word(self.builtin)


class Step(SomeField):
    """People with this role can take tasks of the type from one status to the other. As long as
    a type has no steps, everything is allowed. The rules are in custom.steps; the field, if there
    is one, has to be filled in."""

    class Give(models.TextChoices):
        MAKER = "whoever made it", later("whoever made it")
        NOBODY = "nobody", later("nobody")
        PERSON = "person", later("person")

    type = models.ForeignKey(TaskType, on_delete=models.CASCADE, related_name="steps")
    old = models.ForeignKey(Status, on_delete=models.CASCADE, related_name="+")
    new = models.ForeignKey(Status, on_delete=models.CASCADE, related_name="+")
    role = models.CharField(
        max_length=20, choices=[(r, later(str(r))) for r in (Role.WORKER, Role.MANAGER)]
    )
    need_comment = models.BooleanField(default=False)
    other_person = models.BooleanField(default=False)
    give = models.CharField(max_length=20, choices=Give, blank=True)
    give_person = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    percent = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["type__position", "type", "old__position", "new__position", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["type", "old", "new", "role"], name="one_step_per_role")
        ]


class Fixed(SomeField):
    """Nobody can change this field while a task of the type is in the status."""

    type = models.ForeignKey(TaskType, on_delete=models.CASCADE, related_name="+")
    status = models.ForeignKey(Status, on_delete=models.CASCADE, related_name="+")

    class Meta:
        ordering = ["type__position", "type", "status__position", "pk"]


def read_number(text):
    """12, 12.5 or 12,5 in the shortest form; None if it isn't a number."""
    match = re.fullmatch(
        r"([+-]?)([0-9]*)(?:\.([0-9]*))?", plain_number(text, 6).strip().replace(",", ".")
    )
    if not match or not (match[2] or match[3]):
        return None
    whole, part = match[2].lstrip("0") or "0", (match[3] or "").rstrip("0")
    if len(whole) > 12 or len(part) > 6:
        return None
    number = f"{whole}.{part}" if part else whole
    return f"-{number}" if match[1] == "-" and number != "0" else number


def read_day(text):
    """The day in its fixed form, 2027-05-14, or None"""
    try:
        return says.read_day(text).isoformat()
    except ValueError:
        return None


def all_fields():
    """All fields with everything that belongs to them, read once."""
    fields = {f.pk: f for f in Field.objects.prefetch_related("types", "projects", "entries")}
    for field in fields.values():
        if field.calculated:
            field.first, field.second = fields[field.first_id], fields[field.second_id]
    return list(fields.values())


def read_raw(field, raws, type_id, project_id):
    """The raw value or the result, empty if a task of this type and project doesn't have the
    field. raws: {number of the field: raw value}; the field must come from all_fields."""
    if not field.applies(type_id, project_id):
        return ""
    if field.calculated:
        return field.calculate(
            *(read_raw(part, raws, type_id, project_id) for part in (field.first, field.second))
        )
    return raws.get(field.pk, "")


def shown_values(fields, type_id, project_id, raws, manage):
    """[(field, text)] for the fields that a task has and the person sees."""
    return [
        (field, field.show(read_raw(field, raws, type_id, project_id)))
        for field in fields
        if field.seen_by(manage) and field.applies(type_id, project_id)
    ]
