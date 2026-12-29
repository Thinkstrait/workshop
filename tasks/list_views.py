"""The page with the list of tasks, of a project or of all, and everything that is done there.
Where a view gets a key, it is about that project; without one, about all that the person sees."""

import csv

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.html import format_html_join
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_POST, require_safe

from custom.steps import fixed_fields
from projects.access import open_project, teams_that_work
from projects.models import WORKING_ROLES, Member
from workshop.says import in_english, say, word

from .changing import change_task, change_together
from .columns import COMPARISONS, DAYS, ME, WITHOUT_VALUE
from .fields import TEAM, key_of, labels_of
from .forms import PickedForm, ViewForm, suggested
from .lists import PARAMETERS, Scope, TaskList, all_labels
from .models import Priority, SavedView
from .services import Refused
from .telling import tell_moved, tell_notes


def _open_scope(user, key):
    return Scope(user, *open_project(user, key)) if key else Scope(user)


def _asked_for(scope, data):
    """The entries from an address, and the saved view that they come from, if any."""
    given = {name: data[name] for name in PARAMETERS if name in data}
    view = next((v for v in scope.saved_views if str(v.pk) == data.get("view")), None)
    if not given:
        view = view or next((v for v in scope.saved_views if v.first), None)
        given = view.entries if view else {}
    return given, view


@require_safe
def task_list(request, key=None):
    return _page(request, _open_scope(request.user, key), request.GET)


def _page(request, scope, data, reasons=(), status=200, **more):
    """data: what the address asks for; more: the forms if something in them was refused."""
    given, view = _asked_for(scope, data)
    entries, incomplete = scope.understand(given)
    labels = all_labels()
    tasks = TaskList(scope, entries, labels)
    number = data.get("page", "")
    number = int(number) if number.isascii() and number.isdigit() and len(number) < 9 else 1
    groups = tasks.page(number)
    columns = tasks.columns
    can_pick = any(pk in scope.working for pk in tasks.shown_projects)
    quick = Quick(scope, tasks, labels)
    here = {"view": view.pk if view else None}
    for group in groups:
        group.link = tasks.link(**here, page=group.page) if group.name and not group.rows else ""
        for task in group.rows:
            task.cells = [
                (column, "" if column.name == DAYS else column.shown_text(task))
                for column in columns
            ]
            quick.prepare(task)
    more.setdefault("picked_form", PickedForm(scope=scope))
    more.setdefault(
        "view_form",
        ViewForm(
            can_share=scope.can_share,
            initial=view
            and {"view_name": view.name, "shared": view.shared, "first_view": view.first},
        ),
    )
    return render(
        request,
        "tasks/list.html",
        {
            "project": scope.project,
            "rights": scope.rights,
            "scope": scope,
            "list": tasks,
            "form": tasks.form,
            "view": view,
            "groups": groups,
            "columns": columns,
            "headings": _headings(tasks, here),
            "title_missing": all(column.name != "title" for column in columns),
            "width": len(columns) + can_pick,
            "can_pick": can_pick,
            "setup": _setup(scope, tasks, labels),
            "saved": [(v, _link_to(scope, v), scope.can_change(v)) for v in scope.saved_views],
            "incomplete": incomplete,
            "reasons": [*reasons, *tasks.reasons],
            "failed": request.session.pop("failed", []) if request.method == "GET" else [],
            "query": tasks.link(**here, page=tasks.number).partition("?")[2],
            "address": tasks.link(**here, page=tasks.number),
            "standard": scope.link({"status": "open"}),
            "csv": tasks.link(end=".csv"),
            "previous": tasks.number > 1 and tasks.link(**here, page=tasks.number - 1),
            "next": tasks.number < tasks.pages and tasks.link(**here, page=tasks.number + 1),
            **more,
        },
        status=status,
    )


def _link_to(scope, view):
    """The whole address, so that it can be sent to anybody and stays true. It only has what
    this person sees."""
    entries, _ = scope.understand(view.entries)
    return scope.link(entries, view=view.pk)


def _headings(tasks, here):
    """[(column, address that sorts by it, or that turns the order round; its arrow)]"""
    column_now, down = tasks.sorts[0] if tasks.sorts else (None, False)
    for column in tasks.columns:
        if column.name not in tasks.scope.columns.names:
            yield column, None, ""
            continue
        same = column == column_now
        entries = tasks.entries | {
            "sort_1": column.name,
            "down_1": "on" if same and not down else "",
        }
        yield column, tasks.scope.link(entries, **here), ("▼" if down else "▲") if same else ""


def _setup(scope, tasks, labels):
    """For app.js: what fits together in the form."""
    values = {
        "status": [status.shown for status in scope.statuses],
        "type": [kind.shown for kind in scope.types],
        "priority": [word(one) for one in Priority.values],
        "assignee": [ME, *(labels[one.pk] for one in scope.people), *map(str, scope.teams)],
        "project": [project.key for project in scope.projects.values()],
    }
    return {
        "comparisons": COMPARISONS,
        "withoutValue": WITHOUT_VALUE,
        "columns": {
            name: {
                "kind": column.kind,
                "label": column.shown,
                "values": suggested(column.own) if column.own else values.get(name, []),
            }
            for name, column in scope.columns.by_name.items()
        },
        "standard": [column.name for column in scope.default_columns(tasks.with_inside)],
    }


class Quick:
    """What can be changed in the rows themselves: only what would be possible on the page of
    the task as well."""

    def __init__(self, scope, tasks, labels):
        self.scope, self.tasks, self.labels = scope, tasks, labels
        self.fixed, self.options = {}, {}
        self.people = {}  # project: {key of the person or team: name}
        rows = Member.objects.filter(
            project__in=scope.working, role__in=WORKING_ROLES, user__is_active=True
        ).select_related("user")
        for member in rows:
            self.people.setdefault(member.project_id, []).append(member.user)
        teams = teams_that_work(scope.working)
        for project in scope.working:
            self.people[project] = labels_of(self.people.get(project, ()), teams[project])

    def prepare(self, task):
        """Gives the task .quick_due (yes or no) and .quick_people (the options, or nothing)."""
        kind = (task.type_id, task.status_id)
        if kind not in self.fixed:
            self.fixed[kind] = fixed_fields(*kind)
        works, fixed = task.project_id in self.scope.working, self.fixed[kind]
        task.quick_due = works and "due" not in fixed and task.pk not in self.tasks.with_subtasks
        task.quick_people = (
            self._options(task.project_id, task.given_to)
            if works and "assignee" not in fixed
            else ""
        )

    def _options(self, project, now):
        """The same for many rows, so they are only made once."""
        if (project, now) not in self.options:
            people, key = self.people.get(project, {}), key_of(now)
            if now and key not in people:  # whoever has the task can keep it
                label = str(now) if key.startswith(TEAM) else self.labels[now.pk]
                people = people | {key: label}
            choices = [("", say("— nobody —")), *people.items()]
            self.options[project, now] = format_html_join(
                "",
                '<option value="{}"{}>{}</option>',
                (
                    (one, mark_safe(" selected") if one == key else "", name)
                    for one, name in choices
                ),
            )
        return self.options[project, now]


# As a file

STARTS_FORMULA = tuple("=+-@\t\r\n＝＋－＠")


@require_safe
@in_english
def as_csv(request, key=None):
    scope = _open_scope(request.user, key)
    entries, _ = scope.understand(_asked_for(scope, request.GET)[0])
    tasks = TaskList(scope, entries, all_labels())
    name = f"{scope.project.key}-tasks.csv" if scope.project else "tasks.csv"
    answer = HttpResponse(
        content_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
    answer.write("\ufeff")  # otherwise Excel shows "ZÃ¼rn" instead of "Zürn"
    writer = csv.writer(answer)
    writer.writerow([harmless(column.name) for column in tasks.columns])
    # Numbers are made by us, and "-5" has to stay a number.
    writer.writerows(
        [
            text if column.is_number else harmless(text)
            for column, text in zip(tasks.columns, texts, strict=True)
        ]
        for texts in tasks.all_texts()
    )
    return answer


def harmless(text):
    """A spreadsheet would calculate a text like "=1+1", or even start a program with it."""
    text = str(text)
    return f"'{text}" if text.lstrip(" ").startswith(STARTS_FORMULA) else text


# Saved views


def save_view(request, key=None):
    scope = _open_scope(request.user, key)
    if request.method != "POST":
        return redirect(scope.address)
    query = QueryDict(request.POST.get("query", ""))
    form = ViewForm(request.POST, can_share=scope.can_share)
    if not scope.can_share and (request.POST.get("shared") or request.POST.get("first_view")):
        raise PermissionDenied(
            say("Only a manager of this project can save a view for everybody.")
            if key
            else say("Only the administrator can save a view over all projects for everybody.")
        )
    if not form.is_valid():
        return _page(request, scope, query, form.reasons(), 422, view_form=form)
    entries, _ = scope.understand(_asked_for(scope, query)[0])
    with transaction.atomic():
        scope = _open_scope(request.user, key)  # the rights could be others by now
        view = _write_view(scope, form.cleaned_data, scope.to_be_saved(entries))
    messages.success(request, say("The view “{name}” is saved.", name=view.name))
    return redirect(_link_to(scope, view))


def _write_view(scope, values, entries):
    """With the name of one that the person has or can change, it replaces that one."""
    name = values["view_name"]
    shared = scope.can_share and values["shared"]
    first = scope.can_share and values["first_view"]
    same = [v for v in scope.saved_views if v.name.casefold() == name.casefold()]
    same = [v for v in same if v.owner_id == scope.user.pk or (shared and v.shared)]
    same.sort(key=lambda v: v.shared != shared)
    view, *others = same or [SavedView(project=scope.project, owner=scope.user)]
    for other in others:
        # The own one becomes the shared one. But saving something only for oneself doesn't
        # take away what everybody uses.
        if shared:
            other.delete()
    if first:
        SavedView.objects.filter(project=scope.project, first=True).update(first=False)
    view.name, view.shared, view.first, view.entries = name, shared, first, entries
    view.save()
    return view


@require_POST
def delete_view(request, pk):
    with transaction.atomic():
        view = get_object_or_404(SavedView.objects.select_related("project"), pk=pk)
        scope = _open_scope(request.user, view.project and view.project.key)
        view = get_object_or_404(SavedView, pk__in=[v.pk for v in scope.saved_views], pk=pk)
        if not scope.can_change(view):
            raise PermissionDenied(say("Only a manager can delete a view that is for everybody."))
        view.delete()
    messages.success(request, say("The view “{name}” is deleted.", name=view.name))
    return redirect(scope.address)


# Changing tasks


def change_picked(request, key=None):
    scope = _open_scope(request.user, key)
    query = QueryDict(request.POST.get("query", ""))
    if request.method != "POST":
        return redirect(scope.address)
    picked = {}
    for pick in request.POST.getlist("pick"):
        number, _, version = pick.partition("-")
        if number.isascii() and number.isdigit() and len(number) < 19:
            picked[int(number)] = int(version) if version.isdigit() else None
    form = PickedForm(request.POST, scope=scope)
    reasons = form.reasons()
    if not picked:
        reasons.append(say("Tick the tasks first that you want to change."))
    if reasons:
        return _page(request, scope, query, reasons, 422, picked_form=form, picked=set(picked))
    result = change_together(request.user, picked, *form.changes())
    if result.changed:
        if result.changed == 1:
            messages.success(request, say("1 task changed."))
        else:
            messages.success(request, say("{changed} tasks changed.", changed=result.changed))
    elif not result.failed:
        messages.info(request, say("Nothing was changed."))
    tell_notes(request, result.notes)
    tell_moved(request, result.moved)
    request.session["failed"] = result.failed
    end = f"?{query.urlencode()}" if query else ""
    return redirect(scope.address + end)


QUICK = {"assignee", "due"}


@require_POST
def quick_change(request, number):
    """Called by the fields in a row; answers with the reason of a refusal."""
    entries = {name: request.POST[name].strip() for name in QUICK if name in request.POST}
    version = request.POST.get("version", "")
    try:
        with transaction.atomic():
            outcome = change_task(
                request.user, number, entries, int(version) if version.isdigit() else None
            )
    except Refused as refusal:
        reasons = " ".join(dict.fromkeys(reason for _, reason in refusal.reasons))
        return HttpResponse(
            say("Not saved. {reasons}", reasons=reasons), status=422, content_type="text/plain"
        )
    tell_notes(request, outcome.notes)
    tell_moved(request, outcome.moved)
    return HttpResponse(status=204)
