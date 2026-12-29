"""Telling people what has happened. Everything that makes a message comes through here, inside the
transaction of the change: so there is never one without the other.

A Teller is made for one action of one person. For each thing it touches, tell() is called once,
with all reasons that anybody has to hear of it."""

from collections import defaultdict
from datetime import timedelta

from django.utils import timezone

from documents.access import Shelf
from people.models import User
from projects.access import managers_of, people_who_see
from projects.models import Member
from workshop.says import say, word

from .models import COPIED, Message, Mute, Reason, StandIn, Wanted

TOGETHER = timedelta(minutes=10)
ORDER = list(Reason)


class Settings:
    """What everybody wants to hear of on a day"""

    def __init__(self, day):
        rows = Wanted.objects.values_list("user", "project", "reason", "wanted")
        self.wanted = {(user, project, reason): wanted for user, project, reason, wanted in rows}
        muted = Mute.objects.filter(until__gte=day).values_list("user", "project")
        self.muted = set(muted)

    def wants(self, user, project, reason):
        """All three as they are in the database; project can be None"""
        if reason != Reason.MENTIONED and (user, project) in self.muted:
            return False
        general = self.wanted.get((user, None, reason), True)
        return self.wanted.get((user, project, reason), general)


def tell_owner(user, line, keep=False):
    """About their own account. Nobody can switch that off. A client has no inbox, they see it on the
    page about their account. keep: it is about the page "Keep", for the administrator"""
    if user.is_staff:
        reason = Reason.KEEP if keep else Reason.ACCOUNT
        Message.objects.create(user=user, reason=reason, lines=[line], day=timezone.localdate())


class Teller:
    def __init__(self, actor=None, day=None):
        """actor: who does it, None for what only the time brings; day: if it isn't today"""
        self.actor, self.now = actor, timezone.now()
        self.day = day or timezone.localdate(self.now)
        self.people = User.objects.working().in_bulk()
        self.settings = Settings(self.day)
        away = StandIn.objects.filter(first__lte=self.day, last__gte=self.day)
        self.stand_ins = dict(away.values_list("user", "person"))
        self._seeing = {}
        # The messages into which further changes by this person can still come
        self._recent = {}
        if actor:
            recent = Message.objects.filter(
                actor=actor, is_change=True, begun_at__gte=self.now - TOGETHER
            )
            for one in recent.filter(read_at=None, later_day=None).order_by("pk"):
                self._recent[one.user_id, one.task_id] = one

    def sees(self, person, project, document=None):
        """Whether somebody can see it. All three: numbers of a person, and things"""
        if person not in self.people:
            return False
        if project and project.pk not in self._seeing:
            self._seeing[project.pk] = set(people_who_see(project).values_list("pk", flat=True))
        if project and person not in self._seeing[project.pk]:
            return False
        if document:
            shelf = Shelf(self.people[person], project)
            return shelf.documents().filter(pk=document.pk).exists()
        return True

    def tell(self, reasons, *, project=None, document=None, month=None, **more):
        """reasons: {number of a person: {Reason}}; more: other fields of the message. Returns the
        numbers of those who got one. A template is nobody's work, so nobody hears of it."""
        if project and project.is_template:
            return set()
        actor = self.actor and self.actor.pk
        own = {person: set(theirs) for person, theirs in reasons.items() if person != actor}
        copies = defaultdict(lambda: defaultdict(set))  # {person: {reason: {for whom}}}
        for person, theirs in own.items():
            stand_in = self.stand_ins.get(person)
            for reason in theirs & COPIED:
                if stand_in and stand_in != actor:
                    copies[stand_in][reason].add(person)
        told = set()
        for person in own.keys() | copies.keys():
            if not self.sees(person, project, document):
                continue
            if month and not _judges(self.people[person], month):
                continue
            mine, theirs = own.get(person, set()), copies.get(person, {})
            wanted = [
                reason
                for reason in ORDER
                if (reason in mine or reason in theirs)
                and self.settings.wants(person, project and project.pk, reason)
            ]
            if not wanted:
                continue
            values = {
                "reason": wanted[0],
                "own": wanted[0] in mine,
                "instead_of": sorted(set().union(*(theirs.get(one, ()) for one in wanted))),
            }
            about = {"project": project, "document": document, "month": month}
            self._write(person, values | about | more)
            told.add(person)
        return told

    def _write(self, person, values):
        task, is_change = values.get("task"), values.get("is_change", False)
        earlier = self._recent.get((person, task.pk)) if task and is_change else None
        if earlier:
            _put_together(earlier, values)
            earlier.at = self.now
            earlier.save()
            return
        message = Message.objects.create(
            user_id=person,
            actor=self.actor,
            day=self.day,
            at=self.now,
            begun_at=self.now,
            **values,
        )
        if task and is_change:
            self._recent[person, task.pk] = message


def _put_together(message, values):
    """Several changes to a task by the same person become one message."""
    new = values.get("changes", [])
    taken_away = (
        message.reason == Reason.GIVEN
        and values["reason"] != Reason.GIVEN
        and any(field == "assignee" for field, _, _ in new)
    )
    if taken_away or ORDER.index(values["reason"]) <= ORDER.index(message.reason):
        message.reason, message.own = values["reason"], values["own"]
    message.instead_of = sorted({*message.instead_of, *values["instead_of"]})
    changes = {field: [field, old, now] for field, old, now in message.changes}
    for field, old, now in new:
        changes[field] = [field, changes[field][1] if field in changes else old, now]
    message.changes = list(changes.values())
    message.comments = message.comments + values.get("comments", [])
    message.lines = list(dict.fromkeys(message.lines + values.get("lines", [])))


def _judges(person, month):
    from hours.months import only_judged_by  # it uses tasks.services, and that uses this

    return bool(only_judged_by(person, [month]))


# What waits for somebody, and new members


def tell_waiting(actor, people, line, **about):
    """people: their numbers"""
    Teller(actor).tell({person: {Reason.WAITING} for person in people}, lines=[line], **about)


def tell_document(actor, document, version):
    """It is handed in, and waits for those who can release it: not for who has uploaded it."""
    people = managers_of(document.project).exclude(pk=version.uploaded_by_id)
    tell_waiting(
        actor,
        people.values_list("pk", flat=True),
        say("Version {number} is handed in. Please check it.", number=version.number),
        project=document.project,
        document=document,
    )


def tell_member(actor, membership):
    Teller(actor).tell(
        {membership.user_id: {Reason.NEW_PROJECT}},
        project=membership.project,
        lines=[say("You are a {role} here now.", role=word(membership.role))],
    )


class NewMembers:
    """Made before a team gets a role in projects or other people. Afterwards tell() finds those
    who are only now a member of one of the projects."""

    def __init__(self, actor, projects):
        self.actor, self.projects = actor, projects
        self.before = set(self._members().values_list("pk", flat=True))

    def _members(self):
        return Member.objects.filter(project__in=self.projects)

    def tell(self):
        for member in self._members().exclude(pk__in=self.before).select_related("project"):
            tell_member(self.actor, member)
