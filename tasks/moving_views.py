"""Moving a task to another project: first the page that says what gets lost, then it is done."""

from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render

from workshop.says import say

from . import moving
from .changing import open_task
from .forms import MoveForm
from .services import Refused
from .telling import tell_moved
from .views import task_page


def move(request, number):
    if request.method != "POST":
        return redirect("task", number)
    form, reasons = None, []
    try:
        with transaction.atomic():
            task, rights = open_task(request.user, number)
            rights.require_manage()
            form = MoveForm(request.POST, projects=moving.targets(request.user, task))
            if form.is_valid():
                plan = moving.plan_for(task, form.cleaned_data["move_project"], request.user)
                seen = request.POST.get("seen")
                if seen == plan.fingerprint:
                    moved = moving.move(plan, request.user)
                    messages.success(
                        request,
                        say("Task {number} is in {target} now.", number=number, target=plan.target),
                    )
                    tell_moved(request, moved)
                    return redirect("task", number)
                if seen is not None:
                    reasons = [
                        say(
                            "Not moved yet: something has changed since you opened this page. Please read again what gets lost."
                        )
                    ]
                return render(
                    request,
                    "tasks/move.html",
                    {
                        "task": task,
                        "project": task.project,
                        "plan": plan,
                        "reasons": reasons,
                    },
                    status=409 if reasons else 200,
                )
    except Refused as refusal:
        for name, reason in refusal.reasons:
            form.add_error(name if name in form.fields else None, reason)
    task, rights = open_task(request.user, number)
    return task_page(request, task, rights, move_form=form, reasons=form.reasons())
