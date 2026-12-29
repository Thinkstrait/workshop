"""The page with the stretches and the store of a project, and the days of the running stretch."""

from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST, require_safe

from projects.access import open_project
from workshop.says import say

from .changing import change_task
from .forms import StretchForm
from .models import Task
from .services import Refused, delete_stretch, finish_stretch, put_before, start_stretch
from .stretches import (
    as_average,
    average_of,
    open_points_by_day,
    points_in,
    running_in,
    too_much,
)
from .telling import tell_notes


def _store(project):
    """What nobody has planned yet and still has to be done, what comes next first."""
    tasks = project.tasks.open().filter(stretch=None)
    return tasks.select_related("status", "type", "assignee", "team").order_by("store_place", "pk")


def stretches(request, key):
    project, rights = open_project(request.user, key)
    form = None
    if request.method == "POST":
        rights.require_manage()
        with transaction.atomic():
            form = StretchForm(request.POST, project=project)
            saved = form.save() if form.is_valid() else None
        if saved:
            messages.success(request, say("The stretch “{saved}” is planned.", saved=saved))
            return redirect("stretches", project.key)
    return _page(request, project, rights, form)


def _page(request, project, rights, form=None, reasons=()):
    running = running_in(project)
    found = list(project.stretches.prefetch_related("tasks__status"))
    finished = [stretch for stretch in found if stretch.is_finished]
    # What is worked on and planned first, then back into the past.
    ordered = [stretch for stretch in found if not stretch.is_finished] + finished[::-1]
    for stretch in ordered:
        stretch.sum = points_in(stretch)
        stretch.warning = too_much(stretch)
        stretch.can_start = rights.manage and stretch.is_planned and not running
        stretch.can_finish = rights.manage and stretch.is_running
        stretch.in_order = sorted(stretch.tasks.all(), key=lambda t: (t.store_place, t.pk))
    store = list(_store(project))
    reasons = reasons or (form.reasons() if form else [])
    return render(
        request,
        "tasks/stretches.html",
        {
            "project": project,
            "rights": rights,
            "form": form or StretchForm(project=project),
            "stretches": ordered,
            "choices": [stretch for stretch in ordered if not stretch.is_finished],
            "running": running,
            "average": as_average(average_of(project)),
            "store": store,
            "store_points": sum(task.points or 0 for task in store),
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


def _open_stretch(request, key, pk):
    project, rights = open_project(request.user, key)
    rights.require_manage()
    return project, rights, get_object_or_404(project.stretches.select_related("project"), pk=pk)


def edit(request, key, pk):
    """The name and the days, as long as it isn't finished."""
    project, rights, stretch = _open_stretch(request, key, pk)
    if stretch.is_finished:
        raise Http404
    form = StretchForm(request.POST or None, project=project, stretch=stretch)
    if request.method == "POST":
        with transaction.atomic():
            project, rights, stretch = _open_stretch(request, key, pk)
            form = StretchForm(request.POST, project=project, stretch=stretch)
            if stretch.is_finished:
                raise Http404
            saved = form.save() if form.is_valid() else None
        if saved:
            messages.success(request, say("The stretch “{saved}” is saved.", saved=saved))
            return redirect("stretches", project.key)
    return render(
        request,
        "tasks/edit_stretch.html",
        {
            "project": project,
            "rights": rights,
            "stretch": stretch,
            "form": form,
            "reasons": form.reasons(),
        },
        status=422 if form.errors else 200,
    )


@require_POST
def start(request, key, pk):
    try:
        with transaction.atomic():
            project, rights, stretch = _open_stretch(request, key, pk)
            start_stretch(stretch)
    except Refused as refusal:
        return _refused(request, key, refusal)
    messages.success(
        request,
        say(
            "“{stretch}” is running, with {planned}.",
            stretch=stretch,
            planned=_points(stretch.planned),
        ),
    )
    return redirect("stretches", project.key)


@require_POST
def finish(request, key, pk):
    try:
        with transaction.atomic():
            project, rights, stretch = _open_stretch(request, key, pk)
            following, left = finish_stretch(stretch, request.user)
    except Refused as refusal:
        return _refused(request, key, refusal)
    messages.success(
        request,
        say(
            "“{stretch}” is finished: {finished} done.",
            stretch=stretch,
            finished=_points(stretch.finished),
        ),
    )
    if left:
        where = (
            say("are now in “{following}”", following=following)
            if following
            else say("lie at the top of the store")
        )
        messages.info(
            request, say("Tasks that are still open and {where}: {left}.", where=where, left=left)
        )
    if warning := too_much(following):
        messages.info(request, warning)
    return redirect("stretches", project.key)


@require_POST
def delete(request, key, pk):
    try:
        with transaction.atomic():
            project, rights, stretch = _open_stretch(request, key, pk)
            delete_stretch(stretch, request.user)
    except Refused as refusal:
        return _refused(request, key, refusal)
    messages.success(request, say("The stretch “{stretch}” is deleted.", stretch=stretch))
    return redirect("stretches", project.key)


def _points(number):
    return say(f"{{number}} point{'' if number == 1 else 's'}", number=number)


def _refused(request, key, refusal):
    reasons = list(dict.fromkeys(reason for _, reason in refusal.reasons))
    return _page(request, *open_project(request.user, key), reasons=reasons)


# The store


@require_POST
@transaction.atomic
def up(request, key, number):
    project, rights = open_project(request.user, key)
    rights.require_work()
    above = None
    for task in _store(project):
        if task.pk == number:
            if above:
                put_before(task, above, "store_place")
            break
        above = task
    return redirect(f"/p/{project.key}/stretches#store-{number}")


@require_POST
def put(request, key, number):
    """From the store into a stretch"""
    version = request.POST.get("version", "")
    try:
        with transaction.atomic():
            project, rights = open_project(request.user, key)
            get_object_or_404(Task, project=project, pk=number)
            outcome = change_task(
                request.user,
                number,
                {"stretch": request.POST.get("stretch", "")},
                int(version) if version.isdigit() else None,
                page="page",
            )
    except Refused as refusal:
        return _refused(request, key, refusal)
    tell_notes(request, outcome.notes)
    # Back to where the person was, or to the top when there is a message.
    return redirect(f"/p/{project.key}/stretches{'' if outcome.notes else '#store'}")


@require_safe
def days(request, key):
    project, rights = open_project(request.user, key)
    running = running_in(project)
    return render(
        request,
        "tasks/stretch_days.html",
        {
            "project": project,
            "rights": rights,
            "stretch": running,
            "days": open_points_by_day(running) if running else [],
        },
    )
