"""Who has how much to do, and who can take on a task"""

from datetime import date, timedelta

from django import forms
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_safe

from hours.amounts import show
from people.models import Team, User
from projects.access import visible_projects
from projects.models import WORKING_ROLES
from skills.on_tasks import lacking
from tasks.changing import change_task, open_task
from tasks.services import Refused
from tasks.telling import tell_moved, tell_notes
from workshop.forms import BaseForm
from workshop.says import later

from .plan import Room, Work, cell_of, missing_in, monday_of, period_of

WEEKS = 12


class TeamForm(BaseForm):
    team = forms.ModelChoiceField(
        label=later("Team"),
        queryset=Team.objects.all(),
        required=False,
        empty_label=later("— all —"),
        error_messages={"invalid_choice": later("Team: choose one from the list.")},
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["team"].label_from_instance = lambda team: team.name


def _sees(user):
    """A function that says whether the user can see a task. Of the others only the hours are
    shown."""
    seen = set(visible_projects(user).values_list("pk", flat=True))
    return lambda task: task.project_id in seen


@require_safe
def workload(request):
    form = TeamForm(request.GET)
    people = User.objects.working()
    if form.is_valid() and (team := form.cleaned_data["team"]):
        people = team.people.filter(is_active=True)
    people = list(people)
    today = timezone.localdate()
    monday, sees = monday_of(today), _sees(request.user)
    weeks = [monday + timedelta(days=7 * i) for i in range(WEEKS)]
    work, room = Work(people, today), Room(people)
    rows = [
        {
            "person": person,
            "known": room.is_known(person.pk, weeks[-1]),
            "cells": [cell_of(person.pk, w, w + timedelta(days=6), work, room) for w in weeks],
        }
        for person in people
    ]
    unplanned = [
        {"task": task, "hidden": not sees(task), "missing": missing_in(task)}
        for task in sorted(work.unplanned, key=lambda task: (task.assignee.name, task.pk))
    ]
    return render(
        request,
        "workload/workload.html",
        {
            "form": form,
            "weeks": weeks,
            "rows": rows,
            "unplanned": unplanned,
            "reasons": form.reasons(),
        },
        status=422 if form.errors else 200,
    )


@require_safe
def week(request, pk, monday):
    """The tasks that make up one cell of the table"""
    try:
        first = date.fromisoformat(monday)
        last = first + timedelta(days=6)
    except (ValueError, OverflowError):
        raise Http404 from None
    if first.weekday() or first.isoformat() != monday:
        raise Http404
    person = get_object_or_404(User.objects.working(), pk=pk)
    cell = cell_of(person.pk, first, last, Work([person]), Room([person]))
    sees = _sees(request.user)
    shares = [
        {"task": task, "hidden": not sees(task), "share": show(minutes)}
        for task, minutes in sorted(cell.parts, key=lambda part: (-part[1], part[0].pk))
    ]
    return render(
        request,
        "workload/week.html",
        {"person": person, "cell": cell, "shares": shares},
    )


# "Who can do it?"


@require_safe
def who(request, number):
    return _who_page(request, *open_task(request.user, number))


def _who_page(request, task, rights, reasons=()):
    missing, rows, without = missing_in(task), [], []
    needed = list(task.needed_skills.select_related("skill"))
    if not missing:
        roles = dict(task.project.members.order_by().values_list("user", "role"))
        people = list(User.objects.working().filter(pk__in=roles))
        lacks = lacking(task, people)
        without = [person for person in people if lacks[person.pk]]
        people = [person for person in people if not lacks[person.pk]]
        first, last = period_of(task, timezone.localdate())
        work, room = Work(people, without=task.pk), Room(people)
        rows = [
            {
                "person": person,
                "cell": cell_of(person.pk, first, last, work, room),
                "known": room.is_known(person.pk, last),
                "can_work": roles[person.pk] in WORKING_ROLES,
                "away": room.is_away(person.pk, first, last),
            }
            for person in people
        ]
        rows.sort(key=lambda row: -(row["cell"].tenths - row["cell"].planned_minutes * 10))
    return render(
        request,
        "workload/who.html",
        {
            "task": task,
            "project": task.project,
            "rights": rights,
            "missing": missing,
            "needed": needed,
            "rows": rows,
            "without": without,
            "period": None if missing else period_of(task, timezone.localdate()),
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


def give(request, number, pk):
    """From the list to the task, as if somebody had chosen the person there"""
    if request.method != "POST":
        return redirect("who", number)
    version = request.POST.get("version", "")
    try:
        with transaction.atomic():
            outcome = change_task(
                request.user,
                number,
                {"assignee": str(pk)},
                int(version) if version.isdigit() else None,
                page="page",
            )
    except Refused as refusal:
        reasons = list(dict.fromkeys(reason for _, reason in refusal.reasons))
        return _who_page(request, *open_task(request.user, number), reasons)
    tell_notes(request, outcome.notes)
    tell_moved(request, outcome.moved)
    return redirect("task", number)
