"""The only way to change meetings and their minutes: it knows the rules. Call it inside a
transaction, with things that were read in the same one. The rights are asked before (see access),
except where it matters who somebody is. Refused is the one of tasks.services.

Closed minutes don't change. Once they were closed and opened again, everything that is changed is
written down with what was there before."""

from dataclasses import dataclass, field
from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.utils import timezone
from django.utils.crypto import salted_hmac

from custom.models import TaskType, find
from inbox.tell import tell_waiting
from projects.access import rights_in
from projects.models import Holiday
from projects.workdays import workdays_of
from tasks.models import Task
from tasks.services import TITLE_LENGTH, Refused, create_task, free_day
from workshop.says import later, listed, say

from .agenda import keep
from .days import moved
from .models import (
    Change,
    DecisionCount,
    Entry,
    EntryKind,
    Happening,
    LeftOut,
    Meeting,
    Participant,
    Point,
    Repeat,
    Series,
)

CLOSED = later(
    "The minutes are closed, so nothing can be changed any more. A manager can open them again."
)
LABELS = {
    "title": later("Title"),
    "day": later("Day"),
    "begin": later("Begins at"),
    "minutes": later("Minutes"),
    "place": later("Place"),
}


class ChangedMeanwhile(Exception):
    """Somebody has changed the meeting since the person opened it."""


def check_open(meeting):
    if meeting.closed:
        raise Refused((None, CLOSED))


def _note(meeting, user, what, before, after):
    """What was changed after the minutes were opened again"""
    if meeting.settled and before != after:
        Change.objects.create(
            reopening=meeting.reopenings.last(), user=user, what=what, before=before, after=after
        )


# For the page “what's going on”

AGAIN = timedelta(hours=1)  # who goes on writing after less than this is still doing the same
AGENDA, MINUTES = later("Changed the agenda"), later("Wrote in the minutes")


def _happened(meeting, user, text, goes_on=False):
    now = timezone.now()
    if goes_on:
        same = meeting.happenings.filter(user=user, text=text, at__gte=now - AGAIN)
        if same.update(at=now):
            return
    Happening.objects.create(meeting=meeting, user=user, at=now, text=text)


# Making meetings


def make_meetings(project, user, values, days):
    """days: all dates, also holidays. Returns the meetings and the dates that were left out."""
    holidays = _holidays(days) if values["repeat"] != Repeat.NONE else {}
    if len(holidays) == len(days):
        names = ", ".join(dict.fromkeys(holidays.values()))
        raise Refused(
            ("day", say("There would be no meeting at all, only holidays: {names}.", names=names))
        )
    series = None
    if values["repeat"] != Repeat.NONE:
        series = Series.objects.create(repeat=values["repeat"], until=values["until"])
    made, left_out = [], []
    for day in days:
        if day in holidays:
            left_out.append(_leave_out(project, series, day, holidays[day], values["title"]))
        else:
            made.append(_make(project, user, values, series, day))
    many = (
        say(", and {made} more until {day}", made=len(made) - 1, day=made[-1].day)
        if len(made) > 1
        else ""
    )
    _happened(made[0], user, say("New meeting{many}", many=many))
    return made, left_out


def _holidays(days):
    """{day: name} for those of the days that are holidays"""
    found = Holiday.objects.filter(day__range=(min(days), max(days))).values_list("day", "name")
    return {day: name for day, name in found if day in days}


def _leave_out(project, series, day, holiday, title):
    return LeftOut.objects.create(
        project=project, series=series, day=day, holiday=holiday, title=title
    )


def _make(project, user, values, series, day):
    meeting = Meeting.objects.create(
        project=project,
        series=series,
        slot=day if series else None,
        day=day,
        created_by=user,
        **{name: values[name] for name in ("title", "begin", "minutes", "place")},
    )
    _add_people(meeting, values["person"], values["guests"])
    return meeting


def _add_people(meeting, people, guests):
    Participant.objects.bulk_create(
        [Participant(meeting=meeting, user=person) for person in people]
        + [Participant(meeting=meeting, guest=name) for name in guests]
    )


# Changing meetings


def without_minutes(meetings):
    """Those for which nobody has begun to write down how it was. The others don't change any more
    when their series does."""
    ticked = Participant.objects.filter(was_there=True).values("meeting")
    dealt_with = Point.objects.filter(dealt_with=True).values("meeting")
    meetings = meetings.filter(settled=False, writer=None)
    return meetings.exclude(Q(pk__in=ticked) | Q(pk__in=dealt_with))


def has_minutes(meeting):
    return not without_minutes(Meeting.objects.filter(pk=meeting.pk)).exists()


@dataclass
class Saved:
    meeting: Meeting
    others: list = field(default_factory=list)  # the later ones that were changed, too
    left_out: list = field(default_factory=list)  # dates that are holidays now
    new: list = field(default_factory=list)  # dates that aren't holidays any more
    untouched: bool = False  # the meeting itself stayed as it is, because it has minutes


def save_meeting(meeting, user, seen, values, for_later=False):
    """for_later: what is different is changed in this one and in all later ones of the series
    that have no minutes yet."""
    check_open(meeting)
    if seen not in (None, meeting.version):
        raise ChangedMeanwhile
    difference = _Difference(meeting, values)
    result = Saved(meeting)
    if for_later and meeting.series_id:
        old_slot = meeting.slot
        result.untouched = has_minutes(meeting)
        later = _later(meeting)
        if difference.any:
            for other in later:
                difference.apply(other, user, with_day=False)
            result.others = later
        if not result.untouched:
            difference.apply(meeting, user)
        if "day" in difference.fields:
            _move_series(result, user, old_slot, values)
    else:
        difference.apply(meeting, user)
    if difference.any:
        many = (
            say(", also in {others} later ones", others=len(result.others)) if result.others else ""
        )
        _happened(
            meeting, user, say("Changed: {names}{many}", names=listed(difference.names), many=many)
        )
    return result


def _later(meeting):
    """Those of the series that can still be changed together"""
    later = Meeting.objects.filter(series=meeting.series_id, slot__gt=meeting.slot)
    return list(without_minutes(later).order_by("slot"))


class _Difference:
    """What somebody has changed in the form of a meeting"""

    def __init__(self, meeting, values):
        self.fields = {
            name: values[name] for name in LABELS if values[name] != getattr(meeting, name)
        }
        here = list(meeting.participants.all())
        people = {one.user_id for one in here if one.user_id}
        guests = {one.guest for one in here if one.guest}
        self.new_people = [one for one in values["person"] if one.pk not in people]
        self.gone_people = people - {one.pk for one in values["person"]}
        self.new_guests = [name for name in values["guests"] if name not in guests]
        self.gone_guests = guests - set(values["guests"])

    @property
    def any(self):
        return bool(
            self.fields
            or self.new_people
            or self.gone_people
            or self.new_guests
            or self.gone_guests
        )

    @property
    def names(self):
        """What is different"""
        people = self.new_people or self.gone_people or self.new_guests or self.gone_guests
        return [LABELS[name] for name in self.fields] + ([say("Who takes part")] if people else [])

    def apply(self, meeting, user, with_day=True):
        if not self.any:
            return
        before = _names(meeting)
        for name, value in self.fields.items():
            if name != "day" or with_day:
                old = getattr(meeting, name)
                setattr(meeting, name, value)
                _note(meeting, user, LABELS[name], _shown(old), _shown(value))
        gone = meeting.participants.filter(user__in=self.gone_people)
        gone |= meeting.participants.filter(guest__in=self.gone_guests)
        gone.delete()
        there = meeting.participants.values_list("user", "guest")
        people, guests = {pk for pk, _ in there}, {name for _, name in there}
        _add_people(
            meeting,
            [one for one in self.new_people if one.pk not in people],
            [name for name in self.new_guests if name not in guests],
        )
        meeting.version += 1
        meeting.save()
        _note(meeting, user, say("Who takes part"), before, _names(meeting))


def _names(meeting):
    return ", ".join(one.name for one in meeting.participants.select_related("user"))


def _shown(value):
    return (
        say("{value}", value=value)
        if hasattr(value, "day")
        else f"{value:%H:%M}"
        if hasattr(value, "hour")
        else str(value)
    )


def _move_series(result, user, old_slot, values):
    """The later ones get the weekday of the new day, also those that were moved on their own. What
    falls on a holiday now is left out; what doesn't any more comes back."""
    meeting, new_day = result.meeting, values["day"]
    series = meeting.series
    if not result.untouched:
        meeting.slot = new_day
        meeting.save(update_fields=["slot"])
    left_out = list(series.left_out.filter(day__gt=old_slot))
    slots = [(one, one.slot) for one in result.others] + [(one, one.day) for one in left_out]
    if not slots:
        return
    days = {one: moved(slot, series.repeat, old_slot, new_day) for one, slot in slots}
    holidays = _holidays(set(days.values()))
    for one in left_out:
        one.day = days[one]
        if one.day in holidays:
            one.holiday = holidays[one.day]
            one.save()
        else:
            result.new.append(_make(meeting.project, user, values, series, one.day))
            one.delete()
    staying = [one for one in result.others if days[one] not in holidays]
    for one in result.others:
        one.slot = days[one]
        if one in staying:
            one.day = one.slot
            one.save()
    for one in result.others:
        if one not in staying:
            _pass_on_points(one, staying + result.new or [meeting])
            result.left_out.append(
                _leave_out(meeting.project, series, one.slot, holidays[one.slot], one.title)
            )
            one.delete()
    result.others = staying


def _pass_on_points(meeting, others):
    """What was prepared for a meeting that is left out now goes to the next one."""
    others = sorted(others, key=lambda one: one.slot)
    target = next((one for one in others if one.slot > meeting.slot), others[-1])
    known = {point.root: point for point in target.points.all()}
    last = max((point.position for point in known.values()), default=0)
    for place, point in enumerate(meeting.points.filter(carried=False), last + 1):
        if point.root in known:  # it was taken over from here
            known[point.root].carried = False
            known[point.root].save(update_fields=["carried"])
        else:
            point.meeting, point.position = target, place
            point.save()


def delete_meeting(meeting, for_later=False):
    """Returns how many were deleted."""
    if has_minutes(meeting):
        raise Refused((None, say("This meeting has minutes already, so it can't be deleted.")))
    gone = [meeting]
    if for_later and meeting.series_id:
        gone += _later(meeting)
        meeting.series.left_out.filter(day__gt=meeting.slot).delete()
    series = meeting.series
    for one in gone:
        one.delete()
    if series and not series.meetings.exists():
        series.delete()
    return len(gone)


def set_answer(meeting, user, answer):
    check_open(meeting)
    own = meeting.participants.filter(user=user).first()
    if own is None:
        raise Refused((None, say("Only people who take part can answer whether they come.")))
    _note(meeting, user, say("Answer of {name}", name=user.name), own.answer, answer)
    own.answer = answer
    own.save(update_fields=["answer"])


def set_was_there(meeting, user, participant, was_there):
    check_open(meeting)
    before, after = (say("yes") if one else say("no") for one in (participant.was_there, was_there))
    _note(meeting, user, say("{name} was there", name=participant.name), before, after)
    _happened(meeting, user, MINUTES, goes_on=True)
    participant.was_there = was_there
    participant.save(update_fields=["was_there"])


# The agenda


def _name(point):
    """A task is only named by its number: not everybody who sees the meeting sees the task."""
    return say("Task {task_id}", task_id=point.task_id) if point.task_id else f"“{point.title}”"


def find_point(meeting, root):
    """The point, ready to be changed, and the whole agenda"""
    check_open(meeting)
    agenda = keep(meeting)
    for point in agenda:
        if point.root == root:
            return point, agenda
    raise Refused((None, say("This point isn't on the agenda any more.")))


def add_point(meeting, user, values):
    check_open(meeting)
    agenda, task = keep(meeting), None
    if values["task_number"]:
        task = Task.objects.visible_to(user).filter(pk=values["task_number"]).first()
        if task is None:
            raise Refused(
                (
                    "task_number",
                    say("There is no task {task_number}.", task_number=values["task_number"]),
                )
            )
        if any(point.task_id == task.pk for point in agenda):
            raise Refused(
                ("task_number", say("Task {number} is on the agenda already.", number=task.pk))
            )
    who = values["presenter"]
    point = Point.objects.create(
        meeting=meeting,
        title=task.title if task else values["point_title"],
        task=task,
        minutes=values["point_minutes"] or 0,
        presenter=who.user,
        presenter_guest=who.guest,
        position=len(agenda) + 1,
    )
    point.root = point.pk
    point.save(update_fields=["root"])
    _note(meeting, user, say("New point"), "", _name(point))
    _happened(meeting, user, AGENDA, goes_on=True)
    return point


def change_point(meeting, user, root, values):
    point, _ = find_point(meeting, root)
    before = _about(point)
    if not point.task_id:
        point.title = values["point_title"]
    point.minutes = values["point_minutes"] or 0
    point.presenter, point.presenter_guest = values["presenter"].user, values["presenter"].guest
    point.save()
    _note(meeting, user, say("Point"), before, _about(point))
    _happened(meeting, user, AGENDA, goes_on=True)


def _about(point):
    who = f", {point.presenter_name}" if point.presenter_name else ""
    return say(
        "{point}, {minutes} minutes{who}", point=_name(point), minutes=point.minutes, who=who
    )


def move_up(meeting, user, root):
    point, agenda = find_point(meeting, root)
    place = agenda.index(point)
    if place == 0:
        return
    before = ", ".join(map(_name, agenda))
    agenda[place - 1 : place + 1] = [point, agenda[place - 1]]
    for position, one in enumerate(agenda, 1):
        one.position = position
        one.save(update_fields=["position"])
    _note(meeting, user, say("Order of the points"), before, ", ".join(map(_name, agenda)))
    _happened(meeting, user, AGENDA, goes_on=True)


def set_dealt_with(meeting, user, root, dealt_with):
    point, _ = find_point(meeting, root)
    before, after = (say("yes") if one else say("no") for one in (point.dealt_with, dealt_with))
    _note(meeting, user, say("{point}: dealt with", point=_name(point)), before, after)
    _happened(meeting, user, MINUTES, goes_on=True)
    point.dealt_with = dealt_with
    point.save(update_fields=["dealt_with"])


def remove_point(meeting, user, root):
    point, _ = find_point(meeting, root)
    if point.text or point.entries.exists():
        raise Refused(
            (
                None,
                say(
                    "{point} can't be taken out, because something is written about it.",
                    point=_name(point),
                ),
            )
        )
    _note(meeting, user, say("Point"), _about(point), "")
    _happened(meeting, user, AGENDA, goes_on=True)
    if point.carried:  # otherwise it would be taken over again
        point.removed = True
        point.save(update_fields=["removed"])
    else:
        point.delete()


# The minutes


def _writes(meeting, user):
    """The first one who writes something is the one who writes the minutes."""
    _happened(meeting, user, MINUTES, goes_on=True)
    if not meeting.writer_id:
        meeting.writer = user
        meeting.save(update_fields=["writer"])


def fingerprint(text):
    """To see whether somebody else has changed a text since the page was opened"""
    return salted_hmac("meetings.text", text).hexdigest()[:20]


def write_text(meeting, user, point, seen, text):
    """seen: the fingerprint of the text that was on the page. Whoever hasn't changed it there
    leaves alone what somebody else has written meanwhile."""
    if text == point.text or fingerprint(text) == seen:
        return False
    if seen and fingerprint(point.text) != seen:
        raise Refused(
            (
                "point_text",
                say(
                    "Not saved: somebody else has changed the text of {point} since you opened the page. Both texts are shown below. Put them together and save again.",
                    point=_name(point),
                ),
            )
        )
    _note(meeting, user, say("Text of {point}", point=_name(point)), point.text, text)
    point.text = text
    point.save(update_fields=["text"])
    _writes(meeting, user)
    return True


def add_entry(meeting, user, point, values):
    entry = Entry(point=point, kind=values["entry_kind"])
    if entry.kind == EntryKind.DECISION:
        count, _ = DecisionCount.objects.get_or_create(project=meeting.project)
        entry.number = count.last + 1
    _fill(meeting, entry, values)
    if entry.kind == EntryKind.DECISION:
        count.last += 1
        count.save()
    _note(meeting, user, say("New entry for {point}", point=_name(point)), "", entry.as_text())
    _writes(meeting, user)
    return entry


def change_entry(meeting, user, entry, values):
    check_open(meeting)
    before = entry.as_text()
    _fill(meeting, entry, values)
    _note(
        meeting, user, say("Entry for {point}", point=_name(entry.point)), before, entry.as_text()
    )
    _happened(meeting, user, MINUTES, goes_on=True)


def _fill(meeting, entry, values):
    entry.text = values["entry_text"]
    if entry.kind == EntryKind.TO_DO:
        who = values["entry_person"]
        entry.person, entry.person_guest, entry.due = who.user, who.guest, values["entry_due"]
    if entry.kind == EntryKind.DECISION:
        entry.replaces = _replaced(meeting, entry, values["replaces"])
    entry.save()


def decisions_of(project):
    found = Entry.objects.filter(kind=EntryKind.DECISION, point__meeting__project=project)
    return found.select_related("point__meeting", "newer").order_by("-number")


def _replaced(meeting, entry, number):
    """Only an older decision can be replaced, so they never go in a circle."""
    if number is None:
        return None
    if entry.pk and number == entry.number:
        raise Refused(("replaces", say("D-{number} can't replace itself.", number=number)))
    old = decisions_of(meeting.project).filter(number=number).first()
    if old is None:
        raise Refused(
            ("replaces", say("There is no decision D-{number} in this project.", number=number))
        )
    if number > entry.number:
        raise Refused(
            (
                "replaces",
                say(
                    "{label} can't replace {label_2}: only a later decision can replace an older one.",
                    label=entry.label,
                    label_2=old.label,
                ),
            )
        )
    if old.replaced_by and old.replaced_by != entry:
        raise Refused(
            (
                "replaces",
                say(
                    "{label} is replaced by {label_2} already. Enter {label_2} if the new decision replaces that one.",
                    label=old.label,
                    label_2=old.replaced_by.label,
                ),
            )
        )
    return old


def remove_entry(meeting, user, entry):
    check_open(meeting)
    if entry.task_id:
        raise Refused(
            (
                None,
                say(
                    "This is task {task_id} already, so it can't be taken out.",
                    task_id=entry.task_id,
                ),
            )
        )
    if entry.replaced_by:
        raise Refused(
            (
                None,
                say(
                    "{label} can't be taken out, because {label_2} replaces it.",
                    label=entry.label,
                    label_2=entry.replaced_by.label,
                ),
            )
        )
    _note(meeting, user, say("Entry for {point}", point=_name(entry.point)), entry.as_text(), "")
    _happened(meeting, user, MINUTES, goes_on=True)
    entry.delete()


def make_task(meeting, user, entry):
    """Also possible when the minutes are closed: they stay as they are. Returns the task and
    sentences for the person."""
    if entry.kind != EntryKind.TO_DO:
        raise Refused((None, say("Only something to do can become a task.")))
    if entry.task_id:
        raise Refused((None, say("This is task {task_id} already.", task_id=entry.task_id)))
    project, notes = meeting.project, []
    kind = find(TaskType.objects.all(), "Task")
    if project.unused_types.filter(pk=kind.pk).exists():
        other = TaskType.objects.exclude(unused_in=project).first()
        notes.append(
            say(
                "It has the type “{other}”, because this project doesn't use “{kind}”.",
                other=other,
                kind=kind,
            )
        )
        kind = other
    person = entry.person
    if not person or not person.is_active or not rights_in(person, project).work:
        notes.append(
            say(
                "It is given to nobody, because {person_name} can't work on tasks here.",
                person_name=entry.person_name,
            )
        )
        person = None
    title = " ".join(entry.text.split())
    about = say("From the meeting “{title}” on {day}.", title=meeting.title, day=meeting.day)
    if len(title) > TITLE_LENGTH or "\n" in entry.text:
        about = f"{entry.text}\n\n{about}"
    if not person:
        about += say("\n\nTo be done by {person_name}.", person_name=entry.person_name)
    task, _ = create_task(
        user,
        project,
        {
            "title": title if len(title) <= TITLE_LENGTH else f"{title[: TITLE_LENGTH - 1]}…",
            "description": about,
            "type": kind,
            "assignee": person,
            "due": entry.due,
        },
    )
    if task.due != entry.due:
        why = free_day(workdays_of(project), entry.due)
        notes.append(say("Its last day is {due}, because {why}.", due=task.due, why=why))
    if task.not_told:
        names = ", ".join(task.not_told)
        notes.append(say("Not told, because they can't see this task: {names}.", names=names))
    notes += task.notes
    entry.task = task
    entry.save(update_fields=["task"])
    return task, notes


# Closing, objecting, opening again


def can_close(meeting, user, rights):
    """Whoever has written the minutes. A manager only if that person can't do it any more."""
    writer = meeting.writer
    if not rights.work:
        return False
    if writer is None or writer == user:
        return True
    gone = not writer.is_active or not rights_in(writer, meeting.project).work
    return gone and rights.manage


def close(meeting, user, rights):
    check_open(meeting)
    if not can_close(meeting, user, rights):
        raise Refused(
            (
                None,
                say(
                    "Only {name} can close these minutes, who has written them.",
                    name=meeting.writer.name,
                ),
            )
        )
    for point in keep(meeting):
        if point.task:
            point.title, point.status_then = point.task.title, point.task.status.name
            point.save(update_fields=["title", "status_then"])
    meeting.points.filter(removed=True).delete()
    meeting.writer = meeting.writer or user
    meeting.closed_at, meeting.settled = timezone.now(), True
    meeting.save()
    _happened(meeting, user, say("Closed the minutes"))
    tell_waiting(
        user,
        [one.user_id for one in _took_part(meeting) if one.user_id],
        say(
            "The minutes are closed. Please read them. You can object until {last_day_to_object}.",
            last_day_to_object=meeting.last_day_to_object,
        ),
        project=meeting.project,
        meeting=meeting,
    )


def _took_part(meeting):
    """Those who were there. If nobody was ticked, it isn't known who was, and then it is everybody
    who was to take part."""
    people = list(meeting.participants.all())
    return [one for one in people if one.was_there] or people


def can_object(meeting, user):
    return any(one.user_id == user.pk for one in _took_part(meeting))


def add_objection(meeting, user, text):
    if not meeting.closed:
        raise Refused((None, say("The minutes aren't closed, so they can still be changed.")))
    if not can_object(meeting, user):
        raise PermissionDenied(say("Only people who took part in the meeting can object."))
    if not meeting.objections_open:
        last = meeting.last_day_to_object
        raise Refused(
            (None, say("It was possible to object until {last}. That is over.", last=last))
        )
    _happened(meeting, user, say("Objected to the minutes"))
    return meeting.objections.create(user=user, text=text)


def reopen(meeting, user, reason):
    if not meeting.closed:
        raise Refused((None, say("The minutes are open already.")))
    meeting.reopenings.create(user=user, reason=reason)
    meeting.closed_at = None
    meeting.save()
    _happened(meeting, user, say("Opened the minutes again"))
