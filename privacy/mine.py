"""Everything that there is about a person, for a ZIP file with readable JSON.

It goes over all tables that point to a person, so that a new one is never forgotten. Only secrets are
left out: they would help nobody but a thief."""

from django.apps import apps
from django.db import models

from custom.models import Field
from people.models import Team, User
from projects.access import visible_projects
from projects.models import Project
from protocol.book import entries
from tasks.models import Comment, Task
from topics.models import Reply, Topic
from wiki.models import Page
from workshop.says import Named, say

from .scrub import finder_of

SECRET = {"password", "second_step", "second_step_used", "calendar_secret", "session_key", "session_round",
          "digest", "secret", "wrong_tries"}  # fmt: skip
LEFT_OUT = {"people.SpareCode", "people.PasswordLink", "projects.Member"}

README = """These are the data that Workshop has about {name}, as of {day}.

account.json    the account itself
*.json          everything that belongs to this person or was done by them, one file for each kind.
                "as" says in which way: as the author, the person who has a task ...
mentions.json   texts of others in which the name stands, from the projects that this person sees
protocol.json   what the administrator can look up about signing in, rights and data
files/          the files that this person has added
"""


def _plain(value):
    """Something behind a foreign key, so that people know what it is"""
    if value is None:
        return None
    if isinstance(value, User):
        return value.name
    if isinstance(value, Task):
        return {"number": value.pk, "title": value.title, "project": value.project.key}
    if isinstance(value, Project):
        return value.key
    if isinstance(value, (Team, Named, Field)):
        return value.name
    return {"id": value.pk, "text": str(value)}


def _row(one, me):
    row = {}
    for field in one._meta.concrete_fields:
        if field.name in SECRET:
            continue
        if field.is_relation:
            row[field.name] = _plain(getattr(one, field.name))
        elif isinstance(field, models.FileField):
            continue  # it is in files/
        else:
            row[field.name] = getattr(one, field.name)
    return row


def _pointing_to_people():
    """[(model, field)]"""
    for model in apps.get_models():
        if model._meta.label in LEFT_OUT:
            continue
        for field in [*model._meta.concrete_fields, *model._meta.many_to_many]:
            if field.is_relation and field.related_model is User:
                yield model, field


def data_of(person):
    """({name of the file: data}, the files). Call it inside a transaction, so that it fits together."""
    found, files = {}, []
    for model, field in _pointing_to_people():
        rows = model._base_manager.filter(**{field.name: person}).order_by("pk")
        name = f"{model._meta.verbose_name_plural.replace(' ', '-')}.json"
        for one in rows.iterator():
            row = found.setdefault(name, {}).setdefault(one.pk, _row(one, person))
            row.setdefault("as", []).append(field.verbose_name)
            for file in one._meta.concrete_fields:
                # A file belongs to whoever has added it, not to whoever has read it.
                if isinstance(file, models.FileField) and len(row["as"]) == 1:
                    files.append(_file(one, getattr(one, file.name)))
    data = {name: list(rows.values()) for name, rows in found.items()}
    data["account.json"] = _row(person, person)
    data["mentions.json"] = _mentions(person)
    data["protocol.json"] = [
        {
            "at": entry.at,
            "kind": entry.kind,
            "by": _name_in(entry.person, person),
            "text": entry.text(_Only(person)),
        }
        for entry in entries()
        if person.pk in entry.people
    ]
    return data, files


class _Only(dict):
    """People in the protocol: only this one by name, because the entries are about them alone"""

    def __init__(self, person):
        super().__init__({person.pk: person})


def _name_in(number, person):
    return person.name if number == person.pk else number


def _file(one, file):
    when = next(getattr(one, name) for name in ("added_at", "uploaded_at") if hasattr(one, name))
    kind = one._meta.verbose_name.replace(" ", "-")
    return f"files/{kind}-{one.pk}-{safe(one.name)}", file, one.size, when


def safe(name):
    from documents.zips import file_name

    return file_name(name)


def _mentions(person):
    """Texts of others with the name in them"""
    finder, seen, found = finder_of(person), visible_projects(person), []
    if finder is None:
        return found
    places = [
        (Task, "description", "created_by", "project"),
        (Comment, "text", "author", "task__project"),
        (Topic, "text", "author", "project"),
        (Reply, "text", "author", "topic__project"),
        (Page, "text", None, "project"),
    ]
    for model, text, author, project in places:
        rows = model.objects.filter(**{f"{project}__in": seen})
        if author:
            rows = rows.exclude(**{author: person})
        for one in rows.order_by("pk").iterator():
            if finder(getattr(one, text)):
                found.append(
                    {"in": model._meta.verbose_name, "id": one.pk, "text": getattr(one, text)}
                )
    return found


def readme_of(person, day):
    return say(README, name=person.name, day=day)
