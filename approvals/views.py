"""Asking and answering on the page of a task. Clients answer on their own page, see clients.views."""

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST, require_safe

from clients.views import saved_file
from tasks.changing import open_task
from tasks.services import Refused
from tasks.views import task_page
from workshop.says import say
from workshop.uploads import files_go_too

from . import services
from .forms import AskForm


def _back(number):
    return redirect(f"/t/{number}#approvals")


def ask(request, number):
    if request.method != "POST":
        return redirect("task", number)
    task, rights = open_task(request.user, number)
    rights.require_work()
    form = AskForm(request.POST, request.FILES, project=task.project)
    if form.is_valid():
        try:
            with files_go_too() as files, transaction.atomic():
                task, rights = open_task(request.user, number)  # it can be different by now
                rights.require_work()
                services.ask(task, request.user, form.cleaned_data, files)
        except Refused as refusal:
            for field, reason in refusal.reasons:
                form.add_error(field, reason)
    if form.errors:
        return task_page(request, task, rights, ask_form=form, reasons=form.reasons())
    return _back(number)


def _act(request, number, pk, do):
    """do: a function that gets the approval and the rights of the person"""
    try:
        with transaction.atomic():
            task, rights = open_task(request.user, number)
            approval = get_object_or_404(
                task.approvals.select_related("task__project", "project"), pk=pk
            )
            do(approval, rights)
    except Refused as refusal:
        task, rights = open_task(request.user, number)
        reasons = [reason for _, reason in refusal.reasons]
        return task_page(request, task, rights, reasons=reasons)
    return _back(number)


@require_POST
def answer(request, number, pk):
    def do(approval, rights):
        rights.require_open()
        agreed = request.POST.get("answer") == "agree"
        reason = request.POST.get("refuse_reason", "").strip()
        services.answer(approval, request.user, agreed, reason)

    return _act(request, number, pk, do)


@require_POST
def drop_condition(request, number, pk):
    def do(approval, rights):
        rights.require_manage()
        services.drop_condition(approval, request.user)
        messages.success(request, say("The task can be finished without it now."))

    return _act(request, number, pk, do)


@require_safe
def file(request, number, pk, file):
    task, _ = open_task(request.user, number)
    approval = get_object_or_404(task.approvals, pk=pk)
    one = get_object_or_404(approval.files, pk=file)
    return saved_file(one.file, one.name)
