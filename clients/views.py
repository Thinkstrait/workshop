"""The pages for clients. What is on them comes from clients.access."""

from django.contrib import messages
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_safe

from approvals.models import ApprovalFile
from approvals.services import answer as answer_approval
from approvals.services import prepare
from documents.services import note_downloads
from money.pdf import pdf_of
from tasks.milestones import states_of
from tasks.models import Task
from tasks.services import Refused
from workshop.says import say
from workshop.uploads import files_go_too

from . import services
from .access import (
    approvals_of,
    open_room,
    projects_of,
    reports_of,
    simple_status,
    waiting_approvals,
    with_acceptance,
)
from .forms import AnswerForm, NotAcceptForm, RateForm, ReportForm
from .models import Acceptance


def _only_clients(user):
    if not user.is_client:
        raise Http404


def saved_file(file, name):
    """Always saved, never shown: a file could contain a page with scripts."""
    try:
        content = file.open("rb")
    except FileNotFoundError:
        raise Http404 from None
    return FileResponse(
        content, as_attachment=True, filename=name, content_type="application/octet-stream"
    )


def _render(request, name, context, reasons=()):
    context = {"reasons": reasons, **context}
    return render(request, f"clients/{name}.html", context, status=422 if reasons else 200)


def _reasons(refusal):
    return list(dict.fromkeys(reason for _, reason in refusal.reasons))


# Everything at a glance


@require_safe
def home(request):
    if not request.user.is_client:
        return redirect("home")
    projects, reports = list(projects_of(request.user)), list(reports_of(request.user))
    for report in reports:
        report.status = simple_status(report.task.status)
    asked, answered = waiting_approvals(request.user)
    return _render(
        request,
        "home",
        {
            "projects": projects,
            "reports": reports,
            "asked": asked,
            "answered": answered,
            "finished": _to_accept(request.user, projects),
        },
    )


def _to_accept(user, projects):
    """What is finished and neither accepted nor refused: [(project, thing, whether a task, name)]"""
    rows = []
    for project in projects:
        if project.archived:
            continue
        room = open_room(user, project.key)
        for name, things in (
            ("task", room.finished_tasks().select_related("client_report")),
            ("milestone", room.finished_milestones()),
        ):
            for one in with_acceptance(things, name):
                if not one.acceptance or one.acceptance.state == Acceptance.State.WAITING:
                    rows.append((project, one, name == "task", services.name_of(one)))
    return rows


# A project


def project(request, key):
    _only_clients(request.user)
    return _project_page(request, open_room(request.user, key))


def _project_page(request, room, form=None):
    milestones = with_acceptance(room.milestones(), "milestone")
    states = states_of(milestones)
    for one in milestones:
        one.percent, one.finished = states[one.pk].percent, one.closed
    tasks = with_acceptance(room.tasks().select_related("status"), "task")
    for one in tasks:
        one.simple, one.finished = simple_status(one.status), one.status.finished
    return _render(
        request,
        "project",
        {
            "project": room.project,
            "door": room.door,
            "milestones": milestones,
            "documents": room.documents(),
            "invoices": room.invoices(),
            "tasks": tasks,
            "form": form or ReportForm(),
        },
        form.reasons() if form else (),
    )


def new_report(request, key):
    _only_clients(request.user)
    if request.method != "POST":
        return redirect("client-project", key)
    room = open_room(request.user, key)
    room.require_open()
    form = ReportForm(request.POST, request.FILES)
    if form.is_valid():
        with files_go_too() as files, transaction.atomic():
            open_room(request.user, key)  # they could have been removed by now
            report = services.make_report(room.project, request.user, form.cleaned_data, files)
        messages.success(request, say("Thank you, we have got your report."))
        return redirect("client-report", report.pk)
    return _project_page(request, room, form)


@require_safe
def document(request, key, number):
    _only_clients(request.user)
    with transaction.atomic():
        room = open_room(request.user, key)
        found = next((one for one in room.documents() if one.pk == number), None)
        if found is None:
            raise Http404
        answer = saved_file(found.valid.file, found.valid.name)
        if request.method == "GET":
            note_downloads(request.user, [found.valid])
    return answer


@require_safe
def invoice(request, key, number):
    _only_clients(request.user)
    room = open_room(request.user, key)
    found = next((one for one, _ in room.invoices() if one.number == number), None)
    if found is None:
        raise Http404
    return HttpResponse(
        pdf_of(found),
        content_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{found.number}.pdf"'},
    )


# Their reports


def _own_report(user, pk):
    _only_clients(user)
    return get_object_or_404(reports_of(user), pk=pk)


def report(request, pk):
    return _report_page(request, _own_report(request.user, pk))


def report_context(report, user=None):
    """Also for the page with the secret link. user: the client who is signed in"""
    task = report.task
    with_acceptance([task], "task")
    return {
        "report": report,
        "project": report.project,
        "status": simple_status(task.status),
        "comments": services.comments_for(task, user),
        "photos": task.attachments.filter(added_by=report.user),
        "can_answer": not (report.project.archived or task.project.archived),
    }


def _report_page(request, report, form=None, reasons=()):
    task = report.task
    task.finished = task.status.finished
    return _render(
        request,
        "report",
        report_context(report, request.user) | {"form": form or AnswerForm(), "one": task},
        reasons or (form.reasons() if form else ()),
    )


def answer_report(request, pk):
    found = _own_report(request.user, pk)
    if request.method != "POST":
        return redirect("client-report", pk)
    form = AnswerForm(request.POST)
    if not form.is_valid():
        return _report_page(request, found, form)
    with transaction.atomic():
        found = _own_report(request.user, pk)
        services.answer(found, form.cleaned_data["answer"])
    return redirect("client-report", pk)


@require_safe
def report_photo(request, pk, photo):
    found = _own_report(request.user, pk)
    one = get_object_or_404(found.task.attachments, pk=photo, added_by=found.user)
    return saved_file(one.file, one.name)


# Accepting what is finished


def _open_thing(user, key, kind, pk):
    """(room, {"task": it} or {"milestone": it}). kind: tasks or milestones"""
    _only_clients(user)
    room = open_room(user, key)
    if kind == "milestones":
        return room, {"milestone": get_object_or_404(room.milestones(), pk=pk)}
    own = reports_of(user).filter(project=room.project).values("task")
    seen = Task.objects.filter(pk__in=room.tasks().values("pk")) | Task.objects.filter(pk__in=own)
    found = seen.select_related("project", "status", "stretch", "milestone").distinct()
    return room, {"task": get_object_or_404(found, pk=pk)}


@require_safe
def thing(request, key, kind, pk):
    room, about = _open_thing(request.user, key, kind, pk)
    return _thing_page(request, room, about)


def _thing_page(request, room, about, reasons=()):
    ((name, one),) = about.items()
    with_acceptance([one], name)
    if name == "task":
        report = getattr(one, "client_report", None)
        if report and report.user_id == request.user.pk:
            return _report_page(request, _own_report(request.user, report.pk), reasons=reasons)
        one.finished, status = one.status.finished, simple_status(one.status)
        context = {"status": status, "comments": services.comments_for(one, request.user)}
    else:
        one.finished = one.closed
        context = {"status": "done" if one.closed else say("in work"), "comments": []}
        refused = one.acceptances.filter(state=Acceptance.State.REFUSED).select_related("user")
        context["refused"] = refused
    return _render(
        request,
        "thing",
        {"project": room.project, "one": one, "is_task": name == "task", **context},
        reasons,
    )


def act_on_thing(request, key, kind, pk, action):
    """What the client says to something that is finished: accept, not-accept or rate"""
    room, about = _open_thing(request.user, key, kind, pk)
    if request.method != "POST":
        return redirect("client-thing", key, kind, pk)
    form = {"not-accept": NotAcceptForm, "rate": RateForm}.get(action)
    form = form and form(request.POST)
    if form and not form.is_valid():
        return _thing_page(request, room, about, form.reasons())
    try:
        with transaction.atomic():
            room, about = _open_thing(request.user, key, kind, pk)
            room.require_open()
            one = services.present(room, **about)
            if action == "accept":
                services.accept(one, request.user)
                text = say("Thank you. It is accepted.")
            elif action == "not-accept":
                services.refuse(one, request.user, form.cleaned_data["what_is_wrong"])
                text = say("It is open again, and we know what is wrong.")
            else:
                values = form.cleaned_data
                services.rate(one, request.user, values["stars"], values["stars_text"])
                text = say("Thank you for the stars.")
    except Refused as refusal:
        room, about = _open_thing(request.user, key, kind, pk)
        return _thing_page(request, room, about, _reasons(refusal))
    messages.success(request, text)
    return redirect("client-thing", key, kind, pk)


# Decisions


def _own_approval(user, pk):
    _only_clients(user)
    found = approvals_of(user).select_related("project", "task__project")
    return get_object_or_404(found.prefetch_related("files", "votes__user"), pk=pk)


def approval(request, pk):
    found, reasons = _own_approval(request.user, pk), ()
    if request.method == "POST":
        try:
            with transaction.atomic():
                found = _own_approval(request.user, pk)
                agreed = request.POST.get("answer") == "agree"
                reason = request.POST.get("refuse_reason", "").strip()
                answer_approval(found, request.user, agreed, reason)
        except Refused as refusal:
            found, reasons = _own_approval(request.user, pk), _reasons(refusal)
        else:
            messages.success(request, say("Thank you for your answer."))
            return redirect("client-approval", pk)
    return _render(
        request,
        "approval",
        {"project": found.project, "approval": prepare(found, request.user), "for_client": True},
        reasons,
    )


@require_safe
def approval_file(request, pk, file):
    found = _own_approval(request.user, pk)
    one = get_object_or_404(ApprovalFile, approval=found, pk=file)
    return saved_file(one.file, one.name)
