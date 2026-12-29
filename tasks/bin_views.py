from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST, require_safe

from projects.access import open_project
from workshop.says import say

from . import bin
from .services import Refused
from .telling import tell_moved


@require_safe
def page(request, key):
    return _page(request, key)


def _page(request, key, reasons=()):
    project, rights = open_project(request.user, key)
    rights.require_reads_all()
    return render(
        request,
        "tasks/bin.html",
        {"project": project, "rights": rights, "tasks": bin.in_bin(project), "reasons": reasons},
        status=422 if reasons else 200,
    )


@require_POST
def bring_back(request, key, pk):
    try:
        with transaction.atomic():
            project, rights = open_project(request.user, key)
            rights.require_manage()
            binned = get_object_or_404(project.binned_tasks, pk=pk)
            task, moved, notes = bin.bring_back(binned, request.user)
    except Refused as refusal:
        return _page(request, key, [reason for _, reason in refusal.reasons])
    messages.success(
        request, say("Task {number} “{title}” is back.", number=task.pk, title=task.title)
    )
    for note in notes:
        messages.info(request, note)
    tell_moved(request, moved)
    return redirect("task", task.pk)
