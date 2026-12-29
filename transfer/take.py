"""A project as a ZIP file: data.json with all that is known about it, and its files."""

import json
import zipfile
from pathlib import PurePath

from django.core.serializers.json import DjangoJSONEncoder
from django.db import models, transaction
from django.utils import timezone

from custom.models import Field, Kind, Status, TaskType
from documents.models import Document
from documents.zips import PACKED, _Outlet, file_name
from hours.models import WorkKind
from people.models import Team, User
from tasks.models import Value
from workshop.says import say

from .rows import FORMAT, TABLES, as_row, members_of

PROJECT = ["description", "public", "works_on", "surcharge", "tax", "client_address", "is_template"]
README = "This is the project {name} ({key}), taken out of Workshop on {day}.\n\nIt can be brought in again on another server with Workshop: the administrator finds “Bring in” in\nthe menu there. data.json has everything about the project, the folder “files” the files that belong\nto its tasks, documents and pages.\n"


def data_of(project):
    """Returns what comes into data.json, and [(name in the ZIP file, FieldFile, moment)]"""
    with transaction.atomic():  # so that everything fits together
        rows, files = {}, []
        # The numbers of what isn't part of a project, but is needed to understand it
        used = {model: set() for model in (User, Team, WorkKind, Field, TaskType, Status)}
        for table in TABLES:
            relations = [one for one in table.fields if isinstance(one, models.ForeignKey)]
            rows[table.label] = []
            for one in table.of(project).order_by("pk"):
                row = as_row(table, one)
                for relation in relations:
                    if relation.related_model in used:
                        used[relation.related_model].add(row[relation.name])
                if table.file and one.file.storage.exists(one.file.name):
                    folder = one._meta.label.lower().replace(".", "-")
                    row["file"] = f"files/{folder}/{one.pk}/{file_name(one.name)}"
                    moment = getattr(one, "added_at", None) or one.uploaded_at
                    files.append((row["file"], one.file, one.size, moment))
                rows[table.label].append(row)
        members = members_of(project)
        used[User] |= {user for user, _ in members}
        types = TaskType.objects.all()
        # Also those without a task, if they can be chosen in the project
        used[TaskType] |= {t.pk for t in types.exclude(unused_in=project)}
        fields = _fields(project, used[Field])
        data = {
            "format": FORMAT,
            "taken_out_at": timezone.localtime().isoformat(timespec="seconds"),
            "project": {"key": project.key, "name": project.name}
            | {name: getattr(project, name) for name in PROJECT}
            | {"created_at": project.created_at},
            "members": [{"user": user, "role": role} for user, role in members],
            "people": [
                {"pk": one.pk, "email": one.shown_email, "name": one.name, "kind": one.kind}
                for one in User.objects.filter(pk__in=used[User] - {None})
            ],
            "teams": _named(Team, used[Team]),
            "work_kinds": _named(WorkKind, used[WorkKind]),
            "statuses": [
                {
                    "pk": s.pk,
                    "name": s.name,
                    "german_name": s.german_name,
                    "closed": s.closed,
                    "waiting": s.waiting,
                }
                for s in Status.objects.all()
                if s.from_start or s.pk in used[Status] | {t.after_subtasks_id for t in types}
            ],
            "types": [
                {
                    "pk": one.pk,
                    "name": one.name,
                    "german_name": one.german_name,
                    "text": one.text,
                    "after_subtasks": one.after_subtasks_id,
                    "in_use": not one.unused_in.filter(pk=project.pk).exists(),
                }
                for one in types
                if one.pk in used[TaskType]
            ],
            "fields": fields,
            "rows": rows,
            # Which documents belong to which tasks
            "document_tasks": list(
                Document.tasks.through.objects.filter(
                    document__in=[row["pk"] for row in rows[Document._meta.label]],
                    task__project=project,
                ).values_list("document", "task")
            ),
        }
        return data, files


def _named(model, numbers):
    found = model.objects.filter(pk__in=numbers - {None})
    return [{"pk": one.pk, "name": one.name} for one in found]


def _fields(project, used):
    """The administrator's fields that tasks have here, each one after those it is calculated from"""
    with_values = Value.objects.filter(task__project=project).exclude(raw="")
    used = used | set(with_values.values_list("field", flat=True))
    found = {
        own.pk: own
        for own in Field.objects.prefetch_related("types", "projects", "entries")
        if own.in_project(project.pk) or own.pk in used
    }
    for own in list(found.values()):
        for part in (own.first, own.second):
            if part:
                found.setdefault(part.pk, part)
    rows = [
        {
            "pk": own.pk,
            "name": own.name,
            "german_name": own.german_name,
            "kind": own.kind,
            "types": [one.pk for one in own.types.all()],
            "entries": [
                {"pk": one.pk, "name": one.name, "active": one.active} for one in own.entries.all()
            ],
        }
        | {
            name: getattr(own, name)
            for name in (
                "required", "in_list", "managers_only", "from_start", "smallest", "largest",
                "longest", "operation", "first_id", "second_id",
            )
        }
        for own in found.values()
    ]  # fmt: skip
    return sorted(rows, key=lambda row: (row["kind"] == Kind.CALCULATED, row["pk"]))


def pieces(project, data, files):
    readme = say(README, name=project.name, key=project.key, day=timezone.localdate())
    return zip_pieces([("README.txt", readme), ("data.json", as_json(data))], files)


def as_json(data):
    return json.dumps(data, ensure_ascii=False, cls=DjangoJSONEncoder, indent=1)


def zip_pieces(texts, files):
    """The ZIP file, sent while it is made. So a large one begins at once and needs no space. texts:
    [(name, text)]; files: [(name, the value of a FileField, size, when it was added)]"""
    outlet = _Outlet()
    now = timezone.localtime()
    with zipfile.ZipFile(outlet, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in texts:
            archive.writestr(_info(name, now), text.encode("utf-8", "replace"))
        yield outlet.take()
        for name, file, size, moment in files:
            info = _info(name, timezone.localtime(moment))
            if PurePath(name).suffix.lower() in PACKED:
                info.compress_type = zipfile.ZIP_STORED
            info.file_size = size  # so that it knows whether it is a very large one
            try:
                content = file.storage.open(file.name, "rb")
            except FileNotFoundError:  # deleted since the data were read
                continue
            with content, archive.open(info, "w") as target:
                while chunk := content.read(256 * 1024):
                    target.write(chunk)
                    if part := outlet.take():
                        yield part
    yield outlet.take()


def _info(name, when):
    info = zipfile.ZipInfo(name, when.timetuple()[:6])
    info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o100644 << 16
    return info
