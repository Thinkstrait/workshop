"""A project from a ZIP file becomes a new one here, with new numbers. The file can come from anywhere
and be damaged, so nothing in it is believed: every value is checked by the rules of its field, and
no name in it is ever used as a path.

People are matched by e-mail. For whoever doesn't have an account here there is a name without one: it
stands on what they did, but nobody can sign in as them or give them anything. If they sign up later,
that is somebody new."""

import json
import shutil
import zipfile
from secrets import token_hex

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.files.base import File
from django.db import IntegrityError, transaction
from django.db.models import ForeignKey, Max

from custom.models import Entry, Field, Kind, Status, TaskType, find
from documents.models import Content, Document
from documents.models import Version as DocumentVersion
from documents.reading import NewFile, picture_type_of
from hours.models import EntryChange, WorkKind
from people.models import Kind as PersonKind
from people.models import Team, User
from projects.models import Membership, Project, Role
from tasks.models import Change, Comment, PlannedTask, Repeat, Task, Trace, Value, Watcher
from topics.models import Reply, Topic
from wiki.links import note_comment, note_page, note_task
from wiki.models import Page, PageFile
from wiki.models import Version as PageVersion
from workshop.says import listed, say
from workshop.uploads import files_go_too

from .rows import FORMAT, TABLES, Damaged, Numbers, value_of
from .take import PROJECT
from .texts import Texts

MOST_DATA = 500 * 1024 * 1024  # bytes of data.json
MOST_TIMES = 200  # so many times smaller is no honest file in a ZIP file

# Fields with the numbers of tasks that aren't relations
BY_NUMBER = {Trace: "number", PlannedTask: "number", EntryChange: "number"}
# Where the application makes links in a text
WITH_LINKS = {
    Task: ["description"], Comment: ["text"], Page: ["text"], PageVersion: ["text"],
    Topic: ["text"], Reply: ["text"],
}  # fmt: skip


def data_in(archive):
    """What data.json says"""
    try:
        info = archive.getinfo("data.json")
        if info.file_size > MOST_DATA:
            raise Damaged(say("What it says about the project is too large."))
        data = json.loads(archive.read(info))
        if data["format"] != FORMAT:
            raise Damaged(say("It comes from another version of Workshop."))
        str(data["project"]["key"]), str(data["project"]["name"])
    except Damaged:
        raise
    except Exception:
        raise Damaged(say("This isn't a project that was taken out of Workshop.")) from None
    return data


def bring_in(archive, data, key, name, user):
    """Returns the new project and what is worth knowing about it: a list of sentences."""
    try:
        with files_go_too() as files:
            bringing = _Bringing(archive, data, key, name, user, files)
            bringing.unpack()  # takes long, so it is done before the database is locked
            with transaction.atomic():
                return bringing.write()
    except Damaged as why:
        raise Damaged(say("This file can't be brought in. {why}", why=why)) from None
    except (KeyError, TypeError, ValueError, AttributeError, IntegrityError, OverflowError) as why:
        raise Damaged(
            say(
                "This file can't be brought in, something in it is damaged ({name}).",
                name=type(why).__name__,
            )
        ) from why
    except (zipfile.BadZipFile, EOFError, NotImplementedError, RuntimeError):
        raise Damaged(
            say("This file can't be brought in, one of the files in it is damaged.")
        ) from None


class _Bringing:
    def __init__(self, archive, data, key, name, user, files):
        self.archive, self.data, self.key, self.name = archive, data, key, name
        self.user, self.files = user, files
        self.numbers = Numbers()
        self.unpacked = {}  # {(table, number): {field: value}}
        self.notes = []

    def _rows(self, table):
        rows = self.data["rows"].get(table.label, [])
        if not all(isinstance(row, dict) and isinstance(row.get("pk"), int) for row in rows):
            raise Damaged(say("In it, a row of {label} is wrong.", label=table.label))
        return rows

    # The files

    def unpack(self):
        infos = {info.filename: info for info in self.archive.infolist()}
        wanted = [
            (table, row, infos.get(row.get("file")))
            for table in TABLES
            if table.file
            for row in self._rows(table)
        ]
        size = sum(info.file_size for _, _, info in wanted if info)
        packed = sum(info.compress_size for _, _, info in wanted if info)
        if size > shutil.disk_usage(settings.DATA_DIR).free * 0.9:
            raise Damaged(say("There isn't enough space for its files on this server."))
        if size > 100 * 1024 * 1024 and size > packed * MOST_TIMES:
            raise Damaged(say("Its files would be larger than they can honestly be."))
        missing = 0
        for table, row, info in wanted:
            if info is None:
                missing += 1
                continue
            self.unpacked[table.label, row["pk"]] = self._unpack(table, row, info)
        if missing:
            self.notes.append(
                say("{missing} of its files are missing in the ZIP file.", missing=missing)
            )

    def _unpack(self, table, row, info):
        column = table.model._meta.get_field("file")
        with self.archive.open(info) as content:
            # Under a new name, made by chance; what the ZIP file calls it doesn't matter.
            name = column.storage.save(column.generate_filename(None, "x"), File(content))
        stored = column.attr_class(table.model(), column, name)
        self.files.append(stored)
        with column.storage.open(name, "rb") as content:
            found = {"file": name, "size": info.file_size}
            if table.model is PageFile:
                found["picture_type"] = picture_type_of(content)
            if table.model is DocumentVersion:
                # The same as for any document that somebody uploads
                upload = File(content, name=str(row["name"]))
                new = NewFile(upload)
                found |= {"picture_type": new.picture_type, "fingerprint": new.fingerprint}
                found["words"] = new.text
        return found

    # The rows

    def write(self):
        self._make_project()
        self._people()
        self._names()
        self._types()
        self._fields()
        self.later = []
        for table in TABLES:
            for row in self._rows(table):
                self._bring(table, row)
            if table.model is Document:
                self._documents_of_tasks()
        for one, name, model, number in self.later:
            if found := self.numbers.get(model, number):
                type(one)._base_manager.filter(pk=one.pk).update(**{name: found.pk})
        self._texts()
        self._members()
        return self.project, self.notes

    def _make_project(self):
        if Project.objects.filter(key=self.key).exists():
            raise Damaged(say("There is already a project with the key {key}.", key=self.key))
        given = self.data["project"]
        values = {
            name: value_of(Project._meta.get_field(name), given.get(name)) for name in PROJECT
        }
        if not values["works_on"] or set(values["works_on"]) - set("1234567"):
            raise Damaged(say("In it, the days on which the project works are wrong."))
        created = value_of(Project._meta.get_field("created_at"), given.get("created_at"))
        self.project = Project.objects.create(key=self.key, name=self.name, **values)
        Project.objects.filter(pk=self.project.pk).update(created_at=created)

    def _people(self):
        without = []
        for row in self.data["people"]:
            email = value_of(User._meta.get_field("known_email"), row["email"].strip().lower())
            name = value_of(User._meta.get_field("name"), row["name"]) or email
            kind = value_of(User._meta.get_field("kind"), row["kind"])
            ours = kind in (PersonKind.STAFF, PersonKind.NAME)
            kinds = [PersonKind.STAFF] if ours else [PersonKind.CLIENT, PersonKind.GUEST]
            found = User.objects.filter(email=email, kind__in=kinds).first()
            wanted = PersonKind.NAME if ours else PersonKind.GUEST
            found = found or User.objects.filter(known_email=email, kind=wanted).first()
            if not found:
                found = User.objects.create(
                    kind=wanted,
                    name=name,
                    email=f"{token_hex(8)}@name.invalid",
                    known_email=email,
                    password=make_password(None),
                    is_active=False,
                )
            if ours and not found.is_staff:
                without.append(found.name)
            self.numbers.put(User, row["pk"], found)
        if without:
            self.notes.append(
                say(
                    "Without an account here, so only as a name: {without}.",
                    without=listed(sorted(without)),
                )
            )

    def _names(self):
        teams = {team.name.casefold(): team for team in Team.objects.all()}
        for row in self.data["teams"]:
            if found := teams.get(row["name"].casefold()):
                self.numbers.put(Team, row["pk"], found)
            else:
                self.notes.append(
                    say(
                        "There is no team “{name}” here, so its tasks are nobody's.",
                        name=row["name"],
                    )
                )
        kinds = {kind.name.casefold(): kind for kind in WorkKind.objects.all()}
        for row in self.data["work_kinds"]:
            name = value_of(WorkKind._meta.get_field("name"), row["name"])
            found = kinds.get(name.casefold())
            if not found:  # what is entered here is still chosen from the kinds of this server
                found = kinds[name.casefold()] = WorkKind.objects.create(name=name, active=False)
            self.numbers.put(WorkKind, row["pk"], found)

    def _types(self):
        statuses = list(Status.objects.all())
        for row in self.data["statuses"]:
            closed, waiting = bool(row["closed"]), bool(row["waiting"])
            if row["pk"] <= Status.CANCELLED:
                found = next((one for one in statuses if one.pk == row["pk"]), None)
                if not found:
                    raise Damaged(say("In it, a status has a number that no status has."))
            else:
                found = find(statuses, row["name"])
                if not found or (found.closed, found.waiting) != (closed, waiting):
                    found = Status.objects.create(
                        name=_free(Status, row["name"], statuses),
                        german_name=_german_name(Status, row),
                        closed=closed,
                        waiting=waiting,
                        position=_behind(Status),
                    )
                    statuses.append(found)
                    self.notes.append(say("There is a new status here: “{found}”.", found=found))
            self.numbers.put(Status, row["pk"], found)
        types, in_use = list(TaskType.objects.all()), set()
        others = Project.objects.exclude(pk=self.project.pk)
        for row in self.data["types"]:
            found = find(types, row["name"])
            if not found:
                found = TaskType.objects.create(
                    name=value_of(TaskType._meta.get_field("name"), row["name"]),
                    german_name=_german_name(TaskType, row),
                    text=value_of(TaskType._meta.get_field("text"), row["text"]),
                    after_subtasks=self.numbers.get(Status, row["after_subtasks"]),
                    position=_behind(TaskType),
                )
                found.unused_in.set(others)  # nobody there has asked for it
                self.notes.append(say("There is a new type of tasks here: “{found}”.", found=found))
            self.numbers.put(TaskType, row["pk"], found)
            if row["in_use"]:
                in_use.add(found.pk)
        if in_use:
            self.project.unused_types.set(TaskType.objects.exclude(pk__in=in_use))

    def _fields(self):
        """One with the same name and kind is taken, but never one that shows to everybody what only
        managers have seen until now."""
        there = list(Field.objects.prefetch_related("types", "projects", "entries"))
        for row in self.data["fields"]:
            kind = value_of(Field._meta.get_field("kind"), row["kind"])
            parts = {
                name: self.numbers.get(Field, row[f"{name}_id"]) for name in ("first", "second")
            }
            same = [
                own
                for own in there
                if own.name.casefold() == row["name"].casefold()
                and own.kind == kind
                and (own.managers_only or not row["managers_only"])
                and (own.operation, own.first, own.second)
                == (row["operation"], parts["first"], parts["second"])
            ]
            types = [self.numbers.get(TaskType, pk) for pk in row["types"]]
            types = [one for one in types if one]
            if same:
                own = same[0]
                if own.projects.exists():
                    own.projects.add(self.project)
                if own.types.exists():
                    own.types.add(*(types or self.numbers.found.get(TaskType, {}).values()))
            else:
                if kind == Kind.CALCULATED and not all(parts.values()):
                    continue
                plain = (
                    "required", "in_list", "managers_only", "smallest", "largest", "longest",
                    "operation",
                )  # fmt: skip
                own = Field.objects.create(
                    name=_free(Field, row["name"], there),
                    german_name=_german_name(Field, row),
                    kind=kind,
                    **{name: value_of(Field._meta.get_field(name), row[name]) for name in plain},
                    **parts,
                )
                own.projects.set([self.project])
                own.types.set(types)
                there.append(own)
                self.notes.append(
                    say("There is a new field here: “{name}”, for this project.", name=own.name)
                )
            self.numbers.put(Field, row["pk"], own)
            self._entries(own, row["entries"], is_new=not same)
            if not same:
                own.from_start = self._raw(own, str(row["from_start"] or ""))
                own.save(update_fields=["from_start"])

    def _entries(self, own, rows, is_new):
        there = list(own.entries.all())
        for row in rows:
            found = find(there, row["name"])
            if not found:
                name = value_of(Entry._meta.get_field("name"), row["name"])
                # Elsewhere nobody can choose it: it is only there for the tasks that have it.
                active = is_new and bool(row["active"])
                found = own.entries.create(name=name, active=active)
                there.append(found)
            self.numbers.put(Entry, row["pk"], found)

    def _raw(self, own, raw):
        if own.kind != Kind.CHOICE or not raw:
            return raw
        entry = self.numbers.get(Entry, int(raw))
        return entry.raw if entry else ""

    # The tables

    def _bring(self, table, row):
        """Makes one row, if everything is there to which it belongs. It is written as it is: times,
        versions and sums stay what they were."""
        one, later = table.model(), []
        unpacked = self.unpacked.get((table.label, row["pk"]), {})
        if table.file and not unpacked:
            return
        for column in table.fields:
            if column.name in unpacked:
                setattr(one, column.attname, unpacked[column.name])
                continue
            if column.name not in row:
                raise Damaged(
                    say(
                        "In it, “{name}” is missing in {label}.",
                        name=column.name,
                        label=table.label,
                    )
                )
            value = row[column.name]
            if isinstance(column, ForeignKey):
                model = column.related_model
                if column.name in table.later:
                    later.append((column.name, model, value))
                    continue
                found = self.project if model is Project else self.numbers.get(model, value)
                if found is None and not column.null:
                    return
                setattr(one, column.attname, found and found.pk)
            else:
                setattr(one, column.attname, value_of(column, value))
        if not self._put_right(one, row):
            return
        one.save_base(raw=True, force_insert=True)
        self.numbers.put(table.model, row["pk"], one)
        self.later += [(one, *entry) for entry in later if entry[2] is not None]
        if unpacked.get("words"):
            Content.objects.create(version=one, text=unpacked["words"])

    def _put_right(self, one, row):
        """What isn't a relation, but has numbers in it all the same. Returns whether it is taken."""
        model = type(one)
        if name := BY_NUMBER.get(model):
            task = self.numbers.get(Task, row[name])
            setattr(one, name, task and task.pk)
            return bool(task)
        if model is Value:
            own = self.numbers.get(Field, row["field"])
            one.raw = self._raw(own, one.raw)
        if model is Watcher:
            return self.numbers.get(User, row["user"]).is_staff
        if model is Repeat:
            self.repeats = [*getattr(self, "repeats", []), one]
        if model is Task and one.assignee_id and one.team_id:
            raise Damaged(say("In it, a task belongs to a person and a team."))
        return True

    def _documents_of_tasks(self):
        for document, task in self.data["document_tasks"]:
            document = self.numbers.get(Document, document)
            if document and (task := self.numbers.get(Task, task)):
                document.tasks.add(task)

    # What can only be done when all new numbers are known

    def _texts(self):
        numbers = {
            model: {old: new.pk for old, new in self.numbers.found.get(model, {}).items()}
            for model in (Task, Document)
        }
        old_key = str(self.data["project"]["key"]).upper()
        texts = Texts(numbers[Task], numbers[Document], old_key, self.project.key)
        for model, names in WITH_LINKS.items():
            for one in self.numbers.found.get(model, {}).values():
                changed = {}
                for name in names:
                    before = getattr(one, name)
                    if (after := texts.of(before)) != before:
                        setattr(one, name, after)
                        changed[name] = after
                if changed:
                    model._base_manager.filter(pk=one.pk).update(**changed)
                if model is Page:
                    note_page(one)
                elif model is Task and "[[" in one.description:
                    note_task(one, created=True)
                elif model is Comment and "[[" in one.text:
                    note_comment(one, created=True)
        for one in self.numbers.found.get(Change, {}).values():
            if one.own_field_id or one.field not in ("description", "parent"):
                continue
            of = texts.of if one.field == "description" else self._parent_text
            new = {"old": of(one.old), "new": of(one.new)}
            if new != {"old": one.old, "new": one.new}:
                Change.objects.filter(pk=one.pk).update(**new)
        for one in getattr(self, "repeats", []):
            wanted = {
                str(numbers[Task][int(task)]): self._person_key(key)
                for task, key in one.wanted.items()
                if int(task) in numbers[Task]
            }
            one.wanted = {task: key for task, key in wanted.items() if key}
            one.save(update_fields=["wanted"])

    def _parent_text(self, text):
        """In the history: the number of the task above"""
        if not text.isdigit():
            return text
        task = self.numbers.get(Task, int(text))
        return str(task.pk) if task else say("{text} (on the other server)", text=text)

    def _person_key(self, key):
        key = str(key)
        model = Team if key.startswith("team-") else User
        found = self.numbers.get(model, int(key.removeprefix("team-")))
        return found and key[: len(key) - len(key.removeprefix("team-"))] + str(found.pk)

    def _members(self):
        roles = {}
        for row in self.data["members"]:
            person = self.numbers.get(User, row["user"])
            if person and person.is_ours and row["role"] in Role.values:
                roles[person.pk] = row["role"]
        for user, role in roles.items():
            Membership.objects.create(project=self.project, user_id=user, role=role)


def _behind(model):
    last = model.objects.aggregate(last=Max("position"))["last"]
    return 0 if last is None else last + 1


def _german_name(model, row):
    return value_of(model._meta.get_field("german_name"), row.get("german_name", ""))


def _free(model, name, there):
    """The name, or with a number behind it if something else is called like that"""
    name = value_of(model._meta.get_field("name"), name)
    taken, found, count = {one.name.casefold() for one in there}, name, 1
    while found.casefold() in taken:
        count += 1
        found = f"{name[:90]} ({count})"
    return found
