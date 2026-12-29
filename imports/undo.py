"""Takes an import back: its new tasks are gone as if they had never been there, and the others are as
they were before. Only as long as nobody has done anything with them since: their work would be lost."""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.utils import timezone

from custom.models import Field, Status, TaskType
from inbox.models import Reason
from inbox.tell import Teller
from people.models import Team, User
from tasks.models import Stretch, Task, Trace
from tasks.services import Refused, _new_parents, _set_values, _settle, _write
from workshop.says import later, say

from .models import Import
from .snapshot import _in_parts

MANY = 5  # more reasons than this are only counted
# What a task has from the import itself, or what is nobody's work
HARMLESS = {
    "tasks.Change", "tasks.Stay", "tasks.Planning", "tasks.Value", "tasks.Watcher", "wiki.Link",
    "inbox.Message",
}  # fmt: skip
NAMES = {
    "tasks.Comment": later("a comment"),
    "tasks.Attachment": later("a file"),
    "tasks.CheckPoint": later("a checklist"),
    "tasks.Relation": later("a dependency"),
    "tasks.Task": later("another subtask"),
    "hours.Entry": "hours",
    "hours.EntryChange": "hours",
    "hours.Clock": later("a running clock"),
    "money.Cost": "costs",
    "approvals.Approval": later("an approval"),
    "things.Reservation": later("a reservation"),
    "skills.NeededSkill": later("a needed skill"),
    "documents.Document_tasks": later("a document"),
}


def undo(done, user):
    """Call it inside a transaction."""
    if not done.done_at or done.undone_at:
        raise Refused((None, say("This import is undone already.")))
    made = {int(pk): version for pk, version in done.before["made"].items()}
    touched = {int(pk): entry for pk, entry in done.before["touched"].items()}
    tasks = _read([*made, *touched])
    reasons = _changed(tasks, made | {pk: one["version"] for pk, one in touched.items()})
    reasons += _used(made, touched)
    if reasons:
        more = (
            [say("And {reasons} more.", reasons=len(reasons) - MANY)] if len(reasons) > MANY else []
        )
        raise Refused(
            (
                None,
                say("The import can't be undone any more, because something was changed since:"),
            ),
            *((None, reason) for reason in reasons[:MANY] + more),
        )
    given = defaultdict(int)
    for pk in made:
        if tasks[pk].assignee_id:
            given[tasks[pk].assignee_id] += 1
    parents = {tasks[pk].parent_id for pk in made}
    values = {pk: _values(one["old"], tasks) for pk, one in touched.items()}
    _free_references(done.project, values, made)
    fields = Field.objects.prefetch_related("entries").in_bulk()
    versions = {}
    for pk, one in touched.items():
        own = {fields[int(name)]: raw for name, raw in one["own"].items() if int(name) in fields}
        _set_values(tasks[pk], user, values[pk], own)
        versions[pk] = one["was"]
    for part in _in_parts(made):
        Task.objects.filter(pk__in=part).update(parent=None)
        Trace.objects.filter(number__in=part).delete()
    for part in _in_parts(made):
        Task.objects.filter(pk__in=part).delete()
    net = _settle(user)
    for pk in parents - set(made) - {None}:
        _new_parents(net, None, pk)
    _write(net, user)
    _pass_on(done, versions)
    done.undone_at, done.undone_by, done.before = timezone.now(), user, {}
    done.save(update_fields=["undone_at", "undone_by", "before"])
    teller = Teller(user)
    for person, count in given.items():
        what = (
            say("The task that you got")
            if count == 1
            else say("The {count} tasks that you got", count=count)
        )
        teller.tell(
            {person: {Reason.GIVEN}},
            project=done.project,
            lines=[
                say(
                    f"{{what}} from the file {{name}} {'is' if count == 1 else 'are'} gone again.",
                    what=what,
                    name=done.name,
                )
            ],
        )
    return len(made), len(touched)


def _read(numbers):
    found = {}
    for part in _in_parts(numbers):
        found |= Task.objects.select_related(
            "project", "type", "status", "assignee", "team", "stretch", "milestone"
        ).in_bulk(part)
    return found


def _changed(tasks, versions):
    reasons = []
    for pk, version in sorted(versions.items()):
        task = tasks.get(pk)
        if not task:
            reasons.append(say("Task {number} was deleted.", number=pk))
        elif task.version != version:
            change = task.changes.select_related("user").first()
            who = (
                say(" by {who} on {at}", who=change.who, at=timezone.localdate(change.at))
                if change
                else ""
            )
            reasons.append(
                say(
                    "Task {number} “{title}” was changed{who}.",
                    number=pk,
                    title=task.title,
                    who=who,
                )
            )
    return reasons


def _used(made, touched):
    """What belongs to one of the new tasks by now. It asks everything that can belong to a task, so
    also what is added to them later."""
    found = {}
    for relation in Task._meta.get_fields(include_hidden=True):
        if not relation.auto_created or relation.concrete:
            continue
        model = relation.related_model
        if relation.many_to_many or model._meta.label in HARMLESS:
            continue
        name = relation.field.name
        for part in _in_parts(made):
            rows = model._base_manager.filter(**{f"{name}__in": part})
            for pk, number in rows.values_list("pk", relation.field.attname):
                if model is not Task or not (pk in made or pk in touched):
                    what = NAMES.get(model._meta.label, "something that belongs to it")
                    found.setdefault(
                        (number, what),
                        say("Task {number} has {what} by now.", number=number, what=what),
                    )
    return [found[key] for key in sorted(found)]


def _values(old, tasks):
    """What is kept in the snapshot, as _set_values wants it"""
    values = dict(old)
    for name in ("start", "due"):
        if values.get(name):
            values[name] = date.fromisoformat(values[name])
    if values.get("estimate") is not None:
        values["estimate"] = Decimal(values["estimate"])
    for name, model in (
        ("type", TaskType), ("status", Status), ("parent", Task), ("stretch", Stretch)
    ):  # fmt: skip
        if f"{name}_id" in values:
            number = values.pop(f"{name}_id")
            values[name] = number and (
                (name == "parent" and tasks.get(number)) or model.objects.filter(pk=number).first()
            )
            if number and not values[name]:
                raise Refused(
                    (None, say("The import can't be undone: a former {name} is gone.", name=name))
                )
    if "assignee_id" in values or "team_id" in values:
        person, team = values.pop("assignee_id", None), values.pop("team_id", None)
        values["assignee"] = (person and User.objects.filter(pk=person).first()) or (
            team and Team.objects.filter(pk=team).first()
        )
    return values


def _free_references(project, values, made):
    """Two tasks can have exchanged theirs, so at first nobody has them."""
    wanted = {one["reference"]: pk for pk, one in values.items() if one.get("reference")}
    changed = [pk for pk, one in values.items() if "reference" in one]
    for part in _in_parts(wanted):
        for task in Task.objects.filter(project=project, reference__in=part):
            if task.pk not in made and task.pk not in changed:
                raise Refused(
                    (
                        None,
                        say(
                            "The import can't be undone: task {number} has “{reference}” now.",
                            number=task.pk,
                            reference=task.reference,
                        ),
                    )
                )
    for part in _in_parts([*changed, *(made if wanted else ())]):
        Task.objects.filter(pk__in=part).update(reference="")


def _pass_on(done, versions):
    """The tasks are as they were before this import, only with a higher version. So an earlier import
    that has changed them, too, can still be undone after this one."""
    others = Import.objects.filter(project=done.project, undone_at=None).exclude(done_at=None)
    now = {}
    for part in _in_parts(versions):
        now |= dict(Task.objects.filter(pk__in=part).values_list("pk", "version"))
    for other in others.exclude(pk=done.pk):
        found = False
        for pk, was in versions.items():
            made, touched = other.before["made"], other.before["touched"]
            if made.get(str(pk)) == was:
                made[str(pk)] = now[pk]
                found = True
            if touched.get(str(pk), {}).get("version") == was:
                touched[str(pk)]["version"] = now[pk]
                found = True
        if found:
            other.save(update_fields=["before"])
