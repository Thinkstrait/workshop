import csv

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, HttpResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST, require_safe

from inbox.access import mark_read, visible_messages
from inbox.models import Message
from projects.access import reported_projects
from tasks.list_views import _setup, harmless
from tasks.models import Task
from workshop.says import in_english, later, listed, say

from .forms import NameForm, SendingForm, TableForm
from .models import SavedTable
from .sending import why_not
from .table import Table

ON_A_PAGE = 100
HIDDEN = later(
    "This table needs a field that doesn't exist, or that you can't see. Choose another one."
)


def _table(user, data):
    """What the address asks for"""
    project = None
    if key := data.get("for_project"):
        project = reported_projects(user).filter(key=key.upper()).first()
        if project is None:
            raise Http404
    return Table(user, {name: data[name] for name in data}, project)


def _link_to(saved, user):
    return Table(user, saved.entries, saved.project).link()


@require_safe
def table(request):
    return _page(request, request.GET)


def _page(request, data, reasons=(), status=200, name_form=None, sending=None):
    """sending: the form of a saved table, if something in it was refused"""
    shown = _table(request.user, data)
    asked = "rows" in data or "across" in data
    if asked and not shown.found and not reasons:
        reasons, status = [HIDDEN], 422
    saved = SavedTable.objects.filter(owner=request.user).select_related("project")
    visible = set(reported_projects(request.user).values_list("pk", flat=True))
    return render(
        request,
        "tables/table.html",
        {
            "table": shown,
            "figures": shown.figures(links=True) if shown.found else None,
            "csv": shown.link("/table.csv"),
            "form": TableForm(shown),
            "filters": shown.tasks.form,
            "hints": shown.tasks.hints,
            "setup": _setup(shown.scope, shown.tasks, shown.labels),
            "name_form": name_form or NameForm(),
            "query": data.urlencode() if hasattr(data, "urlencode") else "",
            "saved": [
                (
                    one,
                    _link_to(one, request.user),
                    sending if sending and sending.table == one else _sending_form(one),
                )
                for one in saved
                if one.project_id is None or one.project_id in visible
            ],
            "reasons": [*reasons, *shown.tasks.reasons],
        },
        status=status,
    )


def _sending_form(saved, data=None):
    form = SendingForm(data, table=saved)
    form.table = saved
    return form


@require_safe
def cell(request):
    """The tasks of one cell"""
    found = _table(request.user, request.GET)
    if not found.found:
        raise Http404
    row, column = (request.GET.get(name, "") for name in ("row", "column"))
    numbers, names = found.in_cell(row, column)
    page = Paginator(numbers, ON_A_PAGE).get_page(request.GET.get("page"))
    tasks = Task.objects.filter(pk__in=list(page.object_list)).for_list().in_bulk()
    return render(
        request,
        "tables/cell.html",
        {
            "table": found,
            "names": names,
            "count": len(numbers),
            "tasks": [tasks[pk] for pk in page.object_list if pk in tasks],
            "page": page,
            "pages": found.link("/table/tasks", row=row, column=column),
        },
    )


@require_safe
@in_english
def as_csv(request):
    found = _table(request.user, request.GET)
    if not found.found:
        raise Http404
    answer = HttpResponse(
        content_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="table.csv"'},
    )
    answer.write("\ufeff")  # as in tasks.list_views
    csv.writer(answer).writerows([harmless(text) for text in row] for row in found.as_rows())
    return answer


# Saved tables. Each person has their own.


def save(request):
    if request.method != "POST":
        return redirect("table")
    query, form = QueryDict(request.POST.get("query", "")), NameForm(request.POST)
    shown = _table(request.user, query)
    if not form.is_valid():
        return _page(request, query, form.reasons(), 422, name_form=form)
    if not shown.found:
        return _page(request, query, [HIDDEN], 422, name_form=form)
    name = form.cleaned_data["table_name"]
    with transaction.atomic():
        # Also in other capitals it is the same one. To whom it is sent stays.
        own = SavedTable.objects.filter(owner=request.user)
        same = next((one for one in own if one.name.casefold() == name.casefold()), None)
        saved = same or SavedTable(owner=request.user)
        saved.name, saved.project, saved.entries = name, shown.project, shown.to_be_saved()
        saved.save()
    messages.success(request, say("The table “{name}” is saved.", name=name))
    return redirect(shown.link())


def _own(request, pk):
    return get_object_or_404(
        SavedTable.objects.select_related("project"), owner=request.user, pk=pk
    )


def save_sending(request, pk):
    if request.method != "POST":
        return redirect("table")
    saved = _own(request, pk)
    query, form = QueryDict(request.POST.get("query", "")), _sending_form(saved, request.POST)
    if form.is_valid():
        for person in form.cleaned_data["send_to"]:
            if reason := why_not(person, saved):
                form.add_error("send_to", reason)
    if form.errors:
        return _page(request, query, form.reasons(), 422, sending=form)
    people = form.cleaned_data["send_to"]
    with transaction.atomic():
        saved = _own(request, pk)
        saved.send_on = form.days
        saved.save()
        saved.send_to.set(people)
    if people:
        names = ", ".join(person.name for person in people)
        text = say(
            "“{saved}” is sent to {names}: {send_on}.",
            saved=saved,
            names=names,
            send_on=listed(form.cleaned_data["send_on"]),
        )
    else:
        text = say("“{saved}” isn't sent to anybody.", saved=saved)
    messages.success(request, text)
    return redirect("/table" + (f"?{query.urlencode()}" if query else ""))


@require_POST
def delete(request, pk):
    saved = _own(request, pk)
    saved.delete()
    messages.success(request, say("The table “{saved}” is deleted.", saved=saved))
    return redirect("table")


@require_safe
def sent(request, pk):
    """A table as it came into the inbox. The figures are those of that day."""
    message = get_object_or_404(visible_messages(request.user).exclude(figures=None), pk=pk)
    mark_read(Message.objects.filter(pk=pk))
    return render(request, "tables/sent.html", {"figures": message.figures, "day": message.day})
