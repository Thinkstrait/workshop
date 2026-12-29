"""The list of things for the administrator, what is reserved for a task, and the calendar"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from people.views import require_admin
from projects.access import visible_projects
from projects.models import OF_LISTED, Holiday
from projects.workdays import weekdays
from tasks.changing import open_task
from tasks.services import Refused
from tasks.views import task_page
from workshop.months import around, days_of, first_of, in_weeks, last_of
from workshop.says import say

from . import services
from .days import one_day_each
from .forms import ReservationForm, ThingForm
from .models import Reservation, Thing


def _explain(form, refusal):
    for field, reason in refusal.reasons:
        form.add_error(field, reason)


def things(request):
    require_admin(request.user)
    form = ThingForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        saved = None
        try:
            with transaction.atomic():
                if form.is_valid():
                    saved = services.save_thing(**form.cleaned_data)
        except Refused as refusal:
            _explain(form, refusal)
        if saved:
            messages.success(
                request, say("Saved: {how_many} × “{saved}”.", how_many=saved.how_many, saved=saved)
            )
            return redirect("things")
    return render(
        request,
        "things/things.html",
        {"form": form, "things": Thing.objects.all(), "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )


# On a task


def reserve(request, number):
    if request.method != "POST":
        return redirect("task", number)
    form = ReservationForm(request.POST)
    try:
        with transaction.atomic():
            task, rights = open_task(request.user, number)
            rights.require_work()
            if form.is_valid():
                values = form.cleaned_data
                services.reserve(request.user, task, values["thing"], values["from"], values["to"])
    except Refused as refusal:
        _explain(form, refusal)
    if form.errors:
        task, rights = open_task(request.user, number)
        return task_page(request, task, rights, thing_form=form, reasons=form.reasons())
    return redirect(f"/t/{number}#reservations")


def _open_reservation(request, number, pk):
    task, rights = open_task(request.user, number)
    rights.require_work()
    return get_object_or_404(task.reservations.select_related("task"), pk=pk)


@require_POST
@transaction.atomic
def remove(request, number, pk):
    _open_reservation(request, number, pk).delete()
    return redirect(f"/t/{number}#reservations")


@require_POST
@transaction.atomic
def keep(request, number, pk):
    services.keep(_open_reservation(request, number, pk))
    return redirect(f"/t/{number}#reservations")


# The calendar


@dataclass
class Day:
    day: date
    reservations: list
    free: bool
    holiday: str
    today: bool


@require_safe
def calendar(request):
    """Everybody sees when something is reserved, but for which task only who can see that."""
    first = first_of(request.GET.get("month"))
    last = last_of(first)
    seen = set(visible_projects(request.user).values_list("pk", flat=True))
    found = Reservation.objects.filter(task__project__is_template=False)
    found = found.select_related("thing", "task")
    by_day = defaultdict(list)
    for one in found.filter(first__lte=last, last__gte=first).order_by("thing__name", "pk"):
        one.hidden = one.task.project_id not in seen
        for day in one_day_each(max(one.first, first), min(one.last, last)):
            by_day[day].append(one)
    names = dict(Holiday.objects.filter(day__range=(first, last)).values_list("day", "name"))
    workdays, today = weekdays(), timezone.localdate()
    cells = [
        Day(day, by_day[day], not workdays.works(day), names.get(day, ""), day == today)
        for day in days_of(first)
    ]
    to_check = [
        one
        for one in found.filter(OF_LISTED, to_check=True, last__gte=today)
        if one.task.project_id in seen
    ]
    return render(
        request,
        "things/calendar.html",
        {
            **around(first),
            "weeks": in_weeks(first, cells),
            "things": Thing.objects.filter(how_many__gt=0),
            "to_check": to_check,
        },
    )
