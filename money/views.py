"""The pages about money. Each one begins with asking whether the person may see it: those of a
project are for its managers, the others for everybody who manages one, about these projects."""

from contextlib import nullcontext

from django.contrib import messages
from django.db import transaction
from django.db.models import Min
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_safe

from hours.models import Entry
from people.models import choice_labels
from people.views import require_admin
from projects.access import (
    managed_projects,
    open_project,
    require_manager,
    rights_in,
    visible_projects,
)
from projects.tree import as_tree
from tasks.services import Refused
from workshop.amounts import show_money
from workshop.says import say

from .budget import Overview, projects_inside
from .costs import Spent
from .forms import BudgetForm, CostForm, PaidForm, PeriodForm, RateForm
from .invoices import Proposal, cancel, issue, set_paid
from .models import BudgetLine, Invoice, Rate
from .pdf import pdf_of, title_of


def _explain(form, refusal):
    for name, reason in refusal.reasons:
        form.add_error(name if name in form.fields else None, reason)


def _writing(request):
    """Only what is sent needs the write lock."""
    return transaction.atomic() if request.method == "POST" else nullcontext()


def _open(request, key):
    project, rights = open_project(request.user, key)
    if request.method in ("GET", "HEAD"):  # also in the archive the managers can look at it
        rights.require_reads_all()
    else:
        rights.require_manage()
    return project, rights


# Rates


def rates(request):
    require_admin(request.user)
    form = RateForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        with transaction.atomic():
            saved = form.save() if form.is_valid() else None
        if saved:
            where = say(" in {key}", key=saved.project.key) if saved.project else ""
            messages.success(
                request,
                say(
                    "{name}{where}: {text} per hour from {valid_from} on.",
                    name=saved.user.name,
                    where=where,
                    text=saved.text,
                    valid_from=saved.valid_from,
                ),
            )
            return redirect("rates")
    rows, today, current = (
        list(Rate.objects.select_related("user", "project")),
        timezone.localdate(),
        set(),
    )
    labels = choice_labels({rate.user for rate in rows})
    for rate in rows:  # for each person and project the latest first
        rate.person = labels[rate.user_id]
        about = rate.user_id, rate.project_id
        rate.now = rate.valid_from <= today and about not in current
        if rate.now:
            current.add(about)
    return render(
        request,
        "money/rates.html",
        {"here": "rates", "form": form, "rates": rows, "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )


def remove_rate(request, pk):
    require_admin(request.user)
    if request.method == "POST":
        with transaction.atomic():
            get_object_or_404(Rate, pk=pk).delete()
    return redirect("rates")


# Other costs


def costs(request, key):
    with _writing(request):
        project, rights = _open(request, key)
        form = CostForm(request.POST if request.method == "POST" else None, project=project)
        if form.is_valid():
            form.save()
            return redirect("costs", project.key)
    return _costs_page(request, project, rights, form, form.reasons())


def _costs_page(request, project, rights, form, reasons):
    rows = list(project.costs.select_related("task", "line__invoice"))
    return render(
        request,
        "money/costs.html",
        {
            "project": project,
            "rights": rights,
            "form": form,
            "costs": rows,
            "sum": show_money(sum(cost.cents for cost in rows)),
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


def _open_cost(request, key, pk):
    """The project, the rights, the cost, and why it can't be changed, if so"""
    project, rights = _open(request, key)
    cost = get_object_or_404(project.costs.select_related("line__invoice"), pk=pk)
    reason = (
        say(
            "“{text}” is on the invoice {invoice}, so it can't be changed or deleted.",
            text=cost.text,
            invoice=cost.line.invoice,
        )
        if cost.line
        else ""
    )
    return project, rights, cost, reason


def edit_cost(request, key, pk):
    status = 200
    with _writing(request):
        project, rights, cost, reason = _open_cost(request, key, pk)
        if reason:
            return _costs_page(request, project, rights, CostForm(project=project), [reason])
        form = CostForm(
            request.POST if request.method == "POST" else None, project=project, cost=cost
        )
        if form.is_valid():
            if form.cleaned_data["version"] in (None, cost.version):
                form.save()
                return redirect("costs", project.key)
            form.add_error(
                None,
                say(
                    "Not saved: somebody has changed this cost since you opened it. Open it again to change it."
                ),
            )
            status = 409
    return render(
        request,
        "money/edit_cost.html",
        {"project": project, "rights": rights, "form": form, "reasons": form.reasons()},
        status=422 if form.errors and status == 200 else status,
    )


def delete_cost(request, key, pk):
    if request.method != "POST":
        return redirect("costs", key)
    with transaction.atomic():
        project, rights, cost, reason = _open_cost(request, key, pk)
        if reason:
            return _costs_page(request, project, rights, CostForm(project=project), [reason])
        cost.delete()
    return redirect("costs", project.key)


# The budget


def budget(request, key):
    with _writing(request):
        project, rights = _open(request, key)
        form = BudgetForm(request.POST if request.method == "POST" else None)
        if form.is_valid():
            form.save(project)
            return redirect(request.get_full_path())
    within, others = projects_inside(project, request.user)
    overviews = [(False, Overview([project]))]
    if within:
        overviews.append((True, Overview([project, *within])))
    with_inside = bool(within) and request.GET.get("with_inside") == "1"
    return render(
        request,
        "money/budget.html",
        {
            "project": project,
            "rights": rights,
            "form": form,
            "lines": project.budget_lines.all(),
            "with_inside": with_inside,
            "within": within,
            "others": others,
            "shown": overviews[with_inside][1],
            "other": overviews[not with_inside][1] if within else None,
            "reasons": form.reasons(),
        },
        status=422 if form.errors else 200,
    )


def remove_budget_line(request, key, pk):
    if request.method == "POST":
        with transaction.atomic():
            project, _ = _open(request, key)
            get_object_or_404(BudgetLine, project=project, pk=pk).delete()
    return redirect("budget", key)


# Invoices


def _first_day(project):
    """Of what isn't on an invoice yet"""
    hours = Entry.objects.filter(task__project=project, billed=None).aggregate(d=Min("day"))["d"]
    others = project.costs.filter(line=None).aggregate(d=Min("day"))["d"]
    return min(filter(None, (hours, others)), default=timezone.localdate().replace(day=1))


def new_invoice(request, key):
    """The proposal has an address of its own, so it can be loaded again. Issuing sends the same
    period, the lines that are ticked, and what the proposal was."""
    if request.method == "POST":
        return _issue(request, key)
    project, rights = _open(request, key)
    asked = "from" in request.GET or "to" in request.GET
    if not asked:
        today = timezone.localdate()
        first = min(_first_day(project), today)
        form = PeriodForm(initial={"from": first, "to": today})
        return _invoice_form(request, project, rights, form)
    form = PeriodForm(request.GET)
    proposal = None
    if form.is_valid():
        proposal = Proposal(project, form.cleaned_data["from"], form.cleaned_data["to"])
    return _invoice_form(request, project, rights, form, proposal, form.reasons())


def _issue(request, key):
    reasons, status, proposal = [], 422, None
    try:
        with transaction.atomic():
            project, rights = _open(request, key)
            form = PeriodForm(request.POST)
            if form.is_valid():
                proposal = Proposal(project, form.cleaned_data["from"], form.cleaned_data["to"])
                known = set(request.POST.get("shown", "").split())
                ticked = set(request.POST.getlist("use"))
                # What is new since then comes ticked, like everything in a new proposal.
                proposal.tick(ticked | {line.key for line in proposal.lines} - known)
                if request.POST.get("fingerprint") == proposal.fingerprint:
                    invoice = issue(request.user, proposal)
                    messages.success(request, say("Invoice {invoice} is issued.", invoice=invoice))
                    return redirect("invoice", invoice.number)
                reasons, status = (
                    [
                        say(
                            "Not issued: the hours, costs, rates or settings have changed since you opened this proposal. This is the new one. Please check it and issue it again."
                        )
                    ],
                    409,
                )
            else:
                reasons = form.reasons()
    except Refused as refusal:
        reasons = [reason for _, reason in refusal.reasons]
    return _invoice_form(request, project, rights, form, proposal, reasons, status)


def _invoice_form(request, project, rights, form, proposal=None, reasons=(), status=422):
    return render(
        request,
        "money/new_invoice.html",
        {
            "project": project,
            "rights": rights,
            "form": form,
            "proposal": proposal,
            "no_rate": sorted(proposal.no_rate) if proposal else [],
            "reasons": reasons,
        },
        status=status if reasons else 200,
    )


def _open_invoice(request, number):
    """An invoice of a hidden project looks like one that doesn't exist."""
    year, _, count = number.partition("-")
    if not (year.isascii() and year.isdigit() and count.isascii() and count.isdigit()):
        raise Http404
    if len(number) > 14:
        raise Http404
    found = Invoice.objects.select_related("project", "cancels", "cancelled_by")
    invoice = get_object_or_404(found, year=int(year), count=int(count))
    if not visible_projects(request.user).filter(pk=invoice.project_id).exists():
        raise Http404
    if invoice.number != number:
        raise Http404
    rights = rights_in(request.user, invoice.project)
    rights.require_reads_all()
    if request.method == "POST":
        rights.require_open()
    return invoice


@require_safe
def invoice(request, number):
    return _invoice_page(request, _open_invoice(request, number))


def _invoice_page(request, invoice, form=None, reasons=()):
    return render(
        request,
        "money/invoice.html",
        {
            "invoice": invoice,
            "title": title_of(invoice),
            "lines": invoice.lines.all(),
            "form": form or PaidForm(initial={"paid_on": invoice.paid_on}),
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


@require_safe
def invoice_file(request, number):
    invoice = _open_invoice(request, number)
    return HttpResponse(
        pdf_of(invoice),
        content_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{invoice.number}.pdf"'},
    )


def cancel_invoice(request, number):
    if request.method != "POST":
        return redirect("invoice", number)
    try:
        with transaction.atomic():
            invoice = _open_invoice(request, number)
            made = cancel(request.user, invoice)
    except Refused as refusal:
        reasons = [reason for _, reason in refusal.reasons]
        return _invoice_page(request, _open_invoice(request, number), reasons=reasons)
    messages.success(
        request,
        say(
            "Invoice {invoice} is cancelled. Its hours and costs are free for a new one.",
            invoice=invoice,
        ),
    )
    return redirect("invoice", made.number)


def save_paid(request, number):
    if request.method != "POST":
        return redirect("invoice", number)
    form = PaidForm(request.POST)
    with transaction.atomic():
        invoice = _open_invoice(request, number)
        if form.is_valid():
            try:
                set_paid(invoice, form.cleaned_data["paid_on"])
            except Refused as refusal:
                _explain(form, refusal)
    if form.errors:
        return _invoice_page(request, invoice, form, form.reasons())
    paid = (
        say("was paid on {paid_on}", paid_on=invoice.paid_on)
        if invoice.paid_on
        else say("isn't paid yet")
    )
    messages.success(request, say("Saved: invoice {invoice} {paid}.", invoice=invoice, paid=paid))
    return redirect("invoice", number)


STATES = [Invoice.OPEN, Invoice.OVERDUE, Invoice.PAID, Invoice.CANCELLED]


@require_safe
def invoices(request):
    require_manager(request.user)
    found = Invoice.objects.filter(project__in=managed_projects(request.user))
    found = list(found.select_related("project", "cancels", "cancelled_by"))
    state = request.GET.get("state", "")
    open_ones = [invoice for invoice in found if invoice.state in (Invoice.OPEN, Invoice.OVERDUE)]
    overdue = [invoice for invoice in open_ones if invoice.state == Invoice.OVERDUE]
    return render(
        request,
        "money/invoices.html",
        {
            "here": "invoices",
            "invoices": [i for i in found if i.state == state] if state in STATES else found,
            "states": STATES,
            "state": state if state in STATES else "",
            "to_come": show_money(sum(invoice.total_cents for invoice in open_ones)),
            "late": show_money(sum(invoice.total_cents for invoice in overdue)),
        },
    )


# All projects


@require_safe
def money(request):
    require_manager(request.user)
    projects = list(managed_projects(request.user).filter(is_template=False))
    spent = Spent(projects)
    invoiced, paid = dict.fromkeys((p.pk for p in projects), 0), {}
    counting = Invoice.objects.filter(project__in=projects, cancels=None, cancelled_by=None)
    for project, cents, paid_on in counting.values_list("project", "net_cents", "paid_on"):
        invoiced[project] += cents
        paid[project] = paid.get(project, 0) + (cents if paid_on else 0)
    rows, sums = [], [0, 0, 0, 0]
    for depth, project in as_tree(projects):
        used = spent.of_project(project)
        numbers = invoiced[project.pk], paid.get(project.pk, 0), used, invoiced[project.pk] - used
        rows.append((project, "— " * depth, [show_money(number) for number in numbers]))
        sums = [a + b for a, b in zip(sums, numbers, strict=True)]
    return render(
        request,
        "money/money.html",
        {
            "here": "money",
            "rows": rows,
            "sums": [show_money(number) for number in sums],
            "no_rate": spent.names_without_rate(),
        },
    )
