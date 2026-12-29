from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.http import require_safe

from people.views import require_admin
from projects.access import open_project
from tasks.models import Priority
from workshop.amounts import shortest
from workshop.says import say, word

from .figures import months_of
from .forms import TimeForm
from .models import AnswerTime


def answer_times(request):
    require_admin(request.user)
    form = TimeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        values = form.cleaned_data
        with transaction.atomic():
            AnswerTime.objects.update_or_create(
                priority=values["priority"],
                defaults={name: values[name] for name in ("first_answer", "solution")},
            )
        messages.success(
            request, say("Saved for the priority “{priority}”.", priority=word(values["priority"]))
        )
        return redirect("answer-times")
    times = {one.priority: one for one in AnswerTime.objects.all()}

    def text(priority, name):
        hours = getattr(times.get(priority), name, None)
        return "–" if hours is None else shortest(hours)

    rows = [(one, text(one, "first_answer"), text(one, "solution")) for one in reversed(Priority)]
    return render(
        request,
        "answers/times.html",
        {"form": form, "rows": rows, "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )


@require_safe
def report(request, key):
    project, rights = open_project(request.user, key)
    return render(
        request,
        "answers/report.html",
        {"project": project, "rights": rights, "months": months_of(project)},
    )
