"""What a list of tasks can show, sort and filter by: the columns, their names and comparisons.

Everything works on a "row": a Task or a tasks.lists.Row, with the texts of the administrator's
fields as *this person* sees them in .own_texts. So what is hidden from somebody can't be found
out by sorting or filtering either."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from custom.models import Field, Kind, find, read_day, read_number
from workshop.says import is_german, later, say, word
from workshop.search import fold

from .fields import as_text, here, value_of
from .models import Priority

WORD, NUMBER, DAY = "word", "number", "day"

# The names in the addresses, and what stands above the column
BUILTIN = {
    "number": (later("No."), NUMBER),
    "title": (later("Title"), WORD),
    "type": (later("Type"), WORD),
    "status": (later("Status"), WORD),
    "priority": (later("Priority"), WORD),
    "assignee": (later("Assigned to"), WORD),
    "start": (later("First day"), DAY),
    "due": (later("Last day"), DAY),
    "estimate": (later("Hours"), NUMBER),
    "percent": (later("Done"), NUMBER),
    "project": (later("Project"), WORD),
}
DAYS = "days in status"  # can only be shown

# What the names are in German; both can be typed there
GERMAN = {
    "number": "Nummer",
    "title": "Titel",
    "type": "Typ",
    "status": "Status",
    "priority": "Priorität",
    "assignee": "zugewiesen an",
    "start": "erster Tag",
    "due": "letzter Tag",
    "estimate": "Stunden",
    "percent": "Prozent",
    "project": "Projekt",
    DAYS: "Tage im Status",
}

COMPARISONS = {
    "is": None,  # None: for all kinds
    "is not": None,
    "contains": None,
    "is empty": None,
    "is not empty": None,
    "before": DAY,
    "after": DAY,
    "in the next days": DAY,
    "more than days ago": DAY,
    "at least": NUMBER,
    "at most": NUMBER,
}
OWN = "(own)"
WITHOUT_VALUE = ["is empty", "is not empty"]
ME = "me"


@dataclass(frozen=True)
class Column:
    name: str
    label: str
    kind: str
    own: Field | None = None

    @property
    def token(self):
        """How a saved view names it: this stays when the field gets another name."""
        return f"own:{self.own.pk}" if self.own else self.name

    @property
    def is_number(self):
        return self.kind == NUMBER

    @property
    def shown(self):
        """Its name for people. An own field can be called like another column: then .name is longer."""
        if self.own:
            longer = self.name.removeprefix(self.own.name).replace(OWN, say("(own)"))
            return self.own.shown + longer
        return GERMAN[self.name] if is_german() else self.name

    def shown_text(self, row):
        """The text in the language of whoever reads it"""
        if self.own:
            return self.own.here(self.text(row))
        if self.name in ("status", "type"):
            return getattr(row, self.name).shown
        return here(self.name, self.text(row))

    def text(self, row):
        """In its fixed form. Empty if there is nothing."""
        if self.own:
            return row.own_texts.get(self.own, "")
        if self.name == "number":
            return str(row.pk)
        if self.name == "project":
            return row.project.key
        if self.name == DAYS:
            return str(row.days)
        return as_text(value_of(row, self.name))

    def order(self, row):
        """What sorting compares, None if there is nothing."""
        text = self.text(row)
        if not text:
            return None
        if self.own:
            return Decimal(text) if self.is_number else text if self.kind == DAY else in_abc(text)
        if self.name == "status":
            return row.status.position, row.status.pk
        if self.name == "priority":
            return Priority.values.index(row.priority)
        if self.name == "number":
            return row.pk
        return in_abc(text) if self.kind == WORD else getattr(row, self.name)


def in_abc(text):
    """Capitals and accents make no difference, unless everything else is the same."""
    plain = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in plain if not unicodedata.combining(char)), text


class Columns:
    """All columns that a person can use. own_fields: those that this person sees."""

    def __init__(self, own_fields):
        self.by_name = {name: Column(name, label, kind) for name, (label, kind) in BUILTIN.items()}
        for own in own_fields:
            name = own.name
            while name in self.by_name:  # an own field that is called "title"
                name += f" {OWN}"
            kind = NUMBER if own.is_number else DAY if own.kind == Kind.DATE else WORD
            self.by_name[name] = Column(name, own.shown, kind, own)
        self.names = list(self.by_name)  # to sort and to filter
        self.by_name.setdefault(DAYS, Column(DAYS, later("Days"), NUMBER))
        self.by_token = {column.token: column for column in self.by_name.values()}
        self.by_folded = {fold(c.shown): c for c in reversed(self.by_name.values())}
        self.by_folded |= {fold(name): c for name, c in reversed(self.by_name.items())}

    def find(self, name):
        name = name.strip()
        return self.by_name.get(name) or self.by_token.get(name) or self.by_folded.get(fold(name))

    def read(self, text):
        """The columns in a text with commas, and how many names in it mean nothing. The name of
        a field can have commas itself, so the longest one that fits counts."""
        parts, found, unknown = text.split(","), {}, 0
        while parts:
            if not parts[0].strip():
                parts.pop(0)
                continue
            for size in range(min(len(parts), 20), 0, -1):
                if column := self.find(",".join(parts[:size])):
                    found[column.name] = column
                    break
            else:
                size, unknown = 1, unknown + 1
            del parts[:size]
        return list(found.values()), unknown

    def own(self, own):
        return self.by_token.get(f"own:{own.pk}")


class Unclear(Exception):
    """The value of a filter makes no sense."""


@dataclass
class People:
    """Whom a name in a filter means."""

    me: int
    labels: dict  # number of the person: name, with the address if several have the same


def comparing(column, comparison, value, people, things, today):
    """A function that says whether a row fits. Raises Unclear.
    things: {"status": all statuses, "type": all types}"""
    kind = COMPARISONS[comparison]
    if kind and kind != column.kind:
        raise Unclear(
            say(
                f"“{{comparison}}” is only for {'days' if kind == DAY else 'numbers'}, and “{{name}}” is something else.",
                comparison=word(comparison),
                name=column.shown,
            )
        )
    if comparison == "is empty":
        return lambda row: not column.text(row)
    if comparison == "is not empty":
        return lambda row: bool(column.text(row))
    if comparison == "is":
        return _same(column, value, people, things)
    if comparison == "is not":
        same = _same(column, value, people, things)
        return lambda row: not same(row)
    if comparison == "contains":
        part = fold(value)
        if column.name == "project":
            return lambda row: part in fold(row.project.key) or part in fold(row.project.name)
        if is_german():
            return lambda row: (
                part in fold(column.shown_text(row)) or part in fold(column.text(row))
            )
        return lambda row: part in fold(column.text(row))
    if kind == NUMBER:
        limit = _number(value)
        if comparison == "at least":
            return lambda row: (n := column.order(row)) is not None and n >= limit
        return lambda row: (n := column.order(row)) is not None and n <= limit
    return _between(column, *_period(comparison, value, today))


def _same(column, value, people, things):
    if column.kind == NUMBER:
        number = _number(value.strip().removeprefix("#") if column.name == "number" else value)
        return lambda row: column.order(row) == number
    if column.kind == DAY:
        day = _day(value)
        return lambda row: column.text(row) == day.isoformat()
    wanted = fold(value)
    if column.name == "assignee":
        if wanted == ME:
            return lambda row: row.assignee_id == people.me
        found = {pk for pk, label in people.labels.items() if fold(label) == wanted}
        return lambda row: row.assignee_id in found or fold(column.text(row)) == wanted
    if column.name == "project":
        return lambda row: wanted in (fold(row.project.key), fold(row.project.name))
    # Those also know their former names.
    named = column.own.entry_list if column.own and column.own.kind == Kind.CHOICE else ()
    if thing := find(things.get(column.name, named), value):
        wanted = fold(thing.name)
    if is_german():
        return lambda row: wanted in (fold(column.text(row)), fold(column.shown_text(row)))
    return lambda row: fold(column.text(row)) == wanted


def _between(column, first, last):
    first = first.isoformat() if first else ""
    last = last.isoformat() if last else "9999-12-31"
    return lambda row: (day := column.text(row)) != "" and first <= day <= last


def _period(comparison, value, today):
    """The first and the last day that fit; None: no limit"""
    try:
        if comparison == "before":
            return None, _day(value) - timedelta(days=1)
        if comparison == "after":
            return _day(value) + timedelta(days=1), None
        if not re.fullmatch("[0-9]{1,6}", value.strip()):
            raise Unclear(say("enter a whole number of days, like 7."))
        days = int(value)
        if comparison == "in the next days":  # today is the first of them
            return today, today + timedelta(days=days - 1)
        return None, today - timedelta(days=days + 1)
    except OverflowError:
        raise Unclear(say("this is outside of the calendar.")) from None


def _day(value):
    if not (day := read_day(value)):
        raise Unclear(say("enter a day like 2027-05-14."))
    return date.fromisoformat(day)


def _number(value):
    if (number := read_number(value)) is None:
        raise Unclear(say("enter a number, like 8 or 2.5."))
    return Decimal(number)
