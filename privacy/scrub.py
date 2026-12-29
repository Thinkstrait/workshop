"""Taking a name out of all texts that are kept: comments, descriptions, minutes, messages, histories,
what is in the bin ...

It goes over all columns with text of all tables, so that nothing has to be added here when there is a
new one. The rows are read as they are in the database: texts that are kept in both languages (see
workshop.says) and lists stay what they are, only the names inside them change."""

import json
import re
import unicodedata

from django.apps import apps
from django.db import IntegrityError, connection, models, transaction

from people.models import User
from workshop.says import MARK
from workshop.search import fold

LEFT_ALONE = {"auth", "contenttypes", "sessions", "protocol", "people.User", "people.SpareCode",
              "people.PasswordLink", "people.SignIn", "api.Key", "clients.Knock"}  # fmt: skip
# Columns that hold a word of ours, a secret or an address and no text of a person
NO_TEXT = {"secret", "digest", "form_secret", "fingerprint", "picture_type", "weekdays", "works_on",
           "kind", "field", "builtin", "unit", "event", "address", "way", "lanes"}  # fmt: skip
FOLDED = {("wiki", "key"), ("documents.Content", "text")}  # kept in small letters, for finding


def columns():
    """Yields (model, [(field, is it JSON)])"""
    for model in apps.get_models():
        meta = model._meta
        if meta.app_label in LEFT_ALONE or meta.label in LEFT_ALONE or not meta.managed:
            continue
        found = []
        for field in meta.concrete_fields:
            if isinstance(field, models.JSONField):
                found.append((field, True))
            elif isinstance(field, (models.CharField, models.TextField)):
                if (
                    not field.choices
                    and field.name not in NO_TEXT
                    and meta.label != "projects.Project"
                ):
                    found.append((field, False))
                elif meta.label == "projects.Project" and field.name in (
                    "name",
                    "description",
                    "client_address",
                ):
                    found.append((field, False))
        if found:
            yield model, found


def _is_folded(model, field):
    meta = model._meta
    return (meta.app_label, field.name) in FOLDED or (meta.label, field.name) in FOLDED


def _words(name, before=r"\s+"):
    return before.join(map(re.escape, name.split()))


class _One:
    """Finds one person."""

    def __init__(self, person, new, others):
        """others: the names of everybody else who is still here"""
        name, email = person.name, person.shown_email
        self.new = new
        same = fold(name)
        longer = [one for one in others if same != fold(one) and re.search(_words(same), fold(one))]
        self.unique = same not in map(fold, others)
        address = rf"(?<![\w.+-]){re.escape(email)}(?![\w-]|\.\w)"
        parts = [rf"(?i:{_words(name)}\s*\({re.escape(email)}\))", f"(?i:{address})"]
        if self.unique:
            forms = {name, unicodedata.normalize("NFC", name), unicodedata.normalize("NFD", name)}
            forms |= {one.upper() for one in forms}
            ends = "(?:s(?![^\\W_]))?" if len(name) > 3 else ""  # "Ritas Bohrer"
            if len(name.split()) > 1:
                by_name = f"(?i:{'|'.join(map(_words, forms))})"
            else:  # a word like "will" or "rose" can mean something else; behind an @ it can't
                forms |= {one[:1].upper() + one[1:] for one in forms}
                either = "|".join(map(_words, forms))
                by_name = f"(?:(?<=@)(?i:{either})|(?:{either}))"
            parts.append(
                rf"(?<![^\W_])(?:{by_name})(?=(?:s)?(?![^\W_]))"
                if ends
                else rf"(?<![^\W_])(?:{by_name})(?![^\W_])"
            )
        keep = "|".join(
            rf"(?<![^\W_]){_words(one)}(?![^\W_])" for one in sorted(longer, key=len, reverse=True)
        )
        self.pattern = re.compile((f"(?P<keep>(?i:{keep}))|" if keep else "") + "|".join(parts))
        self.folded = (
            re.compile(rf"(?<![^\W_]){_words(same)}(?![^\W_])|{re.escape(fold(email))}")
            if self.unique
            else None
        )
        first = fold(name).split()[0] if name.split() else fold(name)
        self.signs = {first, fold(email)}
        self.signs |= {json.dumps(sign)[1:-1] for sign in self.signs}  # as it looks inside JSON
        self.signs |= {json.dumps(sign.upper())[1:-1].casefold() for sign in self.signs}

    def replace(self, text, folded=False):
        if folded and self.folded:
            return self.folded.sub(self.new, text)
        return self.pattern.sub(lambda m: m[0] if m.groupdict().get("keep") else self.new, text)


class Scrubber:
    def __init__(self, people, new):
        """people: whose names have to go; new: a function that says what stands there instead"""
        gone = {person.pk for person in people}
        others = User.objects.filter(left_at=None).exclude(pk__in=gone)
        others = list(others.values_list("name", flat=True))
        # The longest name first: "Ann Lee" is also in "Ann Lee Berg".
        people = sorted(people, key=lambda person: len(person.name), reverse=True)
        self.people = [
            _One(person, new(person), others) for person in people if person.name.strip()
        ]

    def text(self, text, folded=False):
        """A text as it is in the database"""
        if text.startswith(MARK):
            return MARK + json.dumps(self.value(json.loads(text[1:])), ensure_ascii=False)
        if text[:1] in ("{", "["):  # JSON that is kept as a text
            try:
                value = json.loads(text)
            except ValueError:
                value = None
            if isinstance(value, (dict, list)):
                new = self.value(value)
                return json.dumps(new, ensure_ascii="\\u" in text) if new != value else text
        for one in self.people:
            text = one.replace(text, folded)
        return text

    def value(self, value):
        """Something out of JSON"""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.value(one) for one in value]
        if isinstance(value, dict):
            if value.keys() == {"say", "with"}:  # the sentence itself is ours
                return {"say": value["say"], "with": self.value(value["with"])}
            return {self.text(name): self.value(one) for name, one in value.items()}
        return value

    def _concerns(self, text):
        folded = unicodedata.normalize("NFC", text).casefold()
        return any(sign in folded for one in self.people for sign in one.signs)

    def everywhere(self, only=None):
        """only: a function that says which rows of a model are meant, as a queryset; None for a model
        means none of them. Without it, all. Call it inside a transaction."""
        for model, fields in columns():
            rows = only(model) if only else model._base_manager.all()
            if rows is not None:
                self._table(model, fields, rows)

    def _table(self, model, fields, rows):
        table, key = connection.ops.quote_name(model._meta.db_table), model._meta.pk.column
        names = ", ".join(connection.ops.quote_name(field.column) for field, _ in fields)
        inside, values = rows.order_by().values("pk").query.sql_with_params()
        sql = f'SELECT "{key}", {names} FROM {table} WHERE "{key}" IN ({inside})'  # noqa: S608
        with connection.cursor() as cursor:
            cursor.execute(sql, values)
            found = []
            while some := cursor.fetchmany(1000):
                for pk, *texts in some:
                    new = {}
                    for (field, is_json), old in zip(fields, texts, strict=True):
                        if not isinstance(old, str) or not old or not self._concerns(old):
                            continue
                        changed = (
                            json.dumps(self.value(json.loads(old)))
                            if is_json
                            else self.text(old, _is_folded(model, field))
                        )
                        if changed != old:
                            if field.max_length and not changed.startswith(MARK):
                                changed = changed[: field.max_length]
                            new[field] = changed
                    if new:
                        found.append((pk, new))
        for pk, new in found:
            self._save(table, key, pk, new)

    def _save(self, table, key, pk, new):
        for ending in ("", f" ({pk})"):
            sets = ", ".join(f"{connection.ops.quote_name(field.column)} = %s" for field in new)
            values = [
                text + ending
                if field.unique or ending and not isinstance(field, models.JSONField)
                else text
                for field, text in new.items()
            ]
            try:
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute(f'UPDATE {table} SET {sets} WHERE "{key}" = %s', [*values, pk])  # noqa: S608
                return
            except IntegrityError:  # two that had different names have the same one now
                if ending:
                    raise


def finder_of(person):
    """A function that says whether somebody's name or address stands in a text, None if they have none"""
    if not person.name.strip():
        return None
    others = User.objects.filter(left_at=None).exclude(pk=person.pk).values_list("name", flat=True)
    one = _One(person, "", list(others))
    return lambda text: any(
        not match.groupdict().get("keep") for match in one.pattern.finditer(text)
    )
