from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from people.views import require_admin
from privacy.leaving import clean_up
from protocol.book import note
from protocol.models import Kind as Entry
from workshop.says import listed, say

from .cleaning import DAYS_BEFORE, due_projects, remove, what_goes
from .forms import KeepForm
from .models import KeepRule


def keep(request):
    require_admin(request.user)
    form = KeepForm(request.POST if request.method == "POST" else None, rule=KeepRule.now())
    if request.method == "POST":
        with transaction.atomic():
            if form.is_valid():
                _save(request.user, form.cleaned_data)
        if form.is_valid():
            messages.success(request, say("Saved."))
            return redirect("keep")
    show = "show" in request.GET
    return render(
        request,
        "keep/keep.html",
        {
            "form": form,
            "reasons": form.reasons(),
            "show": show,
            "rows": [what_goes(project) for project in due_projects()] if show else [],
            "rule": KeepRule.now(),
            "days_before": DAYS_BEFORE,
        },
        status=422 if form.errors else 200,
    )


def _save(user, values):
    rule = KeepRule.now()
    rule.years = values["years"]
    rule.save()
    rule.excluded.set(values["projects"])
    keys = listed(sorted(project.key for project in values["projects"])) or say("none")
    if rule.years is None:
        text = say("Finished projects keep everything; excluded: {keys}", keys=keys)
    else:
        text = say(
            "Finished projects lose comments, files and persons after {years} years; excluded: {keys}",
            years=rule.years,
            keys=keys,
        )
    note(Entry.SETTINGS, user, text)


@require_POST
def remove_now(request):
    """Only what was shown: a project that has come to it since then waits for the next time."""
    require_admin(request.user)
    shown, count = set(request.POST.getlist("project")), 0
    with transaction.atomic():
        for project in due_projects():
            if str(project.pk) in shown:
                remove(project, request.user)
                count += 1
    clean_up()
    if count == 1:
        messages.success(request, say("Removed from 1 project."))
    else:
        messages.success(request, say("Removed from {count} projects.", count=count))
    return redirect("keep")
