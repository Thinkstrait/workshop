"""The only way to change what belongs to the door for clients: inviting, reporting, answering,
accepting. Call everything inside a transaction. Refused is the one of tasks.services."""

import ipaddress
from datetime import timedelta
from secrets import token_urlsafe

from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.utils import timezone

from custom.models import TaskType, all_fields
from inbox.models import Reason
from inbox.tell import Teller, tell_waiting
from people.models import Kind, User
from projects.access import ARCHIVED, managed_projects, managers_of, workers_of
from projects.models import LISTED, Project
from tasks.models import Attachment, Milestone, Task
from tasks.services import Refused, create_task, not_accepted, open_milestone, write_history
from tasks.services import add_comment as write_comment
from workshop.says import say

from .access import Room, goes_out
from .models import DAYS_TO_REACT, Acceptance, Access, Door, Invitation, Knock, Report

LINK_WORKS = timedelta(days=7)
MOST_PHOTOS = 5
HOUR = timedelta(hours=1)
MOST_PER_HOUR = 5

State = Acceptance.State


# Inviting


def invite(project, manager, name, email):
    """Returns the invitation. Somebody who has been here before sees the project at once: the link
    only leads them to it, and asks for the password that they have."""
    client = User.objects.filter(email=email).first()
    if client and not client.is_client:
        raise Refused(
            ("email", say("{name} has this e-mail address, and isn't a client.", name=client.name))
        )
    if client and client.locked:
        raise Refused(("email", say("The account of {name} is locked.", name=client.name)))
    if client is None:
        client = User(name=name, email=email, kind=Kind.CLIENT)
        client.set_unusable_password()
        client.save()
    here = timezone.now() if client.has_usable_password() else None
    access, _ = Access.objects.get_or_create(project=project, user=client, defaults={"since": here})
    Invitation.objects.filter(access=access).delete()  # an older link doesn't work any more
    return Invitation.objects.create(
        access=access,
        secret=token_urlsafe(32),
        made_by=manager,
        until=timezone.now() + LINK_WORKS,
    )


def enter(invitation, password_hash=None):
    """The link was used, so it is used up. password_hash: what a new client has chosen.

    Whoever has the link chooses the password, also the manager who has made it. So it opens only
    what that manager could show anyway; for other projects the client needs their own link."""
    client = invitation.access.user
    if password_hash:
        client.password = password_hash
        client.save(update_fields=["password"])
    managed = managed_projects(invitation.made_by).values("pk")
    waiting = client.access.filter(since=None)
    opened = waiting.filter(Q(pk=invitation.access_id) | Q(project__in=managed))
    Invitation.objects.filter(access__in=opened).exclude(pk=invitation.pk).delete()
    opened.update(since=timezone.now())
    invitation.delete()
    return client


def remove_access(access):
    client = access.user
    access.delete()
    if not client.has_usable_password() and not client.access.exists():
        if not client.votes.exists():
            client.delete()  # was never here, so nothing belongs to them


def save_door(project, values):
    door = Door.of(project)
    for name, value in values.items():
        setattr(door, name, value)
    if door.public_form and not door.form_secret:
        door.form_secret = token_urlsafe(24)
    door.save()
    return door


# Reporting


def make_report(project, user, values, files, secret=None):
    """values: title, text, photo (a list), urgent; files: see workshop.uploads"""
    door = Door.of(project)
    types = TaskType.objects.exclude(unused_in=project)
    kind = types.filter(pk=door.report_type_id).first() or types.first()
    person = workers_of(project).filter(pk=door.report_to_id).first()
    own = {
        field: field.from_start
        for field in all_fields()
        if field.from_start and not field.calculated and field.applies(kind.pk, project.pk)
    }
    entries = {
        "title": values["title"],
        "description": values["text"],
        "type": kind,
        "priority": values["urgent"],
        "assignee": person,
    }
    task, _ = create_task(user, project, entries, own)
    report = Report.objects.create(
        task=task,
        project=project,
        user=user,
        secret=secret,
        title=values["title"],
        text=values["text"],
        at=task.created_at,
    )
    for photo in values["photo"]:
        one = Attachment(task=task, name=photo.name, size=photo.size, added_by=user, file=photo)
        files.append(one.file)
        one.save()
    if not person:
        _tell_managers(user, task, say("A client has reported this, and nobody has it yet."))
    return report


def guest_report(door, name, address, values, files):
    """From somebody without an account, who gets a secret link instead."""
    now = timezone.now()
    Knock.objects.filter(at__lte=now - HOUR).delete()
    if Knock.objects.filter(address=address).count() >= MOST_PER_HOUR:
        raise Refused(
            (
                None,
                say(
                    "There were {MOST_PER_HOUR} reports from this address within an hour. That's as many as are possible; please try again later.",
                    MOST_PER_HOUR=MOST_PER_HOUR,
                ),
            )
        )
    Knock.objects.create(address=address, at=now)
    secret = token_urlsafe(32)
    guest = User(
        name=name, email=f"{token_urlsafe(12)}@guest.invalid", kind=Kind.GUEST, is_active=False
    )
    guest.set_unusable_password()
    guest.save()
    return make_report(door.project, guest, values, files, secret)


def network_of(address):
    """Whoever has an address of the new kind has a whole network of them, so that counts as one."""
    try:
        found = ipaddress.ip_address(address)
    except ValueError:
        return address[:64]
    if found.version == 6 and found.ipv4_mapped:
        found = found.ipv4_mapped
    if found.version == 6 and not found.is_loopback:
        return str(ipaddress.ip_network((found, 64), strict=False))
    return str(found)


def _tell_managers(actor, task, line):
    people = managers_of(task.project).values_list("pk", flat=True)
    tell_waiting(actor, people, line, project=task.project, task=task)


def answer(report, text):
    """The client writes. Everybody sees it."""
    if report.project.archived or report.task.project.archived:
        raise PermissionDenied(ARCHIVED)
    write_comment(report.task, report.user, text, for_client=True)
    if not report.task.watchers.exists():
        _tell_managers(report.user, report.task, say("The client has answered."))


# Accepting


def present(room, *, task=None, milestone=None):
    """The acceptance of something that is finished and that this client sees, a new one if there is
    none yet. Refused if it is open again by now."""
    seen = room.finished_tasks() if task else room.finished_milestones()
    thing = task or milestone
    if not seen.filter(pk=thing.pk).exists():
        raise Refused((None, say("“{thing}” isn't finished any more.", thing=name_of(thing))))
    about = {"task": task, "milestone": milestone}
    one, _ = Acceptance.objects.get_or_create(
        current=True, **about, defaults={"project": thing.project, "since": timezone.now()}
    )
    return one


def name_of(thing):
    """As a client reads it"""
    if isinstance(thing, Milestone):
        return thing.name
    report = getattr(thing, "client_report", None)
    return report.title if report else thing.title


def accept(one, client):
    if one.accepted:
        return
    one.state, one.at, one.user = State.ACCEPTED, timezone.now(), client
    one.save()
    _note(one, client)


def _note(one, client):
    """In the history of the task, and for those who watch it; for a milestone the managers"""
    teller = Teller(client)
    if one.task:
        write_history(one.task, client, "accepted", "", one.text)
        watchers = one.task.watchers.values_list("user", flat=True)
        teller.tell(
            {person: {Reason.WATCHED} for person in watchers},
            project=one.task.project, task=one.task, lines=[f"{one.text}."],
        )  # fmt: skip
    else:
        _tell_about_milestone(teller, one, f"{one.text}.")


def _tell_about_milestone(teller, one, text):
    people = managers_of(one.milestone.project).values_list("pk", flat=True)
    teller.tell(
        {person: {Reason.WATCHED} for person in people},
        project=one.milestone.project,
        lines=[say("Milestone “{milestone}”: {text}", milestone=one.milestone, text=text)],
    )


def refuse(one, client, wrong):
    """It is open again. On a milestone nobody can comment, so it keeps what is wrong itself."""
    if one.accepted:
        raise Refused((None, say("This is accepted already.")))
    if not wrong:
        raise Refused(("wrong", say("Write what is wrong, so that we can put it right.")))
    one.state, one.at, one.user, one.wrong = State.REFUSED, timezone.now(), client, wrong
    one.save()
    if one.task:
        task = Task.objects.select_related("project", "status", "stretch", "milestone").get(
            pk=one.task_id
        )
        write_history(task, client, "accepted", "", say("Not accepted: {wrong}", wrong=wrong))
        not_accepted(task, client, wrong)
        if not task.watchers.exists():
            _tell_managers(client, task, say("The client hasn't accepted this."))
    else:
        open_milestone(one.milestone)
        _tell_about_milestone(Teller(client), one, say("not accepted. {wrong}", wrong=wrong))


def rate(one, client, stars, text):
    if not one.accepted:
        raise Refused((None, say("Please accept it first.")))
    if one.stars:
        raise Refused((None, say("There are stars for this already.")))
    one.stars, one.stars_text, one.rated_by = stars, text, client
    one.save()


def accept_by_time(day):
    """Part of the daily work: what clients could see as finished for 14 days without anybody
    reacting counts as accepted. What they can see only since something was opened for them begins to
    wait today. Returns how many."""
    count, now = 0, timezone.now()
    for project in Project.objects.filter(LISTED, access__since__isnull=False).distinct():
        room = Room(project)
        for name, things in (
            ("task", room.finished_tasks()),
            ("milestone", room.finished_milestones()),
        ):
            things = things.in_bulk()
            rows = Acceptance.objects.filter(current=True, **{f"{name}__in": things})
            rows = {getattr(row, f"{name}_id"): row for row in rows}
            for pk, thing in things.items():
                one = rows.get(pk) or Acceptance.objects.create(
                    project=thing.project, since=now, **{name: thing}
                )
                if one.state != State.WAITING:
                    continue
                if timezone.localdate(one.since) + timedelta(days=DAYS_TO_REACT) <= day:
                    one.state, one.at, one.user = State.ACCEPTED, now, None
                    one.save()
                    _note(one, None)
                    count += 1
    return count


def comments_for(task, user=None):
    from .shown import ForClients

    showing = ForClients()
    comments = list(goes_out(task, user))
    for comment in comments:
        comment.html = showing.comment(comment)
    return comments
