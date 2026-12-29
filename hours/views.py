"""The pages about hours. What the page of a task shows about them is in hours.on_task."""

import csv
import re
from datetime import date

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import F
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.http import require_POST, require_safe

from people.models import User
from people.views import people_page, require_admin
from projects.access import managed_projects, manages_any, require_manager
from tasks.changing import open_task
from tasks.list_views import harmless
from tasks.services import Refused
from tasks.views import task_page
from workshop.says import in_english, month_text, say

from . import services
from .amounts import show
from .clock import clock_of, start_clock, stop_clock
from .forms import DIMENSIONS, EntryForm, KindForm, ReportForm, RowForm, WeekHoursForm
from .models import Entry, EntryChange, WeekHours, WorkKind
from .months import (
    Due,
    approve,
    give_back,
    hand_in,
    last_month,
    last_of,
    months_of,
    not_handed_in,
    this_month,
    to_be_judged_by,
)
from .report import Report, entries_seen_by
from .sheet import Sheet, monday_of, read_cells, read_seen


def _page(request, name, here, status=200, **more):
    """One of the pages that belong together: they have the same tabs."""
    entries = {"here": here, "manages": manages_any(request.user), **more}
    return render(request, f"hours/{name}.html", entries, status=status)


def _reasons(refusal):
    return list(dict.fromkeys(reason for _, reason in refusal.reasons))


def _explain(form, refusal):
    for field, reason in refusal.reasons:
        form.add_error(field if field in form.fields else None, reason)


# On a task


def _entry_form(request, task, rights, entry=None):
    owner = entry.user if entry else request.user
    person = request.POST.get("for_person")
    if person and person != str(owner.pk) and not rights.manage:
        raise PermissionDenied(say("Only a manager of this project can enter hours for others."))
    return EntryForm(request.POST, task=task, user=request.user, rights=rights, entry=entry)


def add_entry(request, number):
    if request.method != "POST":
        return redirect("task", number)
    try:
        with transaction.atomic():
            task, rights = open_task(request.user, number)
            rights.require_work()
            form = _entry_form(request, task, rights)
            if form.is_valid():
                values = form.values()
                services.enter(request.user, task, values.pop("user"), **values)
    except Refused as refusal:
        _explain(form, refusal)
    if form.errors:
        task, rights = open_task(request.user, number)
        return task_page(request, task, rights, time_form=form, reasons=form.reasons())
    return redirect(f"/t/{number}#hours")


def _open_entry(request, number, pk):
    task, rights = open_task(request.user, number)
    entries = Entry.objects.select_related("task__project", "user", "kind")
    entry = get_object_or_404(entries, task=task, pk=pk)
    services.require_change(request.user, entry, rights)
    return task, rights, entry


def edit_entry(request, number, pk):
    status = 200
    with transaction.atomic():
        task, rights, entry = _open_entry(request, number, pk)
        if request.method != "POST":
            state = services.state_of(entry.user, entry.day)
            closed = services.why_closed(request.user, entry.user, entry.day, state)
            if reason := services.why_billed(entry) or closed:
                raise PermissionDenied(reason)
            form = EntryForm(task=task, user=request.user, rights=rights, entry=entry)
        else:
            form = _entry_form(request, task, rights, entry)
            if form.is_valid():
                if form.cleaned_data["version"] not in (None, entry.version):
                    reason = say(
                        "Not saved: somebody has changed this entry since you opened it. It is {day}, {time}, {kind} now. Open it again to change it.",
                        day=entry.day,
                        time=entry.time,
                        kind=entry.kind,
                    )
                    form.add_error(None, reason)
                    status = 409
                else:
                    try:
                        with transaction.atomic():
                            services.change(request.user, entry, **form.values())
                        return redirect(f"/t/{number}#hours")
                    except Refused as refusal:
                        _explain(form, refusal)
    return render(
        request,
        "hours/edit_entry.html",
        {"task": task, "form": form, "reasons": form.reasons()},
        status=422 if form.errors and status == 200 else status,
    )


@require_POST
def delete_entry(request, number, pk):
    try:
        with transaction.atomic():
            _, _, entry = _open_entry(request, number, pk)
            services.delete(request.user, entry)
    except Refused as refusal:
        return task_page(request, *open_task(request.user, number), reasons=_reasons(refusal))
    return redirect(f"/t/{number}#hours")


# The clock


def _tell_stopped(request, entries):
    if entries:
        texts = say(" and ").join(
            say("{time} on {day}", time=entry.time, day=entry.day) for entry in entries
        )
        messages.success(
            request,
            say(
                "The clock has stopped: {texts} for task {task_id}.",
                texts=texts,
                task_id=entries[0].task_id,
            ),
        )


@require_POST
def start(request, number):
    try:
        with transaction.atomic():
            task, rights = open_task(request.user, number)
            rights.require_work()
            entries = start_clock(request.user, task)
    except Refused as refusal:
        return task_page(request, *open_task(request.user, number), reasons=_reasons(refusal))
    _tell_stopped(request, entries)
    return redirect("task", number)


def _back(request, clock):
    """To the page where the button was pressed"""
    page = request.POST.get("next", "")
    if url_has_allowed_host_and_scheme(page, None) and not page.startswith("/clock"):
        return redirect(page)
    return redirect("task", clock.task_id) if clock else redirect("week")


def _asked_clock(request):
    """The clock that runs, if it is still the one that the page has shown"""
    running = clock_of(request.user)
    shown = request.POST.get("clock")
    return running if running and shown in (None, str(running.pk)) else None


@require_POST
def stop(request):
    try:
        with transaction.atomic():
            running = _asked_clock(request)
            entries = stop_clock(running) if running else []
    except Refused as refusal:
        return _clock_page(request, _reasons(refusal))
    if not running:
        messages.info(request, say("This clock was stopped already."))
    _tell_stopped(request, entries)
    return _back(request, running)


@require_POST
@transaction.atomic
def drop(request):
    """For a clock that somebody has forgotten to stop"""
    if running := _asked_clock(request):
        running.delete()
        messages.info(request, say("The clock is stopped, and no hours were entered."))
    return _back(request, running)


@require_safe
def clock(request):
    return _clock_page(request)


def _clock_page(request, reasons=()):
    return render(request, "hours/clock.html", {"reasons": reasons}, status=422 if reasons else 200)


# The week sheet


def week(request):
    monday = monday_of(request.POST.get("day") or request.GET.get("day"))
    if request.method != "POST":
        return _week_page(request, Sheet(request.user, monday).show())
    dates = Sheet(request.user, monday).dates
    typed = read_cells(request.POST, dates)
    seen = read_seen(request.POST.get("seen", ""), typed)
    reasons, wrong, row_form = [], (), RowForm()
    try:
        with transaction.atomic():
            sheet = Sheet(request.user, monday)
            action = request.POST.get("do", "save")
            if action == "last-week":
                if not sheet.add_last_week():
                    messages.info(request, say("There are no other tasks in the week before."))
            elif action.startswith("drop-") and action[5:].isdecimal() and len(action) < 24:
                sheet.drop(int(action[5:]))
            else:
                # Also "save" adds the row, if a number was typed: so it isn't lost.
                if action == "add-row" or request.POST.get("task_number", "").strip():
                    row_form = RowForm(request.POST)
                    if not row_form.is_valid():
                        raise Refused(*((None, reason) for reason in row_form.reasons()))
                    sheet.add_task(row_form.cleaned_data["task_number"])
                if action != "add-row":
                    count = sheet.save(typed, seen)
                    messages.success(
                        request, say("Saved.") if count else say("Nothing was changed.")
                    )
    except Refused as refusal:
        reasons = _reasons(refusal)
        wrong = {key for key, _ in refusal.reasons if key}
        if wrong:
            reasons.insert(0, say("Nothing is saved yet."))
    else:
        if action == "save":
            return redirect(f"/week?day={monday.isoformat()}")
        row_form = RowForm()
    # What was typed and isn't saved stays on the page.
    sheet = Sheet(request.user, monday).show(typed, seen, wrong)
    if not reasons and not sheet.typed_in:
        return redirect(f"/week?day={monday.isoformat()}")
    return _week_page(request, sheet, reasons, row_form)


def _week_page(request, sheet, reasons=(), row_form=None):
    given_back = request.user.months.filter(handed_in_at=None).exclude(reason="")
    return _page(
        request,
        "week",
        "week",
        422 if reasons else 200,
        sheet=sheet,
        row_form=row_form or RowForm(),
        given_back=given_back.select_related("judge"),
        reasons=reasons,
    )


# Months


@require_safe
def months(request):
    person = request.user
    if number := request.GET.get("person"):  # the administrator looks at those of others
        require_admin(request.user)
        if not (number.isascii() and number.isdigit() and len(number) < 19):
            raise Http404
        person = get_object_or_404(User, pk=number)
    return _months_page(request, person)


def _months_page(request, person, reasons=()):
    return _page(
        request,
        "months",
        "months",
        422 if reasons else 200,
        person=person,
        own=person == request.user,
        rows=months_of(person),
        reasons=reasons,
    )


def hand_in_month(request, name):
    if request.method != "POST":
        return redirect("months")
    match = re.fullmatch(r"([0-9]{4})-(0[1-9]|1[0-2])", name)
    if not match or match[1] in ("0000", "9999"):
        raise Http404
    first = date(int(match[1]), int(match[2]), 1)
    try:
        with transaction.atomic():
            hand_in(request.user, first)
    except Refused as refusal:
        return _months_page(request, request.user, _reasons(refusal))
    messages.success(request, say("{first} is handed in.", first=month_text(first)))
    return redirect("months")


@require_safe
def approvals(request):
    require_manager(request.user)
    return _approvals_page(request)


def _approvals_page(request, reasons=(), wrong=None):
    waiting = to_be_judged_by(request.user)
    due = Due({month.user_id for month in waiting})
    for month in waiting:
        entries = Entry.objects.filter(
            user=month.user, day__range=(month.first, last_of(month.first))
        )
        worked = sum(entries.values_list("minutes", flat=True))
        seen = entries_seen_by(request.user) & entries
        month.entries = list(seen.select_related("task", "kind").order_by("day", "pk"))
        month.worked = show(worked)
        elsewhere = worked - sum(entry.minutes for entry in month.entries)
        month.elsewhere = show(elsewhere) if elsewhere else ""
        month.due = show(due.in_month(month.user_id, month.first))
        month.wrong = month.pk == wrong
    return _page(
        request, "approve", "approve", 422 if reasons else 200, waiting=waiting, reasons=reasons
    )


def judge(request, pk, approved):
    if request.method != "POST":
        return redirect("approve")
    try:
        with transaction.atomic():
            require_manager(request.user)
            month = next((m for m in to_be_judged_by(request.user) if m.pk == pk), None)
            if month is None:
                own = request.user.months.filter(pk=pk).exists() and not request.user.is_admin
                raise PermissionDenied(
                    say("Nobody can approve or give back their own month.")
                    if own
                    else say("This month isn't handed in any more, or you can't approve it.")
                )
            if request.POST.get("round", str(month.round)) != str(month.round):
                raise Refused(
                    (
                        None,
                        say(
                            "This month was given back and handed in again since. Look at it again."
                        ),
                    )
                )
            if approved:
                approve(request.user, month)
            else:
                give_back(request.user, month, request.POST.get("reason", "").strip()[:2000])
    except Refused as refusal:
        return _approvals_page(request, _reasons(refusal), wrong=pk)
    done = "approved" if approved else say("given back")
    messages.success(
        request,
        say(
            "{first} of {name} is {done}.",
            first=month_text(month.first),
            name=month.user.name,
            done=done,
        ),
    )
    return redirect("approve")


@require_safe
def missing(request):
    require_manager(request.user)
    first = last_month()
    rows = [(p, show(worked), show(due)) for p, worked, due in not_handed_in(first)]
    return _page(request, "missing", "missing", first=first, rows=rows)


# Reports


def _report(request):
    """The form and the report that comes out, None if something is wrong with the form"""
    standard = {
        "from": this_month().isoformat(),
        "to": timezone.localdate().isoformat(),
        "rows": "person",
        "across": "project",
    }
    names = standard.keys() & request.GET.keys()
    # Without a period it is about all hours. The first time it is about the present month.
    entries = {name: request.GET.get(name, "") for name in standard} if names else standard
    for name in ("rows", "across"):
        entries[name] = entries[name] or standard[name]
    form = ReportForm(entries)
    if not form.is_valid():
        return form, None
    values = form.cleaned_data
    report = Report(request.user, values["rows"], values["across"], values["from"], values["to"])
    report.corner = dict(DIMENSIONS)[values["rows"]].capitalize()
    report.csv = "/hours.csv?" + urlencode(entries)
    return form, report


@require_safe
def hours(request):
    form, report = _report(request)
    return _page(
        request,
        "report",
        "report",
        200 if report else 422,
        form=form,
        report=report,
        reasons=form.reasons(),
    )


@require_safe
@in_english
def hours_file(request):
    form, report = _report(request)
    if report is None:
        return _page(request, "report", "report", 422, form=form, reasons=form.reasons())
    answer = HttpResponse(
        content_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="hours.csv"'},
    )
    answer.write("\ufeff")  # as in tasks.list_views
    csv.writer(answer).writerows(
        [harmless(text) for text in row] for row in report.as_table(report.corner)
    )
    return answer


@require_safe
def time_history(request):
    """What managers have done with the hours of others; with ?own=1 also what everybody has done
    with their own."""
    require_manager(request.user)
    changes = EntryChange.objects.filter(project__in=managed_projects(request.user))
    own = request.GET.get("own") == "1"
    if not own:
        changes = changes.exclude(person=F("user"))
    pages = Paginator(changes.select_related("user", "person", "project"), 200)
    page = pages.get_page(request.GET.get("page"))
    return _page(request, "history", "history", changes=page, own=own)


# For the administrator


def work_kinds(request):
    require_admin(request.user)
    form = KindForm(request.POST or None)
    if request.method == "POST":
        with transaction.atomic():
            saved = form.save() if form.is_valid() else None
        if saved:
            messages.success(request, say("The kind of work “{saved}” is saved.", saved=saved))
            return redirect("work-kinds")
    return _kinds_page(request, form, form.reasons())


def _kinds_page(request, form, reasons):
    kinds = WorkKind.objects.filter(active=True)
    status = 422 if reasons else 200
    return _page(request, "kinds", "kinds", status, form=form, kinds=kinds, reasons=reasons)


def remove_kind(request, pk):
    require_admin(request.user)
    if request.method != "POST":
        return redirect("work-kinds")
    with transaction.atomic():
        kind = get_object_or_404(WorkKind, pk=pk)
        others = WorkKind.objects.filter(active=True).exclude(pk=pk).exists()
        if others:
            kind.active = False
            kind.save()
    if not others:
        reason = say("At least one kind of work is needed. Add another one first.")
        return _kinds_page(request, KindForm(), [reason])
    return redirect("work-kinds")


def save_week_hours(request, pk):
    require_admin(request.user)
    if request.method != "POST":
        return redirect("people")
    form = WeekHoursForm(request.POST)
    with transaction.atomic():
        person = get_object_or_404(User, pk=pk)
        if form.is_valid():
            WeekHours.objects.update_or_create(
                user=person,
                valid_from=form.cleaned_data["valid_from"],
                defaults={"minutes": form.cleaned_data["week_hours"]},
            )
    if form.errors:
        return people_page(request, form.reasons(), {pk: request.POST})
    values = form.cleaned_data
    messages.success(
        request,
        say(
            "{name}: {week_hours} hours per week from {valid_from} on.",
            name=person.name,
            week_hours=show(values["week_hours"]),
            valid_from=values["valid_from"],
        ),
    )
    return redirect("people")


@require_POST
def remove_week_hours(request, pk, setting):
    require_admin(request.user)
    with transaction.atomic():
        get_object_or_404(WeekHours, user=pk, pk=setting).delete()
    return redirect("people")
