"""The milestones of a project: the roadmap, the page of each one, and what the client reads."""

import re
from itertools import groupby

from django.contrib import messages
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import content_disposition_header
from django.utils.text import slugify
from django.views.decorators.http import require_POST, require_safe

from custom.models import Status
from projects.access import Rights, open_project, rights_in, visible_projects
from workshop.says import say

from .forms import CloseMilestoneForm, MilestoneForm
from .milestones import of_projects, states_of, usable_in, visible_to
from .models import Milestone, Task, euros
from .services import (
    Refused,
    change_milestone,
    close_milestone,
    open_milestone,
)
from .telling import tell_moved


def _late_tasks(state, user):
    """The tasks that are too late, None for each one that is hidden from the person."""
    numbers = [task.pk for task in state.too_late]
    seen = Task.objects.visible_to(user).in_bulk(numbers) if numbers else {}
    return [task if task.pk in seen else None for task in state.too_late]


# The roadmap


@require_safe
def roadmap(request, key):
    project, rights = open_project(request.user, key)
    milestones = list(project.milestones.all())
    states = states_of(milestones)
    rows = [
        {
            "milestone": milestone,
            "state": states[milestone.pk],
            "late_tasks": _late_tasks(states[milestone.pk], request.user),
        }
        for milestone in milestones
    ]
    others = (usable_in(project) | of_projects([project])).exclude(project=project)
    linked = set(visible_to(request.user).values_list("pk", flat=True))
    context = {
        "project": project,
        "rights": rights,
        "with_closed": request.GET.get("closed") == "1",
        "all_rows": rows,
        "open_rows": [row for row in rows if not row["milestone"].closed],
        "others": [(other, other.pk in linked) for other in others.distinct() if not other.closed],
    }
    if rights.reads_all:
        context["reached"], context["to_come"] = (
            euros(sum(m.amount or 0 for m in milestones if m.closed is closed))
            for closed in (True, False)
        )
    return render(request, "milestones/roadmap.html", context)


# One milestone


def new_milestone(request, key):
    with transaction.atomic():
        project, rights = open_project(request.user, key)
        rights.require_manage()
        form = MilestoneForm(request.POST if request.method == "POST" else None, project=project)
        if form.is_valid():
            made = Milestone.objects.create(project=project, **form.values())
            return redirect("milestone", made.pk)
    return render(
        request,
        "milestones/new.html",
        {"project": project, "rights": rights, "form": form, "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )


def _open(user, pk):
    """The milestone, the rights in its project, and whether the person sees that project."""
    milestone = get_object_or_404(visible_to(user).select_related("project"), pk=pk)
    if visible_projects(user).filter(pk=milestone.project_id).exists():
        return milestone, rights_in(user, milestone.project), True
    return milestone, Rights(role=None, is_admin=False), False


def milestone(request, pk):
    if request.method != "POST":
        return _page(request, pk)
    try:
        with transaction.atomic():
            milestone, rights, _ = _open(request.user, pk)
            rights.require_manage()
            form = MilestoneForm(request.POST, project=milestone.project, milestone=milestone)
            valid = form.is_valid()
            if form.cleaned_data.get("version") != milestone.version:
                reason = say(
                    "Not saved: this milestone has been changed since you opened it. Open it again to see the current state."
                )
                return _page(request, pk, form, reasons=[reason], status=409)
            if not valid:
                return _page(request, pk, form)
            moving, reason = form.cleaned_data["move_tasks"], form.cleaned_data["reason"]
            count, others = change_milestone(milestone, request.user, form.values(), reason, moving)
    except Refused as refusal:
        for field, reason in refusal.reasons:
            form.add_error(field, reason)
        return _page(request, pk, form)
    messages.success(request, say("Saved."))
    if moving and "day" in form.changed_data:
        messages.info(request, say("Open tasks that moved along: {count}.", count=count))
    tell_moved(request, others)
    return redirect("milestone", pk)


def _page(request, pk, form=None, close_form=None, reasons=(), status=422):
    milestone, rights, sees_project = _open(request.user, pk)
    state = states_of([milestone])[milestone.pk]
    tasks = list(milestone.tasks.visible_to(request.user).for_list())
    if not reasons:
        reasons = [reason for f in (form, close_form) if f for reason in f.reasons()]
    if rights.manage:
        form = form or MilestoneForm(project=milestone.project, milestone=milestone)
        close_form = close_form or CloseMilestoneForm(milestone=milestone)
    return render(
        request,
        "milestones/milestone.html",
        {
            "project": milestone.project if sees_project else None,
            "rights": rights,
            "milestone": milestone,
            "state": state,
            "late_tasks": _late_tasks(state, request.user),
            "form": form if rights.manage else None,
            "close_form": close_form,
            "tasks": tasks,
            "hidden": state.open + state.closed - len(tasks),
            "changes": milestone.changes.select_related("user"),
            "acceptances": milestone.acceptances.select_related("user", "rated_by"),
            "reasons": reasons,
        },
        status=status if reasons else 200,
    )


@require_POST
def close(request, pk):
    try:
        with transaction.atomic():
            milestone, rights, _ = _open(request.user, pk)
            rights.require_manage()
            form = CloseMilestoneForm(request.POST, milestone=milestone)
            if not form.is_valid():
                return _page(request, pk, close_form=form)
            target = form.cleaned_data["move_open_to"]
            count = close_milestone(milestone, request.user, target)
    except Refused as refusal:
        for field, reason in refusal.reasons:
            form.add_error(field, reason)
        return _page(request, pk, close_form=form)
    due = (
        say(" {amount_text} are due.", amount_text=milestone.amount_text)
        if milestone.amount
        else ""
    )
    messages.success(request, say("“{milestone}” is closed.{due}", milestone=milestone, due=due))
    if count:
        messages.info(
            request,
            say("Open tasks that are in “{target}” now: {count}.", target=target, count=count),
        )
    return redirect("milestone", pk)


@require_POST
def reopen(request, pk):
    try:
        with transaction.atomic():
            milestone, rights, _ = _open(request.user, pk)
            rights.require_manage()
            open_milestone(milestone)
    except Refused as refusal:
        return _page(request, pk, reasons=[reason for _, reason in refusal.reasons])
    messages.success(request, say("“{milestone}” is open again.", milestone=milestone))
    return redirect("milestone", pk)


# For the client: nothing internal, so neither numbers nor names of persons, hours, amounts or
# descriptions. Whatever is added to a task or milestone later doesn't belong here by itself.


def _done(user, pk):
    milestone, _, sees_project = _open(user, pk)
    finished = milestone.tasks.filter(status__closed=True).exclude(status=Status.CANCELLED)
    tasks = finished.visible_to(user).select_related("type")
    tasks = list(tasks.order_by("type__position", "type", "pk"))
    return {
        "name": milestone.name,
        "day": milestone.day.isoformat(),
        "project": milestone.project.name if sees_project else "",
        "groups": [
            (str(kind), [task.client_text or task.title for task in group])
            for kind, group in groupby(tasks, lambda task: task.type)
        ],
        "hidden": finished.count() - len(tasks),
        "pk": pk,
    }


@require_safe
def done(request, pk):
    return render(request, "milestones/done.html", _done(request.user, pk))


@require_safe
def done_file(request, pk):
    page = _done(request.user, pk)
    name = slugify(page["name"], allow_unicode=True) or "done"
    return HttpResponse(
        _as_markdown(page),
        content_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": content_disposition_header(True, f"{name}.md")},
    )


def _as_markdown(page):
    about = ", ".join(filter(None, (page["project"], page["day"])))
    parts = [f"# {_plain(page['name'])}", _plain(about), say("## What we've done")]
    for kind, texts in page["groups"]:
        parts.append(f"### {_plain(kind)}")
        parts.append("\n".join(f"- {_plain(text, indent='  ')}" for text in texts))
    if not page["groups"]:
        parts.append(say("Nothing is finished yet."))
    return "\n\n".join(parts) + "\n"


def _plain(text, indent=""):
    """A text in which nothing is taken for a sign of Markdown. Lines stay lines."""
    lines = []
    for line in text.strip().split("\n"):
        line = re.sub(r"([\\`*_\[\]<>~|]|&(?=#?\w+;))", r"\\\1", line.strip())
        line = re.sub(r"^(#+(?=\s|$)|[-+=])", r"\\\1", line)  # a heading, list or ruler
        lines.append(re.sub(r"^(\d+)([.)])(?=\s|$)", r"\1\\\2", line))
    # Two spaces at the end keep the line; an empty one begins a new paragraph.
    return re.sub(r" *\n( *\n)+", "\n\n", "  \n".join(lines)).replace("\n", f"\n{indent}")
