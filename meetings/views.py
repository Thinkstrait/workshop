from contextlib import nullcontext

from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from projects.access import open_project
from projects.models import Holiday
from tasks.services import Refused, Warn
from tasks.telling import tell_notes
from workshop.says import say, shown
from workshop.search import words_in

from . import services
from .access import open_meeting
from .agenda import still_open
from .calendar import file_of
from .clashes import clashes_of
from .forms import (
    AnswerForm,
    EditMeetingForm,
    EditPointForm,
    EntryForm,
    NewMeetingForm,
    ObjectionForm,
    PointForm,
    ReopenForm,
    SearchForm,
    TextForm,
)
from .models import Entry, Meeting
from .pdf import pdf_of
from .shown import Shown

CLASH = "clash"  # the data-testid of the message


def _explain(form, refusal):
    for name, reason in refusal.reasons:
        form.add_error(name if name in form.fields else None, reason)


def _reasons(refusal):
    return [reason for _, reason in refusal.reasons]


# The meetings of a project


def meetings(request, key):
    with transaction.atomic() if request.method == "POST" else nullcontext():
        project, rights = open_project(request.user, key)
        form = None
        if request.method == "POST":
            rights.require_work()
            form = NewMeetingForm(request.POST, project=project)
            if form.is_valid():
                try:
                    made, left_out = services.make_meetings(
                        project, request.user, form.cleaned_data, form.days
                    )
                except Refused as refusal:
                    _explain(form, refusal)
                else:
                    _tell_made(request, made, left_out)
                    return redirect("meetings", project.key)
        elif rights.work:
            form = NewMeetingForm(project=project)
    return render(
        request,
        "meetings/meetings.html",
        {
            "project": project,
            "rights": rights,
            "form": form,
            "reasons": form.reasons() if form else [],
            **_rows(project),
        },
        status=422 if form and form.errors else 200,
    )


def _rows(project):
    """The meetings and the dates that were left out, together in the order of their days"""
    rows = [*project.left_out.all(), *project.meetings.select_related("writer")]
    rows.sort(key=lambda one: (one.day, isinstance(one, Meeting)))  # keeps the order of a day
    today = timezone.localdate()
    coming = (one for one in rows if isinstance(one, Meeting) and one.day >= today)
    return {"rows": rows, "coming": next(coming, None)}


def _tell_made(request, made, left_out):
    if len(made) > 1:
        messages.success(
            request,
            say(
                "{made} meetings, from {day} to {day_2}.",
                made=len(made),
                day=made[0].day,
                day_2=made[-1].day,
            ),
        )
    if left_out:
        messages.info(request, _left_out_text(left_out))
    _tell_clashes(request, made)


def _left_out_text(left_out):
    days = ", ".join(f"{shown(one.day)} ({one.holiday})" for one in left_out)
    return say("Left out, because of holidays: {days}.", days=days)


def _tell_clashes(request, changed):
    if clashes := clashes_of(changed, request.user):
        messages.warning(request, "\n".join(clashes), extra_tags=CLASH)


# One meeting


def meeting(request, pk):
    if request.method != "POST":
        return _page(request, *open_meeting(request.user, pk))
    try:
        with transaction.atomic():
            meeting, rights = open_meeting(request.user, pk)
            rights.require_work()
            services.check_open(meeting)
            people = list(meeting.participants.select_related("user"))
            form = EditMeetingForm(request.POST, meeting=meeting, participants=people)
            if not form.is_valid():
                return _page(request, meeting, rights, form.reasons(), form=form)
            values = form.cleaned_data
            seen, for_later = values["version"], values.get("for_later", False)
            saved = services.save_meeting(meeting, request.user, seen, values, for_later)
    except services.ChangedMeanwhile:
        return _page(
            request,
            *open_meeting(request.user, pk),
            [
                say(
                    "Not saved: somebody else has changed this meeting since you opened it. The form shows the present state. Please make your change again."
                )
            ],
            409,
        )
    except Refused as refusal:
        return _page(request, *open_meeting(request.user, pk), _reasons(refusal))
    _tell_saved(request, saved, for_later)
    return redirect("meeting", pk)


def _tell_saved(request, saved, for_later):
    if not for_later:
        messages.success(request, say("Saved."))
        return
    count = len(saved.others) + len(saved.new)
    text = say(f"Saved, also in {{count}} later meeting{'' if count == 1 else 's'}.", count=count)
    if saved.untouched:
        text = say(
            f"This meeting stays as it is, because it has minutes already. {{count}} later meeting{' was' if count == 1 else 's were'} changed.",
            count=count,
        )
    messages.success(request, text)
    if saved.left_out:
        messages.info(request, _left_out_text(saved.left_out))
    if saved.new:
        days = ", ".join(shown(one.day) for one in saved.new)
        messages.info(
            request, say("No holiday any more, so there is a meeting: {days}.", days=days)
        )
    if not clashes_of([saved.meeting], request.user):  # otherwise the page itself says it
        _tell_clashes(request, saved.others + saved.new)
    elif more := clashes_of(saved.others + saved.new, request.user):
        messages.warning(request, "\n".join(more))


def _page(
    request, meeting, rights, reasons=(), status=None, *,
    form=None, point_form=None, answer_form=None, objection_form=None, reopen_form=None,
    wrote=None,
):  # fmt: skip
    """wrote: (root of a point, the form with its text or None, the form with the entry), if
    something in them wasn't saved"""
    user, shown = request.user, Shown(meeting, request.user)
    people, writable = shown.people, rights.work and not meeting.closed
    own = next((one for one in people if one.user_id == user.pk), None)
    if writable:
        form = form or EditMeetingForm(meeting=meeting, participants=people)
        point_form = point_form or PointForm(meeting=meeting, participants=people)
        for row in shown.rows:
            root = row.point.root
            text_form, entry_form = wrote[1:] if wrote and wrote[0] == root else (None, None)
            row.unsaved = bool(text_form or entry_form)
            row.conflict = bool(text_form and "point_text" in text_form.errors)
            row.text_form = text_form or TextForm(point=row.point)
            row.entry_form = entry_form or EntryForm(
                meeting=meeting, participants=people, prefix_id=root
            )
    holiday = Holiday.objects.filter(day=meeting.day).first()
    return render(
        request,
        "meetings/meeting.html",
        {
            "project": meeting.project,
            "rights": rights,
            "meeting": meeting,
            "holiday": holiday,
            "shown": shown,
            "writable": writable,
            "form": form,
            "has_minutes": services.has_minutes(meeting),
            "clashes": clashes_of([meeting], user) if writable else [],
            "open_ones": still_open(meeting) if not meeting.closed else [],
            "own": own,
            "answer_form": answer_form or AnswerForm(now=own.answer if own else ""),
            "point_form": point_form,
            "decisions": services.decisions_of(meeting.project) if writable else [],
            "can_close": writable and services.can_close(meeting, user, rights),
            "can_object": not rights.archived
            and meeting.objections_open
            and services.can_object(meeting, user),
            "objections": meeting.objections.select_related("user"),
            "objection_form": objection_form or ObjectionForm(),
            "reopenings": meeting.reopenings.select_related("user").prefetch_related(
                "changes__user"
            ),
            "reopen_form": reopen_form or ReopenForm(),
            "reasons": reasons,
        },
        status=status or (422 if reasons else 200),
    )


def _to(pk, part=""):
    return redirect(f"/meeting/{pk}{part and '#'}{part}")


def _point_place(root):
    return f"point-{root}"


@require_safe
def pdf(request, pk):
    meeting, _ = open_meeting(request.user, pk)
    return HttpResponse(
        pdf_of(Shown(meeting, request.user)),
        content_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="meeting-{pk}.pdf"'},
    )


@require_safe
def ics(request, pk):
    meeting, _ = open_meeting(request.user, pk)
    return file_of(request, meeting)


@require_POST
def delete(request, pk):
    try:
        with transaction.atomic():
            meeting, rights = open_meeting(request.user, pk)
            rights.require_work()
            for_later = request.POST.get("for_later") == "1"
            count = services.delete_meeting(meeting, for_later)
    except Refused as refusal:
        return _page(request, *open_meeting(request.user, pk), _reasons(refusal))
    text = (
        say("The meeting is deleted.")
        if count == 1
        else say("{count} meetings are deleted.", count=count)
    )
    messages.success(request, text)
    return redirect("meetings", meeting.project.key)


def _with_form(request, pk, name, make, do, place, needs="work"):
    """What the small forms of the page have in common: check, do, and back to that place; or the
    page again with what was typed and the reasons."""
    if request.method != "POST":
        return redirect("meeting", pk)
    form = None
    try:
        with transaction.atomic():
            meeting, rights = open_meeting(request.user, pk)
            rights.require_open()
            if needs:
                getattr(rights, f"require_{needs}")()
            form = make(meeting)
            if form.is_valid():
                do(meeting, rights, form.cleaned_data)
    except Refused as refusal:
        _explain(form, refusal)
    if form.errors:
        meeting, rights = open_meeting(request.user, pk)
        return _page(request, meeting, rights, form.reasons(), **{name: form})
    return _to(pk, place)


def answer(request, pk):
    return _with_form(
        request,
        pk,
        "answer_form",
        lambda meeting: AnswerForm(request.POST),
        lambda meeting, rights, values: services.set_answer(
            meeting, request.user, values["answer"]
        ),
        "people",
        needs="",
    )


def add_point(request, pk):
    def make(meeting):
        people = list(meeting.participants.select_related("user"))
        return PointForm(request.POST, meeting=meeting, participants=people)

    return _with_form(
        request,
        pk,
        "point_form",
        make,
        lambda meeting, rights, values: services.add_point(meeting, request.user, values),
        "agenda",
    )


def add_objection(request, pk):
    return _with_form(
        request,
        pk,
        "objection_form",
        lambda meeting: ObjectionForm(request.POST),
        lambda meeting, rights, values: services.add_objection(
            meeting, request.user, values["objection"]
        ),
        "objections",
        needs="",
    )


def reopen(request, pk):
    return _with_form(
        request,
        pk,
        "reopen_form",
        lambda meeting: ReopenForm(request.POST),
        lambda meeting, rights, values: services.reopen(
            meeting, request.user, values["reopen_reason"]
        ),
        "",
        needs="manage",
    )


def _box(request, pk, name, do):
    """A checkbox that saves at once, see app.js"""
    try:
        with transaction.atomic():
            meeting, rights = open_meeting(request.user, pk)
            rights.require_work()
            do(meeting, request.POST.get(name) == "1")
    except Refused as refusal:
        return HttpResponse(
            " ".join(_reasons(refusal)), status=422, content_type="text/plain; charset=utf-8"
        )
    return HttpResponse(status=204)


@require_POST
def was_there(request, pk, person):
    def do(meeting, ticked):
        participant = get_object_or_404(meeting.participants.select_related("user"), pk=person)
        services.set_was_there(meeting, request.user, participant, ticked)

    return _box(request, pk, "was-there", do)


@require_POST
def dealt_with(request, pk, root):
    return _box(
        request,
        pk,
        "dealt-with",
        lambda meeting, ticked: services.set_dealt_with(meeting, request.user, root, ticked),
    )


def _press(request, pk, do, place=""):
    """A button without anything to type"""
    try:
        with transaction.atomic():
            meeting, rights = open_meeting(request.user, pk)
            rights.require_work()
            do(meeting, rights)
    except Refused as refusal:
        return _page(request, *open_meeting(request.user, pk), _reasons(refusal))
    return _to(pk, place)


@require_POST
def point_up(request, pk, root):
    return _press(
        request,
        pk,
        lambda meeting, _: services.move_up(meeting, request.user, root),
        _point_place(root),
    )


@require_POST
def remove_point(request, pk, root):
    return _press(
        request,
        pk,
        lambda meeting, _: services.remove_point(meeting, request.user, root),
        "agenda",
    )


@require_POST
def close(request, pk):
    def do(meeting, rights):
        services.close(meeting, request.user, rights)
        last = meeting.last_day_to_object
        messages.success(
            request,
            say("The minutes are closed. People who took part can object until {last}.", last=last),
        )

    return _press(request, pk, do)


def edit_point(request, pk, root):
    return _edit(
        request,
        pk,
        say("Change a point"),
        lambda meeting: services.find_point(meeting, root)[0],
        lambda meeting, people, point: EditPointForm(
            request.POST or None, meeting=meeting, participants=people, point=point
        ),
        lambda meeting, point, values: services.change_point(meeting, request.user, root, values),
        lambda point: _point_place(root),
    )


def _open_entry(meeting, entry):
    found = Entry.objects.filter(point__meeting=meeting).select_related(
        "point__meeting", "person", "replaces", "newer", "task"
    )
    return get_object_or_404(found, pk=entry)


def edit_entry(request, pk, entry):
    return _edit(
        request,
        pk,
        say("Correct an entry"),
        lambda meeting: _open_entry(meeting, entry),
        lambda meeting, people, found: EntryForm(
            request.POST or None, meeting=meeting, participants=people, entry=found
        ),
        lambda meeting, found, values: services.change_entry(meeting, request.user, found, values),
        lambda found: f"entry-{found.pk}",
    )


def _edit(request, pk, heading, find, make, do, place):
    """A page of its own to change one thing of the meeting"""
    form = thing = None
    try:
        with transaction.atomic():
            meeting, rights = open_meeting(request.user, pk)
            rights.require_work()
            services.check_open(meeting)
            thing = find(meeting)
            people = list(meeting.participants.select_related("user"))
            form = make(meeting, people, thing)
            if request.method == "POST" and form.is_valid():
                do(meeting, thing, form.cleaned_data)
                return _to(pk, place(thing))
    except Refused as refusal:
        if form is None:
            return _page(request, *open_meeting(request.user, pk), _reasons(refusal))
        _explain(form, refusal)
    return render(
        request,
        "meetings/edit.html",
        {
            "heading": heading,
            "meeting": meeting,
            "project": meeting.project,
            "form": form,
            "entry": thing if isinstance(thing, Entry) else None,
            "decisions": services.decisions_of(meeting.project),
            "reasons": form.reasons(),
        },
        status=422 if form.errors else 200,
    )


def write(request, pk, root):
    """The text of a point and, with the other button, a new entry. Both buttons keep the text."""
    if request.method != "POST":
        return _to(pk, _point_place(root))
    adds = "add_entry" in request.POST
    text_form = entry_form = None
    try:
        with transaction.atomic():
            meeting, rights = open_meeting(request.user, pk)
            rights.require_work()
            point, _ = services.find_point(meeting, root)
            people = list(meeting.participants.select_related("user"))
            text_form = TextForm(request.POST, point=point)
            entry_form = EntryForm(
                request.POST, meeting=meeting, participants=people, prefix_id=root
            )
            if text_form.is_valid() and (not adds or entry_form.is_valid()):
                values = text_form.cleaned_data
                services.write_text(
                    meeting, request.user, point, values["seen"], values["point_text"]
                )
                if adds:
                    services.add_entry(meeting, request.user, point, entry_form.cleaned_data)
    except Refused as refusal:
        if text_form is None:
            lost = request.POST.get("point_text", "").strip()
            reasons = _reasons(refusal) + (
                [say("What you had written: {lost}", lost=lost)] if lost else []
            )
            return _page(request, *open_meeting(request.user, pk), reasons)
        is_text = refusal.reasons[0][0] == "point_text"
        _explain(text_form if is_text else entry_form, refusal)
        if is_text:  # the person has seen the other text now, so the next time it counts
            data = request.POST.copy()
            data["seen"] = services.fingerprint(point.text)
            errors, text_form = text_form.errors, TextForm(data, point=point)
            text_form._errors = errors
    reasons = text_form.reasons() + (entry_form.reasons() if adds else [])
    if not reasons and (adds or not entry_form.used):
        return _to(pk, _point_place(root))
    if not reasons:
        messages.info(
            request,
            say("The text is saved. The entry isn't added yet: press “Add entry” for that."),
        )
        wrote = root, None, _unchecked(entry_form)
        return _page(request, *open_meeting(request.user, pk), status=200, wrote=wrote)
    if not adds:
        entry_form = _unchecked(entry_form)
    wrote = root, text_form, entry_form
    return _page(request, *open_meeting(request.user, pk), reasons, wrote=wrote)


def _unchecked(form):
    """With what was typed, but without reasons: nobody has asked for it yet."""
    form._errors = {}
    return form


@require_POST
def remove_entry(request, pk, entry):
    def do(meeting, rights):
        found = _open_entry(meeting, entry)
        services.remove_entry(meeting, request.user, found)

    return _press(request, pk, do, "agenda")


@require_POST
def make_task(request, pk, entry):
    def do(meeting, rights):
        found = _open_entry(meeting, entry)
        task, notes = services.make_task(meeting, request.user, found)
        warnings = [note for note in notes if isinstance(note, Warn)]
        notes = [note for note in notes if note not in warnings]
        messages.success(
            request, " ".join([say("This is task {number} now.", number=task.pk), *notes])
        )
        tell_notes(request, warnings)

    return _press(request, pk, do, f"entry-{entry}")


# Decisions


@require_safe
def decisions(request, key):
    project, rights = open_project(request.user, key)
    form = SearchForm(request.GET or None)
    text = form.cleaned_data["search"] if form.is_valid() else ""
    found = services.decisions_of(project)
    if text:
        by_word = words_in(text, "text")
        number = text.casefold().removeprefix("d-")
        if number.isascii() and number.isdigit() and len(number) < 10:
            by_word |= Q(number=int(number))
        found = found.filter(by_word)
    return render(
        request,
        "meetings/decisions.html",
        {"project": project, "rights": rights, "form": form, "text": text, "decisions": found},
    )
