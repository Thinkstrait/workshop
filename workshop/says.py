"""Saying something in the language of whoever reads it.

Every sentence in the code is written in English inside say(), with the values next to it:
say("On {day} there are {count} left.", day=day, count=3). The German sentence is found in
german.json by the English one. Days and numbers are handed over as they are, not as text: they
look different in the two languages. The texts of the pages in templates/ are found without any
mark, see workshop.pages.

A sentence that is kept (a message in the inbox, a line in a history) is written into a SaidField
or a SaidJSONField: it isn't the text that is kept then, but what is needed to say it again in the
language of whoever opens the page."""

import json
import re
from datetime import date, datetime, time
from decimal import Decimal
from functools import cache, wraps
from pathlib import Path

from django.core.exceptions import PermissionDenied
from django.db import models
from django.http import Http404
from django.utils import timezone, translation
from django.utils.functional import Promise, lazy

LANGUAGES = {"en": "English", "de": "Deutsch"}


def is_german():
    return (translation.get_language() or "").startswith("de")


def english():
    """with english(): for files and other programs, where nothing depends on the language"""
    return translation.override("en")


def in_english(view):
    """For a view that makes a file. If there is none, the page that says why is for a person."""

    @wraps(view)
    def inner(*args, **kwargs):
        try:
            with english():
                response = view(*args, **kwargs)
        except (PermissionDenied, Http404):
            return view(*args, **kwargs)
        return view(*args, **kwargs) if getattr(response, "status_code", 200) >= 400 else response

    return inner


@cache
def german():
    return json.loads(Path(__file__).with_name("german.json").read_text(encoding="utf-8"))


strange = set()  # the same for single words, but there can be texts of people as well
missing = set()  # what was asked for in German and isn't there; the tests look at it


def in_german(message):
    """The German text, or None"""
    found = german().get(message)
    if found is None and re.search("[A-Za-z]", re.sub(r"\{\w+\}", "", message)):
        missing.add(message)
    return found


class Said(str):
    """The text in the present language, and what it was made of"""

    message = None
    values = {}


class Joined(str):
    """Several of them, one after the other"""

    parts = ()
    between = ""


class Money(str):
    cents = 0


class Number(str):
    plain = "0"  # with a point


def _filled(text, values):
    """Not str.format(): a message can come out of a file that somebody has brought in."""
    if not values:
        return text
    return re.sub(
        r"\{\{|\}\}|\{(\w+)\}",
        lambda m: shown(values[m[1]]) if m[1] in values else m[0] if m[1] else m[0][0],
        text,
    )


def say(message, **values):
    if isinstance(message, Promise):
        return _unwrapped(message)
    message = str(message)
    text = is_german() and in_german(message) or message
    said = Said(_filled(text, values))
    said.message, said.values = message, values
    return said


# For what is made when the program starts (labels, choices): it becomes a text when it is shown.
later = lazy(say, str)


def word(text):
    """A single word from the database (a state, a role ...), or whatever else can be a message. What
    isn't a text of ours stays as it is."""
    if isinstance(text, Promise):
        return _unwrapped(text)
    if not text or not isinstance(text, str):
        return text
    if is_german() and text not in german():
        strange.add(str(text))
    said = Said(german().get(text, text) if is_german() else text)
    said.message, said.values = str(text), {}
    return said


def listed(parts, between=", "):
    """Like between.join(parts), for a list that can be kept"""
    parts = [part if isinstance(part, (str, Named)) else str(part) for part in parts]
    joined = Joined(between.join(shown(part) for part in parts))
    joined.parts, joined.between = parts, between
    return joined


class Named:
    """Mixed into what has a name in both languages: .name and .german_name"""

    german_name = ""

    @property
    def shown(self):
        return is_german() and self.german_name or self.name


def shown(value):
    """How a value looks in the present language"""
    if isinstance(value, Promise):
        return str(value)
    if isinstance(value, str):
        return value
    if isinstance(value, Named):
        return value.shown
    if isinstance(value, datetime):
        return in_format(value, "Y-m-d H:i")
    if isinstance(value, date):
        return in_format(value, "Y-m-d")
    if isinstance(value, time):
        return f"{value:%H:%M}"
    if isinstance(value, (Decimal, float)):
        return comma(str(value))
    return str(value)


GERMAN_DAYS = [
    ("Y-m-d", "d.m.Y"),
    ("Y-m", "m.Y"),
    ("m-d", "d.m."),
    ("j M", "j. M"),
    ("j F", "j. F"),
]


def in_format(moment, style):
    """style: as in the filter "date" of Django, written the English way"""
    from django.template.defaultfilters import date as format_date

    if isinstance(moment, datetime) and timezone.is_aware(moment):
        moment = timezone.localtime(moment)
    if is_german():
        for ours, theirs in GERMAN_DAYS:
            style = style.replace(ours, theirs)
    return format_date(moment, style)


def comma(text):
    """12.5 as 12,5 in German; for a number that is a text already"""
    number = Number(text.replace(".", ",") if is_german() else text)
    number.plain = str(text)
    return number


def month_text(first):
    """Like May 2027"""
    return in_format(first, "F Y")


# What people type. In German the German way is understood as well as the other one.


def read_day(text):
    """A day like 2027-05-14, in German also like 14.05.2027. Raises ValueError."""
    text = str(text).strip()
    if is_german() and (
        match := re.fullmatch(r"(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4})", text, re.ASCII)
    ):
        return date(int(match[3]), int(match[2]), int(match[1]))
    return datetime.strptime(text, "%Y-%m-%d").date()


def plain_day(text):
    """What was typed; a day that was typed the German way as the other one"""
    try:
        return read_day(text).isoformat() if text and is_german() else text
    except ValueError:
        return text


def plain_number(text, places=0):
    """1.234,50 as 1234.50 in German; other texts as they are. 1.234 are thousands, except where so
    many digits behind the point are possible and always were understood like that."""
    if not is_german():
        return text
    if re.fullmatch(r"\s*[+-]?[0-9]{1,3}(\.[0-9]{3})+(,[0-9]*)?\s*", text) and (
        "," in text or text.count(".") > 1 or places < 3
    ):
        return text.replace(".", "").replace(",", ".")
    return text


# Keeping what was said


def pack(value):
    """As JSON"""
    if isinstance(value, Said):
        return {
            "say": value.message,
            "with": {name: pack(one) for name, one in value.values.items()},
        }
    if isinstance(value, Joined):
        return {"join": [pack(one) for one in value.parts], "between": value.between}
    if isinstance(value, Money):
        return {"cents": value.cents}
    if isinstance(value, Number):
        return {"number": value.plain}
    if isinstance(value, Named):
        return {"name": value.name, "german": value.german_name}
    if isinstance(value, Promise):
        return {"say": str(value), "with": {}} if not is_german() else pack(_unwrapped(value))
    if isinstance(value, datetime):
        return {"moment": value.isoformat()}
    if isinstance(value, date):
        return {"day": value.isoformat()}
    if isinstance(value, time):
        return f"{value:%H:%M}"
    if isinstance(value, (Decimal, float)):
        return {"number": str(value)}
    if value is None or isinstance(value, (int, str)):
        return value
    if isinstance(value, dict):
        return {name: pack(one) for name, one in value.items()}
    if isinstance(value, (list, tuple)):
        return [pack(one) for one in value]
    return str(value)


def _unwrapped(promise):
    args, kwargs = promise._args, promise._kw
    return say(*args, **kwargs)


class _Kept(Named):
    def __init__(self, name, german_name):
        self.name, self.german_name = name, german_name

    def __str__(self):
        return self.name


KINDS = [
    {"say", "with"},
    {"join", "between"},
    {"cents"},
    {"name", "german"},
    {"moment"},
    {"day"},
    {"number"},
]


def unpack(kept):
    if isinstance(kept, list):
        return [unpack(one) for one in kept]
    if not isinstance(kept, dict):
        return kept
    if not any(keys <= kept.keys() and len(keys) == len(kept) for keys in KINDS):
        return {name: unpack(one) for name, one in kept.items()}
    if "say" in kept:
        return say(kept["say"], **{name: unpack(one) for name, one in kept["with"].items()})
    if "join" in kept:
        return listed([unpack(one) for one in kept["join"]], kept["between"])
    if "cents" in kept:
        from .amounts import show_money

        return show_money(kept["cents"])
    if "name" in kept:
        return _Kept(kept["name"], kept["german"])
    if "moment" in kept:
        return datetime.fromisoformat(kept["moment"])
    if "day" in kept:
        return date.fromisoformat(kept["day"])
    return comma(kept["number"])


MARK = "\x1e"  # begins a text that is kept like this; nobody can type it


def to_text(value):
    """For a text column"""
    if isinstance(value, (Said, Joined, Money, Number, Promise)):
        return MARK + json.dumps(pack(value), ensure_ascii=False)
    return value


def from_text(kept):
    if isinstance(kept, str) and kept.startswith(MARK):
        return unpack(json.loads(kept[1:]))
    return kept


class SaidField(models.TextField):
    """A text of the application or of a person"""

    def get_prep_value(self, value):
        # Not that of TextField: it would make the text of the present language out of it.
        text = to_text(value)
        return text if text is None else str(text)

    def from_db_value(self, value, expression, connection):
        return from_text(value)

    def value_to_string(self, obj):
        return to_text(self.value_from_object(obj))

    def to_python(self, value):
        return from_text(value) if isinstance(value, str) else super().to_python(value)


class SaidJSONField(models.JSONField):
    """Lists and dictionaries with them"""

    def get_db_prep_value(self, value, connection, prepared=False):
        if isinstance(value, (list, dict)):
            value = pack(value)
        return super().get_db_prep_value(value, connection, prepared)

    def from_db_value(self, value, expression, connection):
        return unpack(super().from_db_value(value, expression, connection))

    def value_from_object(self, obj):
        return pack(super().value_from_object(obj))

    def to_python(self, value):
        return unpack(super().to_python(value))
