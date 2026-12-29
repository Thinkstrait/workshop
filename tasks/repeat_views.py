"""The part of the page of a task about how it comes back"""

from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from workshop.says import later, say

from . import repeats
from .changing import open_task
from .forms import RepeatForm
from .services import Refused
from .views import task_page

STALE = later(
    "Not saved: somebody else has changed how this task comes back since you opened it. Now you see the present state."
)


def _place(number):
    return redirect(f"/t/{number}#repeat")


def _tell_made(request, made):
    for task in made:
        begins = task.start or task.due
        messages.success(
            request,
            say(
                "The next one is made: task {number}, it begins on {begins}.",
                number=task.pk,
                begins=begins,
            ),
        )


def save(request, number):
    if request.method != "POST":
        return redirect("task", number)
    form = None
    try:
        with transaction.atomic():
            task, rights = open_task(request.user, number)
            rights.require_work()
            form = RepeatForm(request.POST, task=task)
            valid = form.is_valid()
            seen = form.cleaned_data.get("repeat_version")
            if seen is not None and (not task.repeat or seen != task.repeat.version):
                return task_page(request, task, rights, reasons=[STALE], status=409)
            if valid:
                made = repeats.save_repeat(task, request.user, form.values())
    except Refused as refusal:
        for name, reason in refusal.reasons:
            form.add_error(name if name in form.fields else None, reason)
    if form.errors:
        task, rights = open_task(request.user, number)
        return task_page(request, task, rights, repeat_form=form, reasons=form.reasons())
    if made:
        _tell_made(request, made)
        return redirect("task", number)
    return _place(number)


@require_POST
def act(request, number, what):
    made = []
    with transaction.atomic():
        task, rights = open_task(request.user, number)
        rights.require_work()
        if task.repeat and what == "pause":
            repeats.pause(task.repeat)
        elif task.repeat and what == "resume":
            made = repeats.resume(task.repeat, request.user)
        elif task.repeat and what == "stop":
            repeats.stop(task.repeat)
    if made:
        _tell_made(request, made)
        return redirect("task", number)
    return _place(number)
