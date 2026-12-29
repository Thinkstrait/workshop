"""The page with the skills of everybody, for the administrator, and what a task asks for"""

from django.contrib import messages
from django.db import transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from people.views import require_admin
from tasks.changing import open_task
from tasks.services import Refused, Warn
from tasks.telling import tell_notes
from tasks.views import task_page
from workshop.says import listed, say

from . import services
from .forms import GiveSkillForm, NeededSkillForm, SkillForm
from .models import PersonSkill, Skill
from .on_tasks import lacking


def skills(request):
    require_admin(request.user)
    form = SkillForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        with transaction.atomic():
            saved = Skill.objects.create(**form.cleaned_data) if form.is_valid() else None
        if saved:
            messages.success(request, say("The skill “{saved}” is saved.", saved=saved))
            return redirect("skills")
    return _page(request, form.reasons(), form=form)


def _page(request, reasons=(), form=None, give_form=None):
    today = timezone.localdate()
    rows = list(PersonSkill.objects.filter(user__is_active=True).select_related("user", "skill"))
    for row in rows:
        row.over = bool(row.valid_until and row.valid_until < today)
    return render(
        request,
        "skills/skills.html",
        {
            "form": form or SkillForm(),
            "give_form": give_form or GiveSkillForm(),
            "skills": Skill.objects.annotate(
                people_count=Count("people", distinct=True),
                task_count=Count("tasks", distinct=True),
            ),
            "rows": rows,
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


def give(request):
    """Giving a skill again corrects the level and the day."""
    require_admin(request.user)
    if request.method != "POST":
        return redirect("skills")
    form = GiveSkillForm(request.POST)
    with transaction.atomic():
        if form.is_valid():
            values = form.cleaned_data
            PersonSkill.objects.update_or_create(
                user=values["person"],
                skill=values["skill"],
                defaults={"level": values["level"], "valid_until": values["valid_until"]},
            )
    if form.errors:
        return _page(request, form.reasons(), give_form=form)
    messages.success(
        request,
        say(
            "{name} has “{skill}”, level {level}.",
            name=values["person"].name,
            skill=values["skill"],
            level=values["level"],
        ),
    )
    return redirect("skills")


@require_POST
def take_away(request, pk):
    require_admin(request.user)
    with transaction.atomic():
        get_object_or_404(PersonSkill, pk=pk).delete()
    return redirect("skills")


def remove(request, pk):
    require_admin(request.user)
    if request.method != "POST":
        return redirect("skills")
    with transaction.atomic():
        skill = get_object_or_404(Skill, pk=pk)
        used = skill.people.exists() or skill.tasks.exists()
        if not used:
            skill.delete()
    if used:
        return _page(
            request,
            [say("“{skill}” can't be removed: people have it, or tasks ask for it.", skill=skill)],
        )
    return redirect("skills")


# On a task


def add_needed(request, number):
    if request.method != "POST":
        return redirect("task", number)
    form = NeededSkillForm(request.POST)
    try:
        with transaction.atomic():
            task, rights = open_task(request.user, number)
            rights.require_work()
            if form.is_valid():
                services.add_needed(request.user, task, *form.cleaned_data.values())
                person = task.assignee
                if person and (missing := lacking(task, [person])[person.pk]):
                    text = say(
                        "{name}, who has the task, doesn't have it: {missing}.",
                        name=person.name,
                        missing=listed(missing, "; "),
                    )
                    tell_notes(request, [Warn(text)])
                    return redirect("task", number)
    except Refused as refusal:
        for field, reason in refusal.reasons:
            form.add_error(field, reason)
    if form.errors:
        task, rights = open_task(request.user, number)
        return task_page(request, task, rights, skill_form=form, reasons=form.reasons())
    return redirect(f"/t/{number}#needed-skills")


@require_POST
@transaction.atomic
def remove_needed(request, number, pk):
    task, rights = open_task(request.user, number)
    rights.require_work()
    services.remove_needed(request.user, get_object_or_404(task.needed_skills, pk=pk))
    return redirect(f"/t/{number}#needed-skills")
