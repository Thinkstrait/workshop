"""Deleting an account. The row of the person stays, because hours, invoices and histories point to it;
but nothing in it, and nothing anywhere else, says who it was: it is "former member" with its number."""

from django.db import connection
from django.utils import timezone

from absences.models import Absence
from api.models import Key
from approvals.models import Result
from approvals.services import go_on_without
from clients.models import Access, Door, Invitation
from custom.models import Step
from dashboards.models import Dashboard
from documents.models import Document
from hooks.models import Hook
from hours.models import Clock, Entry, Month, SheetRow
from inbox.models import Message, Mute, StandIn, Wanted
from meetings.models import Participant
from notices.models import Seen
from people.models import Kind, PasswordLink, SignIn, SpareCode, User
from projects.models import Member, Membership, Project, Role
from protocol.book import note
from protocol.models import Kind as Entered
from screens.models import Screen
from skills.models import PersonSkill
from tables.models import SavedTable
from tasks.models import SavedView, Task, Watcher
from tasks.services import Refused, release
from workshop.says import listed, month_text, say

from .scrub import Scrubber


def new_name(person):
    return f"former member {person.pk}"


def reasons_against(person):
    """Why the account can't be deleted now"""
    if person.is_admin:
        return [say("The account of the administrator can't be deleted.")]
    reasons = []
    if projects := _only_managed_by(person):
        keys = listed([project.key for project in projects])
        reasons.append(
            say(
                "{name} is the only manager of an open project: {keys}. Make somebody else a manager there first, or put it into the archive.",
                name=person.name,
                keys=keys,
            )
        )
    if months := _not_approved(person):
        names = listed([month_text(first) for first in months])
        reasons.append(
            say(
                "There are hours of {name} that haven't been approved: {names}. They have to be approved or deleted first.",
                name=person.name,
                names=names,
            )
        )
    if Clock.objects.filter(user=person).exists():
        reasons.append(say("The clock of {name} is running. Stop it first.", name=person.name))
    return reasons


def _only_managed_by(person):
    managers = Member.objects.filter(role=Role.MANAGER)
    others = managers.filter(user__in=User.objects.working()).exclude(user=person)
    open_ones = Project.objects.filter(archived_at=None, is_template=False)
    return open_ones.filter(pk__in=managers.filter(user=person).values("project")).exclude(
        pk__in=others.values("project")
    )


def _not_approved(person):
    """The first days of the months"""
    approved = Month.objects.filter(user=person, approved_at__isnull=False)
    done = set(approved.values_list("first", flat=True))
    worked = Entry.objects.filter(user=person).dates("day", "month")
    return [first for first in worked if first not in done]


def delete(person, actor):
    """Raises Refused. Call it inside a transaction, and clean_up() after it."""
    if reasons := reasons_against(person):
        raise Refused(*((None, reason) for reason in reasons))
    for task in Task.objects.filter(assignee=person, status__closed=False).select_related(
        "project"
    ):
        release(task, actor)
    for vote in person.votes.filter(answer="", approval__result=Result.OPEN).select_related(
        "approval"
    ):
        go_on_without(vote)
    _pass_on(person)
    _delete_what_is_theirs(person)
    Scrubber([person], new_name).everywhere()
    note(Entered.RIGHTS, actor, say("Deleted the account of {person}", person=person))
    person.name, person.email = new_name(person), f"former-{person.pk}@former.invalid"
    person.known_email = person.language = person.second_step = ""
    # Like somebody who has never had an account, see people.models.Kind
    person.kind = Kind.NAME if person.is_staff else Kind.GUEST
    person.set_unusable_password()
    person.is_active, person.left_at = False, timezone.now()
    person.session_round += 1
    person.last_login = person.calendar_secret = person.locked_until = None
    person.save()


def _pass_on(person):
    """What others need goes to somebody else."""
    admin = User.objects.get(is_admin=True)
    for team in person.leads.all():
        others = team.people.filter(is_active=True).exclude(pk=person.pk)
        team.lead = others.first() or admin
        team.save(update_fields=["lead"])
        team.people.add(team.lead)
    person.teams.clear()
    SavedView.objects.filter(owner=person, shared=True).update(owner=admin)
    Door.objects.filter(report_to=person).update(report_to=None)
    Step.objects.filter(give_person=person).update(give=Step.Give.NOBODY, give_person=None)
    Document.objects.filter(reserved_by=person).update(reserved_by=None, reserved_at=None)
    for table in SavedTable.objects.filter(send_to=person):
        table.send_to.remove(person)


def _delete_what_is_theirs(person):
    for model in (
        Absence, Dashboard, Message, Mute, PasswordLink, PersonSkill, Seen, SheetRow, SpareCode,
        Wanted, Watcher, Membership, Access,
    ):  # fmt: skip
        model.objects.filter(user=person).delete()
    for model in (Hook, Key, SavedTable, SavedView, Screen):
        model.objects.filter(owner=person).delete()
    Invitation.objects.filter(made_by=person).delete()
    for name in ("user", "person"):
        StandIn.objects.filter(**{name: person}).delete()
    Participant.objects.filter(
        user=person, meeting__day__gte=timezone.localdate(), meeting__closed_at=None
    ).delete()
    SignIn.end(person.sign_ins.all())


def clean_up():
    """Outside of the transaction: what was deleted is also gone from the file next to the database.
    In the database itself everything that is deleted is overwritten at once, see settings."""
    if not connection.in_atomic_block:
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA wal_checkpoint(TRUNCATE)")
