"""A project from another one, and a part of a template. Both are done on two pages: the second one
asks for the words in curly brackets, if there are any."""

from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render

from people.views import require_admin
from projects.access import open_project, visible_projects
from projects.models import Project
from tasks.services import Refused
from tasks.telling import tell_moved
from workshop.says import say

from . import services
from .forms import CopyForm, InsertForm, WordsForm

ASKED = "words_asked"  # is sent by the second page


def _sent(form):
    """What was typed on the first page, for the second one: [(name, value)]"""
    return [
        (name, form.data[name])
        for name, field in form.fields.items()
        if name in form.data and (field.initial is not True or form.cleaned_data[name])
    ]


def _with_words(request, form, whole, do, page):
    """What the two views have in common. whole: whether the whole project is taken over; do: gets
    the answers and does it, and says where to go; page: shows the first page again."""
    if not form.is_valid():
        return page(form, form.reasons())
    words_form = None
    try:
        with transaction.atomic():
            words = services.words_of(form.cleaned_data["source"], form.parts, whole)
            asked = ASKED in request.POST
            words_form = WordsForm(request.POST if asked else None, words) if words else None
            if words_form is None:
                return do({})
            if words_form.is_valid():
                return do(words_form.answers)
    except Refused as refusal:
        for name, reason in refusal.reasons:
            form.add_error(name if name in form.fields else None, reason)
        if words_form is None or any(name in form.fields for name, _ in refusal.reasons):
            return page(form, form.reasons())
        reasons = form.reasons()
    else:
        reasons = words_form.reasons()
    return render(
        request,
        "copying/words.html",
        {
            "form": words_form,
            "sent": _sent(form),
            "asked": ASKED,
            "source": form.cleaned_data["source"],
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


def copy_project(request):
    require_admin(request.user)
    projects = Project.objects.order_by("-is_template", "key")

    def page(form, reasons=()):
        context = {"form": form, "reasons": reasons}
        return render(request, "copying/copy.html", context, status=422 if reasons else 200)

    if request.method != "POST":
        return page(CopyForm(projects=projects, initial={"source": request.GET.get("source")}))
    form, files = CopyForm(request.POST, projects=projects), []

    def do(answers):
        values = form.cleaned_data
        project = services.copy_project(
            values["source"], request.user, values["name"], values["key"], values["first_day"],
            form.parts, answers, files,
        )  # fmt: skip
        messages.success(
            request, say("This project was made from {source}.", source=values["source"])
        )
        return redirect("project", project.key)

    try:
        return _with_words(request, form, True, do, page)
    except Exception:
        for file in files:
            file.delete(save=False)
        raise


def insert(request, key):
    project, rights = open_project(request.user, key)
    rights.require_work()
    projects = visible_projects(request.user).filter(is_template=True).exclude(pk=project.pk)
    projects = projects.order_by("key")

    def page(form, reasons=()):
        context = {
            "project": project, "rights": rights, "form": form, "reasons": reasons,
            "any_templates": projects.exists(),
        }  # fmt: skip
        return render(request, "copying/insert.html", context, status=422 if reasons else 200)

    if request.method != "POST":
        initial = {name: request.GET.get(name, "") for name in ("source", "under")}
        return page(InsertForm(projects=projects, project=project, initial=initial))
    form = InsertForm(request.POST, projects=projects, project=project)

    def do(answers):
        values = form.cleaned_data
        here, rights = open_project(request.user, key)  # as they are inside the transaction
        rights.require_work()
        copies = services.insert(
            values["source"], request.user, here, values["under"], values["first_day"], answers
        )
        _tell(request, values["source"], copies)
        tell_moved(request, copies.moved)
        under = values["under"]
        return redirect("task", under.pk) if under else redirect("project-tasks", here.key)

    return _with_words(request, form, False, do, page)


def _tell(request, source, copies):
    made = list(copies.by_number.values())
    count = say(f"{{count}} task{'' if len(made) == 1 else 's'}", count=len(made))
    begin = min((task.start or task.due for task in made if task.start or task.due), default=None)
    when = say(" The first day is {begin}.", begin=begin) if begin else ""
    messages.success(
        request,
        say(
            f"{{count}} from {{source}} {'is' if len(made) == 1 else 'are'} in the project now.{{when}}",
            count=count,
            source=source,
            when=when,
        ),
    )
    if copies.without:
        names = ", ".join(sorted({who.name for who in copies.without.values()}))
        messages.info(
            request,
            say(
                "Without a person: {without}, because these can't work in this project: {names}.",
                without=len(copies.without),
                names=names,
            ),
        )
