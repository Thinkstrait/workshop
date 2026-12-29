"""The pages about who is away: one's own days, everybody on one day, and what has to be approved."""

from datetime import date, timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from custom.models import read_day
from people.models import User
from people.views import people_page, require_admin
from protocol.book import note
from protocol.models import Kind as Entry
from tasks.services import Refused
from workshop.amounts import shortest
from workshop.says import say, word

from . import services
from .access import has_judge, judged_by, judges_any, sees_reason
from .days import shown, year_of, years_of
from .forms import AbsenceForm, HolidaysForm
from .models import Absence, State, Why


def _page(request, name, status=200, **more):
    """One of the pages that belong together: they have the same tabs."""
    entries = {"here": name, "judges": judges_any(request.user), **more}
    return render(request, f"absences/{name}.html", entries, status=status)


def _reasons(refusal):
    return list(dict.fromkeys(reason for _, reason in refusal.reasons))


def absences(request):
    form = AbsenceForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        try:
            with transaction.atomic():
                saved = (
                    services.enter(request.user, **form.cleaned_data) if form.is_valid() else None
                )
        except Refused as refusal:
            for field, reason in refusal.reasons:
                form.add_error(field, reason)
        if form.is_valid():
            messages.success(
                request,
                say("Entered: {why}, {days_text}.", why=word(saved.why), days_text=saved.days_text)
                + (
                    say(" It counts as soon as it is approved.")
                    if saved.state == State.WAITING
                    else ""
                ),
            )
            return redirect("absences")
    today = timezone.localdate()
    rows = list(request.user.absences.select_related("judge").order_by("-first", "-pk"))
    waits = any(row.state == State.WAITING for row in rows)
    holidays = [row for row in rows if row.why == Why.HOLIDAY and row.last.year > today.year]
    later = {n for row in holidays for n in range(row.first.year, row.last.year + 1)}
    later = sorted(n for n in later if n > today.year)
    return _page(
        request,
        "absences",
        422 if form.errors else 200,
        form=form,
        rows=rows,
        year=year_of(request.user, today.year),
        later_years=years_of([request.user], later).values(),
        whole=shown(int(request.user.holidays * 2)),
        nobody_judges=waits and not has_judge(request.user),
        reasons=form.reasons(),
    )


@require_POST
def remove(request, pk):
    with transaction.atomic():
        get_object_or_404(request.user.absences, pk=pk).delete()
    return redirect("absences")


# For the leads and the administrator


@require_safe
def requests(request):
    if not judges_any(request.user):
        raise PermissionDenied(say("Only the lead of a team or the administrator can do that."))
    return _requests_page(request)


def _waiting(user):
    found = Absence.objects.filter(state=State.WAITING, user__is_active=True)
    return judged_by(user, found).select_related("user")


def _requests_page(request, reasons=()):
    rows = list(_waiting(request.user))
    people = {row.user_id: row.user for row in rows}.values()
    numbers = {n for row in rows for n in range(row.first.year, row.last.year + 1)}
    years = years_of(list(people), numbers)
    for row in rows:
        row.years = [years[row.user_id, n] for n in range(row.first.year, row.last.year + 1)]
        others = (
            Absence.objects.counting()
            .between(row.first, row.last)
            .filter(user__is_active=True, user__teams__in=row.user.teams.all())
        )
        others = others.exclude(user=row.user).order_by()
        names = User.objects.filter(pk__in=others.values("user")).values_list("name", flat=True)
        row.also_away = ", ".join(names)
    return _page(request, "requests", 422 if reasons else 200, rows=rows, reasons=reasons)


def judge(request, pk, approved):
    if request.method != "POST":
        return redirect("absence-requests")
    try:
        with transaction.atomic():
            absence = get_object_or_404(Absence.objects.select_related("user"), pk=pk)
            if absence.user == request.user:
                raise PermissionDenied(say("Nobody can approve or refuse their own holiday."))
            if not judged_by(request.user, Absence.objects.filter(pk=pk)).exists():
                raise PermissionDenied(
                    say("Only the lead of one of their teams or the administrator can do that.")
                )
            services.judge(request.user, absence, approved)
    except Refused as refusal:
        return _requests_page(request, _reasons(refusal))
    done = "approved" if approved else "refused"
    messages.success(
        request,
        say(
            "The holiday of {name} ({days_text}) is {done}.",
            name=absence.user.name,
            days_text=absence.days_text,
            done=done,
        ),
    )
    return redirect("absence-requests")


def save_holidays(request, pk):
    require_admin(request.user)
    if request.method != "POST":
        return redirect("people")
    form = HolidaysForm(request.POST)
    with transaction.atomic():
        person = get_object_or_404(User, pk=pk)
        if form.is_valid():
            person.holidays = form.cleaned_data["holidays_per_year"]
            person.save(update_fields=["holidays"])
            text = say(
                "{person} has {holidays} days of holiday a year",
                person=person,
                holidays=shortest(person.holidays),
            )
            note(Entry.SETTINGS, request.user, text)
    if form.errors:
        return people_page(request, form.reasons(), {pk: request.POST.dict()})
    messages.success(
        request,
        say(
            "{name}: {holidays} holidays per year.",
            name=person.name,
            holidays=shown(int(person.holidays * 2)),
        ),
    )
    return redirect("people")


# Everybody on one day


@require_safe
def away(request):
    asked = request.GET.get("day", "").strip()
    raw = read_day(asked)
    day = date.fromisoformat(raw) if raw else timezone.localdate()
    reasons = [say("Day: enter a day like 2027-05-14.")] if asked and not raw else []
    known = sees_reason(request.user)
    people = {}  # one row for each person, also if both halves of the day have an entry
    found = Absence.objects.counting().between(day, day).filter(user__is_active=True)
    for absence in found.select_related("user").order_by("user__name", "user__email", "pk"):
        people.setdefault(absence.user, []).append(absence)
    rows = [
        {
            "person": person,
            "half": sum(one.halves for one in theirs) < 2,
            "why": say(" and ").join(dict.fromkeys(one.why for one in theirs))
            if known(person.pk)
            else "",
        }
        for person, theirs in people.items()
    ]
    return _page(
        request,
        "away",
        422 if reasons else 200,
        day=day,
        previous=day - timedelta(days=1) if day.toordinal() > 1 else None,
        next=day + timedelta(days=1) if day.year < 9999 else None,
        rows=rows,
        reasons=reasons,
    )
