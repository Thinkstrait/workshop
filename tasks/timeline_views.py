"""The timelines, planning again, and the saved plans."""

from datetime import timedelta

from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import urlencode
from django.views.decorators.http import require_POST, require_safe

from projects.access import listed_projects, open_project
from projects.workdays import workdays_of
from workshop.says import say

from .changing import change_task, move_task, open_task, over_free_days
from .fields import as_text
from .forms import PlanForm
from .models import Task
from .services import (
    Outcome,
    Refused,
    names_of,
    new_plan,
    planned_tasks,
    save_plan,
    write_plan,
)
from .telling import tell_moved, tell_notes
from .timeline import Timeline, over_projects

FAR = 100_000  # days; nobody can pull a bar further


def _drawn(request, template, context, status=200):
    """The bars get their places with style attributes, which other pages don't allow."""
    answer = render(request, template, context, status=status)
    answer.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src-attr 'unsafe-inline'; img-src 'self' data:; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )
    return answer


@require_safe
def timelines(request):
    """One bar for each project"""
    chart, without = over_projects(listed_projects(request.user), request.GET.get("zoom", ""))
    return _drawn(request, "tasks/timelines.html", {"chart": chart, "without": without})


@require_safe
def timeline(request, key):
    project, rights = open_project(request.user, key)
    return _page(request, project, rights)


def _page(request, project, rights, reasons=(), form=None):
    line = Timeline(project, request.user, request.GET.get("zoom", ""))
    return _drawn(
        request,
        "tasks/timeline.html",
        {
            "project": project,
            "rights": rights,
            "line": line,
            "chart": line.chart,
            "plans": project.saved_plans.select_related("saved_by"),
            "form": form or PlanForm(project=project),
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


def _reasons(refusal):
    return list(dict.fromkeys(reason for _, reason in refusal.reasons))


def _whole(text):
    try:
        number = int(text)
    except ValueError:
        raise Refused((None, say("This is not a number of days."))) from None
    if abs(number) > FAR:
        raise Refused((None, say("This would be out of the calendar.")))
    return number


@require_POST
def move(request, key):
    """Sent by timeline.js when a bar is let go: "by" so many days it was moved, or its end was
    pulled. The answer is the timeline as it is then."""
    data = request.POST
    try:
        with transaction.atomic():
            project, rights = open_project(request.user, key)
            rights.require_work()
            days = _whole(data.get("by", ""))
            number, seen = _whole(data.get("number", "")), _whole(data.get("version") or "0")
            task, _ = open_task(request.user, number)
            if task.project_id != project.pk:
                raise Http404
            if data.get("keys") == "1":
                days = over_free_days(task, days, pull=data.get("pull") == "1")
            if data.get("pull") == "1":
                outcome = _pull(request.user, task, days, seen)
            else:
                outcome = move_task(request.user, task, days, seen, page="timeline")
    except Refused as refusal:
        return _page(request, *open_project(request.user, key), reasons=_reasons(refusal))
    tell_notes(request, outcome.notes)
    tell_moved(request, outcome.moved)
    zoom = request.GET.get("zoom", "")
    return redirect(
        f"/p/{project.key}/timeline" + (f"?{urlencode({'zoom': zoom})}" if zoom else "")
    )


def _pull(user, task, days, seen_version):
    if not days:
        return Outcome([])
    if task.subtasks.exists():
        raise Refused((None, say("The last day of this task comes from its subtasks. Pull those.")))
    try:
        entries = _pulled(task, days)
    except OverflowError:
        raise Refused((None, say("It would be moved out of the calendar."))) from None
    return change_task(user, task.pk, entries, seen_version, page="timeline")


def _pulled(task, days):
    """If only one day of the task was known, the bar was that day, and now it has two ends."""
    if not (task.start or task.due):
        raise Refused((None, say("This task has no days any more.")))
    first, last = task.start or task.due, task.due or task.start
    end = last + timedelta(days=days)
    if end >= first:
        end = workdays_of(task.project).on_or_before(end)
    if end < first:
        raise Refused((None, say("A task needs at least one working day.")))
    return {"start": as_text(first), "due": as_text(end)}


# Planning again


def plan_again(request, key):
    """First what would change. It is only done when that is still the same."""
    if request.method == "POST":
        with transaction.atomic():
            project, rights = open_project(request.user, key)
            rights.require_work()
            try:
                plan = new_plan(project, request.user)
            except Refused as refusal:
                return _plan_page(request, project, rights, None, _reasons(refusal))
            if plan.fingerprint != request.POST.get("fingerprint"):
                reason = say(
                    "Nothing was changed: tasks or free days are different since you opened this page. Please look at it again."
                )
                return _plan_page(request, project, rights, plan, [reason], status=409)
            write_plan(plan, request.user)
        count = len(plan.moves)
        messages.success(
            request,
            say(f"Planned again: {{count}} task{'' if count == 1 else 's'} moved.", count=count)
            if count
            else say("Nothing had to be changed."),
        )
        return redirect("timeline", project.key)
    project, rights = open_project(request.user, key)
    rights.require_work()
    try:
        plan = new_plan(project, request.user)
    except Refused as refusal:
        return _plan_page(request, project, rights, None, _reasons(refusal))
    return _plan_page(request, project, rights, plan)


def _plan_page(request, project, rights, plan, reasons=(), status=422):
    rows, hidden = [], 0
    if plan:
        numbers = {move.number for move in plan.moves}
        tasks = Task.objects.visible_to(request.user).select_related("project").in_bulk(numbers)
        rows = [(tasks[move.number], move) for move in plan.moves if move.number in tasks]
        rows.sort(key=lambda row: (row[1].old[0] or row[1].old[1], row[0].pk))
        hidden = len(plan.moves) - len(rows)
    return render(
        request,
        "tasks/plan_again.html",
        {
            "project": project,
            "rights": rights,
            "plan": plan,
            "rows": rows,
            "hidden": hidden,
            "stay": names_of(plan.stay, request.user) if plan and plan.stay else "",
            "reasons": reasons,
        },
        status=status if reasons else 200,
    )


# Saved plans


def plans(request, key):
    if request.method != "POST":
        return redirect("timeline", key)
    with transaction.atomic():
        project, rights = open_project(request.user, key)
        rights.require_work()
        form = PlanForm(request.POST, project=project)
        saved = form.is_valid() and save_plan(project, request.user, form.cleaned_data["plan_name"])
    if not saved:
        return _page(request, project, rights, form.reasons(), form)
    messages.success(
        request, say("The plan “{saved}” is saved, with the days as they are now.", saved=saved)
    )
    return redirect("timeline", project.key)


@require_safe
def compare(request, key, pk):
    project, rights = open_project(request.user, key)
    plan = get_object_or_404(project.saved_plans, pk=pk)
    workdays = workdays_of(project)
    then = {task.number: task for task in plan.tasks.all()}
    now = {task.pk: task for task in planned_tasks(project).select_related("status")}
    cancelled = project.tasks.in_bulk(then.keys() - now.keys())

    def slip(old, new):
        """Working days from the one last day to the other, None if one is missing"""
        return workdays.number(new) - workdays.number(old) if old and new else None

    rows = []
    for number in sorted(then.keys() | now.keys()):
        old, new = then.get(number), now.get(number)
        rows.append(
            {
                "number": number,
                "title": new.title if new else old.title,
                "there": new or number in cancelled,
                "old": old,
                "now": new,
                "slipped": slip(old.due or old.start, new.due or new.start)
                if old and new
                else None,
            }
        )
    ends = [
        max(
            (task.due or task.start for task in tasks.values() if task.due or task.start),
            default=None,
        )
        for tasks in (then, now)
    ]
    return render(
        request,
        "tasks/compare.html",
        {
            "project": project,
            "rights": rights,
            "plan": plan,
            "rows": rows,
            "old_end": ends[0],
            "new_end": ends[1],
            "slipped": slip(*ends),
            "slipped_text": _slipped_text(slip(*ends) or 0),
        },
    )


def _slipped_text(days):
    if not days:
        return say("nothing has slipped")
    if abs(days) == 1:
        return say("1 working day later") if days > 0 else say("1 working day earlier")
    if days > 0:
        return say("{days} working days later", days=days)
    return say("{days} working days earlier", days=-days)
