"""Talking about things in a project. Whoever sees the project reads, all its members write, also
readers. Managers pin and close; the solution is chosen by whoever has asked."""

from contextlib import nullcontext

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from projects.access import open_project
from wiki.access import Wiki
from wiki.shown import Showing
from workshop.says import later, say

from .forms import ReplyForm, TopicForm

CLOSED = later("This topic is closed, so nobody can reply any more.")


def _may_write(rights):
    return not rights.archived and (rights.is_admin or rights.role is not None)


def _require_write(rights):
    rights.require_open()
    if not _may_write(rights):
        raise PermissionDenied(say("Only members of this project can write here."))


def _open(request, key, pk):
    project, rights = open_project(request.user, key)
    found = project.topics.select_related("author", "solution__author")
    return project, rights, get_object_or_404(found, pk=pk)


def topics(request, key):
    form = TopicForm(request.POST if request.method == "POST" else None)
    with transaction.atomic() if request.method == "POST" else nullcontext():
        project, rights = open_project(request.user, key)
        if request.method == "POST":
            _require_write(rights)
            if form.is_valid():
                project.topics.create(author=request.user, **form.cleaned_data)
                return redirect("topics", project.key)
    return render(
        request,
        "topics/topics.html",
        {
            "project": project,
            "rights": rights,
            "form": form if _may_write(rights) else None,
            "topics": project.topics.for_list().select_related("author"),
            "reasons": form.reasons(),
        },
        status=422 if form.errors else 200,
    )


def topic(request, key, pk):
    return _topic_page(request, *_open(request, key, pk))


def _topic_page(request, project, rights, topic, form=None, reasons=()):
    replies = list(topic.replies.select_related("author"))
    showing = Showing(Wiki(request.user, project, rights))
    showing.look_up_tasks(topic.text, *(one.text for one in replies))
    for one in replies:
        one.html = showing.text(one.text)
    solution = next((one for one in replies if one.pk == topic.solution_id), None)
    return render(
        request,
        "topics/topic.html",
        {
            "project": project,
            "rights": rights,
            "topic": topic,
            "text": showing.text(topic.text),
            "replies": replies,
            "solution": solution,
            "asked": topic.author_id == request.user.pk and not rights.archived,
            "form": (form or ReplyForm()) if _may_write(rights) else None,
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


def add_reply(request, key, pk):
    if request.method != "POST":
        return redirect("topic", key, pk)
    form = ReplyForm(request.POST)
    with transaction.atomic():
        project, rights, topic = _open(request, key, pk)
        _require_write(rights)
        if topic.closed:
            form.add_error(None, CLOSED)
        if form.is_valid():
            reply = topic.replies.create(author=request.user, text=form.cleaned_data["reply"])
            return redirect(f"/p/{project.key}/topics/{pk}#reply-{reply.pk}")
    return _topic_page(request, project, rights, topic, form, form.reasons())


@require_POST
@transaction.atomic
def set_solution(request, key, pk, reply):
    """Marks the answer; or takes the mark away if it has it already."""
    project, rights, topic = _open(request, key, pk)
    rights.require_open()
    if topic.author_id != request.user.pk:
        raise PermissionDenied(say("Only the person who asked can mark the solution."))
    chosen = get_object_or_404(topic.replies, pk=reply)
    topic.solution = chosen if request.POST.get("marked") == "1" else None
    topic.save(update_fields=["solution"])
    return redirect("topic", project.key, pk)


@require_POST
@transaction.atomic
def set_box(request, key, pk, name):
    """Called by the checkboxes “pinned” and “closed”"""
    _, rights, topic = _open(request, key, pk)
    rights.require_manage()
    setattr(topic, name, request.POST.get(name) == "1")
    topic.save(update_fields=[name])
    return HttpResponse(status=204)
