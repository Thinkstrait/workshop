"""Rights, settings and rates: whatever is changed about them comes into the protocol, wherever the
change is made. So nobody can forget it who writes a new page. (Queries that go past save() and
delete(), like update(), aren't noticed: don't use them for these.)"""

from django.db.models.signals import m2m_changed, post_delete, post_save, pre_save

from answers.models import AnswerTime
from api.models import Key
from clients.models import Access, Door
from custom.models import Entry as FieldEntry
from custom.models import Field, Fixed, Status, Step, TaskType
from documents.models import Limits
from hooks.models import Hook
from hours.models import WeekHours, WorkKind
from money.models import Rate
from people.models import Team, User
from projects.models import Holiday, Membership, Project, TeamRole
from screens.models import Screen
from skills.models import Skill
from workshop.amounts import shortest
from workshop.says import later, listed, say, word

from .book import acting, note
from .models import Kind

NEW, CHANGED, GONE = "new", "changed", "gone"
PROJECT_FIELDS = [
    "key", "name", "description", "public", "parent_id", "works_on", "surcharge", "tax", "client_address",
    "is_template", "archived_at",
]  # fmt: skip


def person(pk):
    """Only the number is written down, so nobody has to be looked for."""
    return User(pk=pk)


def key_of(pk):
    return Project.objects.filter(pk=pk).values_list("key", flat=True).first() or "–"


# What is said about each: functions that get the row, what happened to it and the row before that


def membership(one, what, old):
    values = {
        "person": person(one.user_id),
        "project": key_of(one.project_id),
        "role": one.get_role_display(),
    }
    if what == GONE:
        return say("{person} is no longer {role} in {project}", **values)
    if old:
        return say(
            "{person} is now {role} in {project}, before that {old}",
            old=old.get_role_display(),
            **values,
        )
    return say("{person} is now {role} in {project}", **values)


def team_role(one, what, old):
    values = {
        "team": Team(pk=one.team_id),
        "project": key_of(one.project_id),
        "role": one.get_role_display(),
    }
    if what == GONE:
        return say("The team {team} is no longer {role} in {project}", **values)
    return say("The team {team} is now {role} in {project}", **values)


def team(one, what, old):
    values = {"team": one, "lead": person(one.lead_id)}
    if what == GONE:
        return say("Deleted the team {team}", **values)
    if what == NEW:
        return say("Made the team {team}, led by {lead}", **values)
    return say("Changed the team {team}, led by {lead}", **values)


def key(one, what, old):
    values = {"start": one.start, "person": person(one.owner_id)}
    if what == GONE:
        return say("Withdrew the key {start}… of {person}", **values)
    if one.may_write:
        return say("The key {start}… of {person} can read and write", **values)
    return say("The key {start}… of {person} can read", **values)


def access(one, what, old):
    values = {"person": person(one.user_id), "project": key_of(one.project_id)}
    if what == GONE:
        return say("The client {person} can no longer see {project}", **values)
    if what == NEW:
        return say("Invited the client {person} to {project}", **values)


def door(one, what, old):
    shown = [
        word
        for word, is_shown in (
            (say("milestones"), one.show_milestones),
            (say("documents"), one.show_documents),
            (say("invoices"), one.show_invoices),
            (say("tasks"), one.show_tasks),
            (say("the public form"), one.public_form),
        )
        if is_shown
    ]
    if what != GONE:
        return say(
            "Open for clients in {project}: {shown}",
            project=key_of(one.project_id),
            shown=listed(shown) if shown else say("nothing"),
        )


def screen(one, what, old):
    if what == NEW:
        return say(
            "Made screen {number}, which everybody can see who has its address", number=one.pk
        )
    if what == GONE:
        return say(
            "Withdrew screen {number} of {person}", number=one.pk, person=person(one.owner_id)
        )


def hook(one, what, old):
    values = {
        "number": one.pk,
        "project": key_of(one.project_id) if one.project_id else say("all projects"),
    }
    if what == NEW:
        return say("Made hook {number} for {project}", **values)
    if what == GONE:
        return say("Removed hook {number} for {project}", **values)
    if one.is_on:
        return say("Changed hook {number} for {project}; it is on", **values)
    return say("Changed hook {number} for {project}; it is off", **values)


def rate(one, what, old):
    values = {
        "person": person(one.user_id),
        "project": key_of(one.project_id) if one.project_id else say("all projects"),
        "day": one.valid_from,
        "amount": one.text,
    }
    if what == GONE:
        return say("Removed the rate of {person} for {project} from {day} on: {amount}", **values)
    if old:
        return say(
            "The rate of {person} for {project} from {day} on is {amount}, before that {old}",
            old=old.text,
            **values,
        )
    return say("The rate of {person} for {project} from {day} on is {amount}", **values)


def week_hours(one, what, old):
    values = {"person": person(one.user_id), "day": one.valid_from, "time": one.time}
    if what == GONE:
        return say("Removed the hours a week of {person} from {day} on: {time}", **values)
    return say("{person} works {time} hours a week from {day} on", **values)


def limits(one, what, old):
    return say(
        "Files can have {file} MB, and all of a project {project} MB",
        file=shortest(one.file),
        project=shortest(one.project),
    )


def answer_time(one, what, old):
    never = say("nothing")
    return say(
        "Hours for the priority {priority}: first answer {first}, solution {solution}",
        priority=one.get_priority_display(),
        first=never if one.first_answer is None else one.first_answer,
        solution=never if one.solution is None else one.solution,
    )


def project(one, what, old):
    if what == NEW:
        return say("Made the project {key}", key=one.key)
    if what == GONE:
        return say("Deleted the project {key}", key=one.key)
    if one.archived_at and not old.archived_at:
        return say("Put the project {key} in the archive", key=one.key)
    if old.archived_at and not one.archived_at:
        return say("Brought the project {key} back from the archive", key=one.key)
    if one.public != old.public:
        if one.public:
            return say("Everybody can read the project {key} now", key=one.key)
        return say("Only members can read the project {key} now", key=one.key)
    return say("Changed the settings of the project {key}", key=one.key)


def thing(kind, name=lambda one: one):
    """For everything that has a name and nothing else to say about it"""

    def about(one, what, old):
        values = {"kind": kind, "name": name(one)}
        if what == NEW:
            return say("{kind} “{name}”: new", **values)
        if what == GONE:
            return say("{kind} “{name}”: removed", **values)
        return say("{kind} “{name}”: changed", **values)

    return about


WATCHED = {
    Membership: (Kind.RIGHTS, membership),
    TeamRole: (Kind.RIGHTS, team_role),
    Team: (Kind.RIGHTS, team),
    Key: (Kind.RIGHTS, key),
    Access: (Kind.RIGHTS, access),
    Door: (Kind.RIGHTS, door),
    Screen: (Kind.RIGHTS, screen),
    Hook: (Kind.SETTINGS, hook),
    Rate: (Kind.RATES, rate),
    WeekHours: (Kind.SETTINGS, week_hours),
    Limits: (Kind.SETTINGS, limits),
    AnswerTime: (Kind.SETTINGS, answer_time),
    Project: (Kind.SETTINGS, project),
    TaskType: (Kind.SETTINGS, thing(later("Type"))),
    Status: (Kind.SETTINGS, thing(later("Status"))),
    Field: (Kind.SETTINGS, thing(later("Field"))),
    FieldEntry: (Kind.SETTINGS, thing(later("Entry"))),
    Step: (
        Kind.SETTINGS,
        thing(later("Step"), lambda one: say("{old} to {new}", old=one.old, new=one.new)),
    ),
    Fixed: (Kind.SETTINGS, thing(later("Fixed field"), lambda one: one.own or word(one.builtin))),
    Holiday: (Kind.SETTINGS, thing(later("Holiday"), lambda one: one.day)),
    Skill: (Kind.SETTINGS, thing(later("Skill"), lambda one: one.name)),
    WorkKind: (Kind.SETTINGS, thing(later("Kind of work"), lambda one: one.name)),
}


def _values(model, one):
    names = PROJECT_FIELDS if model is Project else [f.attname for f in model._meta.concrete_fields]
    return [getattr(one, name) for name in names]


def before(sender, instance, raw=False, **more):
    instance._before = None if raw else sender._base_manager.filter(pk=instance.pk).first()


def saved(sender, instance, created, raw=False, **more):
    old = getattr(instance, "_before", None)
    if (
        raw
        or old
        and _values(sender, old) == _values(sender, sender._base_manager.get(pk=instance.pk))
    ):
        return
    _tell(sender, instance, NEW if created else CHANGED, old)


def deleted(sender, instance, **more):
    _tell(sender, instance, GONE, instance)


def _tell(model, instance, what, old):
    kind, about = WATCHED[model]
    if text := about(instance, what, old):
        note(kind, acting.get(), text)


def in_team(sender, instance, action, pk_set, reverse, **more):
    if action not in ("post_add", "post_remove") or reverse:
        return
    for pk in sorted(pk_set):
        values = {"person": person(pk), "team": instance}
        if action == "post_add":
            note(
                Kind.RIGHTS, acting.get(), say("{person} belongs to the team {team} now", **values)
            )
        else:
            note(
                Kind.RIGHTS,
                acting.get(),
                say("{person} no longer belongs to the team {team}", **values),
            )


def watch():
    for model in WATCHED:
        pre_save.connect(before, sender=model, dispatch_uid=f"protocol {model.__name__} 1")
        post_save.connect(saved, sender=model, dispatch_uid=f"protocol {model.__name__} 2")
        post_delete.connect(deleted, sender=model, dispatch_uid=f"protocol {model.__name__} 3")
    m2m_changed.connect(in_team, sender=Team.people.through, dispatch_uid="protocol teams")
