"""The calendar: a month on a page, and everything of a person as a file for the phone."""

import re
from dataclasses import dataclass
from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone, translation
from django.utils.http import urlencode
from django.views.decorators.http import require_POST, require_safe

from custom.models import Status
from meetings.calendar import add_meeting, meetings_of
from people.models import User
from projects.access import open_project, own_projects, visible_projects, working_projects
from projects.models import LISTED, Holiday
from projects.workdays import workdays_of
from workshop.ics import CalendarFile, all_day
from workshop.months import around, days_of, first_of, in_weeks, last_of, name_of
from workshop.says import later, say

from .changing import move_task, open_task, over_free_days
from .fields import number_in
from .milestones import of_projects
from .models import Milestone, Task
from .services import Refused
from .telling import tell_moved, tell_notes

FAR = 100_000  # days; nobody can drag a task further


def _mine(user):
    """What is mine: the tasks that somebody has, the milestones of their projects and of their
    tasks."""
    tasks = Task.objects.visible_to(user).listed().filter(assignee=user)
    of_tasks = Milestone.objects.filter(pk__in=tasks.exclude(milestone=None).values("milestone"))
    return tasks, (of_projects(own_projects(user).filter(LISTED)) | of_tasks).distinct()


# The month


@dataclass
class Entry:
    task: Task = None
    milestone: Milestone = None
    begins: bool = False
    ends: bool = False
    movable: bool = False


@dataclass
class Day:
    day: date
    entries: list
    free: bool
    holiday: str
    today: bool


@require_safe
def month(request, key=None):
    project, rights = open_project(request.user, key) if key else (None, None)
    return _page(request, project, rights)


def _page(request, project, rights, reasons=()):
    first = first_of(request.GET.get("month"))
    last = last_of(first)
    if project:
        tasks, milestones = project.tasks.all(), of_projects([project])
    else:
        tasks, milestones = _mine(request.user)
    entries = {day: [] for day in days_of(first)}
    for milestone in milestones.filter(day__range=(first, last)):
        entries[milestone.day].append(Entry(milestone=milestone))
    movable = set(working_projects(request.user).values_list("pk", flat=True))
    tasks = tasks.filter(Q(start__range=(first, last)) | Q(due__range=(first, last)))
    for task in tasks.select_related("project", "status", "milestone").order_by("pk"):
        for day in sorted({task.start, task.due} - {None}):
            if day in entries:
                begins, ends = day == task.start, day == task.due
                can = task.project_id in movable
                entries[day].append(Entry(task, begins=begins, ends=ends, movable=can))

    names = dict(Holiday.objects.filter(day__range=(first, last)).values_list("day", "name"))
    workdays, today = project and workdays_of(project), timezone.localdate()
    cells = [
        Day(
            day=day,
            entries=those,
            free=not workdays.works(day) if workdays else day in names,
            holiday=names.get(day, ""),
            today=day == today,
        )
        for day, those in entries.items()
    ]
    return render(
        request,
        "calendar/month.html",
        {
            "project": project,
            "rights": rights,
            "address": f"/p/{project.key}/calendar" if project else "/calendar",
            **around(first),
            "weeks": in_weeks(first, cells),
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


@require_POST
def move(request, key=None):
    """Sent by calendar.js when a task is dropped on another day: "by" is the difference between
    the two days. The answer is the month as it is then."""
    data = request.POST
    by = re.fullmatch(r"-?[0-9]{1,6}", data.get("by", ""))
    try:
        with transaction.atomic():
            task, rights = open_task(request.user, number_in(data.get("number", "")) or 0)
            if key and task.project.key != key.upper():
                raise Http404
            rights.require_work()
            if not by or abs(int(by[0])) > FAR:
                raise Refused((None, say("This is not a number of days.")))
            days = int(by[0])
            if data.get("keys") == "1":
                days = over_free_days(task, days)
            seen = number_in(data.get("version", ""))
            wanted = {day + timedelta(days=days) for day in _days_of(task)}
            outcome = move_task(request.user, task, days, seen, page="calendar")
            now = _days_of(Task.objects.get(pk=task.pk))
    except OverflowError:
        return _refused(request, key, [say("It would be moved out of the calendar.")])
    except Refused as refusal:
        return _refused(request, key, list(dict.fromkeys(r for _, r in refusal.reasons)))
    tell_notes(request, outcome.notes)
    if set(now) != wanted:
        messages.info(
            request,
            say(
                "“{title}” is now from {now} to {now_2}: it keeps its working days, and free days are left out.",
                title=task.title,
                now=now[0],
                now_2=now[-1],
            ),
        )
    tell_moved(request, outcome.moved)
    month = first_of(request.GET.get("month"))
    query = urlencode({"month": name_of(month.year, month.month)})
    return redirect(f"/p/{key.upper()}/calendar?{query}" if key else f"/calendar?{query}")


def _days_of(task):
    return [day for day in (task.start, task.due) if day]


def _refused(request, key, reasons):
    project, rights = open_project(request.user, key) if key else (None, None)
    return _page(request, project, rights, reasons)


# For the phone


def address(request):
    person = request.user
    if request.method == "POST" or not person.calendar_secret:
        with transaction.atomic():
            person = User.objects.get(pk=person.pk)
            if request.method == "POST" or not person.calendar_secret:
                person.new_calendar_secret()
    if request.method == "POST":
        messages.success(
            request, later("This is the new address. The old one doesn't work any more.")
        )
        return redirect("calendar-address")
    full = request.build_absolute_uri(f"/calendar/{person.calendar_secret}.ics")
    return render(request, "calendar/address.html", {"address": full})


@login_not_required
@require_safe
def for_phone(request, secret):
    """Whoever knows the address gets it, without signing in: a phone can't do that."""
    person = get_object_or_404(User, calendar_secret=secret, is_active=True)
    # A phone doesn't say anything about languages: it is the one that the person has chosen.
    with translation.override(person.language or "en"):
        return _calendar_of(request, person)


def _calendar_of(request, person):
    tasks, milestones = _mine(person)
    tasks = tasks.exclude(status=Status.CANCELLED).exclude(start=None, due=None)
    file = CalendarFile(request)
    for task in tasks.select_related("project", "status").order_by("pk"):
        about = say(
            "Task {number}, {name}, {status}",
            number=task.pk,
            name=task.project.name,
            status=task.status,
        )
        when = all_day(task.start or task.due, task.due or task.start)
        file.add("task", task.pk, task.title, when, about, f"/t/{task.pk}", "TRANSP:TRANSPARENT")
    # A milestone of a hidden project can be there because of a task: then without its name.
    seen = set(visible_projects(person).values_list("pk", flat=True))
    for one in milestones.select_related("project"):
        about = one.project.name if one.project_id in seen else ""
        about = ", ".join(filter(None, (about, say("closed") if one.closed else say("open"))))
        when, path = all_day(one.day, one.day), f"/m/{one.pk}"
        file.add(
            "milestone",
            one.pk,
            say("Milestone: {one}", one=one),
            when,
            about,
            path,
            "TRANSP:TRANSPARENT",
        )
    for meeting in meetings_of(person):
        add_meeting(file, meeting)
    return file.answer("workshop.ics")
