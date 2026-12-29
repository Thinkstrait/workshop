from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from projects.access import listed_projects, open_project
from tasks.services import ChangedMeanwhile, Refused
from workshop.says import later, say

from .figures import figures_of
from .forms import ReportForm
from .models import Colour, Report
from .portfolio import rows_of
from .services import change_report, delete_draft, new_report, publish, take_new_figures

STALE = later(
    "Not saved: this report has been changed since you opened it. Open it again to see its current state."
)


def _seen(project, rights):
    """The drafts are only for managers."""
    return project.reports.all() if rights.reads_all else project.reports.exclude(published_at=None)


def _open(user, key, pk):
    project, rights = open_project(user, key)
    return project, rights, get_object_or_404(_seen(project, rights), pk=pk)


def _render(request, name, project, rights, status=200, **more):
    context = {"project": project, "rights": rights} | more
    return render(request, f"reports/{name}.html", context, status=status)


@require_safe
def reports(request, key):
    project, rights = open_project(request.user, key)
    found = _seen(project, rights).select_related("written_by", "published_by")
    can_write = rights.manage and not project.is_template
    return _render(request, "reports", project, rights, reports=found, can_write=can_write)


def _save(user, form, save):
    """Writes what is in the form, with the function save(values), and publishes the report if this was
    asked for. Returns it, and what to answer if it was refused: (reasons, status)"""
    if not form.is_valid():
        return None, (form.reasons(), 422)
    try:
        with transaction.atomic():
            report = save(form.cleaned_data)
            if "publish" in form.data:
                publish(report, user)
    except ChangedMeanwhile:
        return None, ([STALE], 409)
    except Refused as refusal:
        for name, reason in refusal.reasons:
            form.add_error(name, reason)
        return None, (form.reasons(), 422)
    return report, None


def _saved(request, report):
    text = say("Saved as a draft.") if report.is_draft else say("The report is published.")
    messages.success(request, text)
    return redirect("report", report.project.key, report.pk)


def new(request, key):
    project, rights = open_project(request.user, key)
    rights.require_manage()
    if project.is_template:
        raise Http404
    if request.method == "POST":
        form = ReportForm(request.POST)
        report, refused = _save(
            request.user, form, lambda values: new_report(project, request.user, values)
        )
        if report:
            return _saved(request, report)
    else:
        form, refused = None, ((), 200)
    # Not saved: only to show the figures as they would be
    now = Report(project=project, **figures_of(project))
    last = project.reports.exclude(published_at=None).first()
    form = form or ReportForm(
        initial={
            "time": now.suggested_time,
            "money": now.suggested_money,
            "quality": last.quality if last else Colour.GREEN,
        }
    )
    reasons, status = refused
    return _render(request, "edit", project, rights, status, form=form, report=now, reasons=reasons)


def report(request, key, pk):
    project, rights, found = _open(request.user, key, pk)
    if request.method == "POST":
        rights.require_manage()
        form = ReportForm(request.POST)

        def save(values):
            again = get_object_or_404(project.reports, pk=pk)
            return change_report(again, values["version"], values)

        saved, refused = _save(request.user, form, save)
        if saved:
            return _saved(request, saved)
        reasons, status = refused
        found = get_object_or_404(project.reports, pk=pk)
    else:
        form, reasons, status = None, (), 200
    if not (found.is_draft and rights.manage):
        return _render(request, "report", project, rights, status, report=found, reasons=reasons)
    form = form or ReportForm(initial=vars(found))
    return _render(
        request, "edit", project, rights, status, form=form, report=found, reasons=reasons
    )


@require_POST
def new_figures(request, key, pk):
    with transaction.atomic():
        project, rights, found = _open(request.user, key, pk)
        rights.require_manage()
        if found.is_draft:
            take_new_figures(found)
            messages.success(request, say("The figures are those of now."))
    return redirect("report", project.key, pk)


@require_POST
def delete(request, key, pk):
    try:
        with transaction.atomic():
            project, rights, found = _open(request.user, key, pk)
            rights.require_manage()
            delete_draft(found)
    except Refused as refusal:
        reasons = [reason for _, reason in refusal.reasons]
        return _render(request, "report", project, rights, 422, report=found, reasons=reasons)
    messages.success(request, say("The draft is deleted."))
    return redirect("reports", project.key)


@require_safe
def portfolio(request):
    rows = rows_of(listed_projects(request.user))
    worst = request.GET.get("worst") == "1"
    order = {row.project.pk: place for place, row in enumerate(rows)}
    if worst:
        rows.sort(key=lambda row: row.worst_place)
    return render(
        request,
        "reports/portfolio.html",
        {
            "rows": [(row, order[row.project.pk]) for row in rows],
            "worst": worst,
            "today": timezone.localdate(),
        },
    )
