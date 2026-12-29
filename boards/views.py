"""The boards of a project. Everything that is done on a board is sent as a form and answered with
the page of the board; board.js only puts the new cards in the place of the old ones."""

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST, require_safe

from projects.access import open_project
from tasks.services import Refused
from tasks.stretches import running_in
from tasks.telling import tell_moved, tell_notes
from workshop.says import say

from .forms import BoardForm, LimitForm
from .models import Lanes
from .services import add_card, move_card
from .services import set_limit as write_limit
from .wall import Wall


def boards(request, key, pk=None):
    """The list with the form for a new one, or the form for one of them."""
    project, rights = open_project(request.user, key)
    found = project.boards.filter(for_stretch=False)
    board = get_object_or_404(found, pk=pk) if pk else None
    if board or request.method == "POST":
        rights.require_manage()
    form = BoardForm(
        request.POST if request.method == "POST" else None, project=project, board=board
    )
    if request.method == "POST":
        with transaction.atomic():
            saved = form.save() if form.is_valid() else None
        if saved:
            messages.success(request, say("The board “{saved}” is saved.", saved=saved))
            return redirect("boards", project.key)
    return render(
        request,
        "boards/edit_board.html" if board else "boards/boards.html",
        {
            "project": project,
            "rights": rights,
            "form": form,
            "board": board,
            "boards": found.prefetch_related("columns__status"),
            "running": running_in(project),
            "reasons": form.reasons(),
        },
        status=422 if form.errors else 200,
    )


@require_POST
def delete(request, key, pk):
    with transaction.atomic():
        project, rights = open_project(request.user, key)
        rights.require_manage()
        board = get_object_or_404(project.boards.filter(for_stretch=False), pk=pk)
        board.delete()
    messages.success(
        request, say("The board “{board}” is deleted. Its tasks are still there.", board=board)
    )
    return redirect("boards", project.key)


@require_safe
def board(request, key, pk=None):
    project, rights = open_project(request.user, key)
    return _page(request, Wall(project, pk), rights)


def _page(request, wall, rights, reasons=()):
    return render(
        request,
        "boards/board.html",
        {
            "project": wall.project,
            "rights": rights,
            "wall": wall,
            "divided": wall.board.lanes != Lanes.NONE,
            "lanes": wall.lanes() if wall.is_there else [],
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


def _do(request, key, pk, action):
    """Does it, or shows the unchanged board with the reasons why not."""
    try:
        with transaction.atomic():
            project, rights = open_project(request.user, key)
            wall = Wall(project, pk)
            outcome = action(wall, rights)
    except Refused as refusal:
        reasons = list(dict.fromkeys(reason for _, reason in refusal.reasons))
        project, rights = open_project(request.user, key)
        return _page(request, Wall(project, pk), rights, reasons)
    if outcome:
        tell_notes(request, outcome.notes)
        tell_moved(request, outcome.moved)
    return redirect(wall.address)


def _number(text):
    return int(text) if text.isascii() and text.isdigit() and len(text) < 19 else None


@require_POST
def move(request, key, pk=None):
    data = request.POST

    def action(wall, rights):
        return move_card(
            request.user,
            wall,
            _number(data.get("number", "")) or 0,
            status=data.get("status", ""),
            lane=data.get("lane", ""),
            lanes=data.get("lanes", Lanes.NONE),
            before=_number(data.get("before", "")),
            seen_version=_number(data.get("version", "")),
        )

    return _do(request, key, pk, action)


@require_POST
def add(request, key, pk=None):
    data = request.POST

    def action(wall, rights):
        task, outcome = add_card(
            request.user,
            wall,
            rights,
            title=data.get("title", ""),
            status=data.get("status", ""),
            lane=data.get("lane", ""),
            lanes=data.get("lanes", Lanes.NONE),
        )
        return outcome

    return _do(request, key, pk, action)


@require_POST
def set_limit(request, key, pk=None):
    def action(wall, rights):
        rights.require_manage()
        form = LimitForm(request.POST)
        if not form.is_valid():
            raise Refused(*((None, reason) for reason in form.reasons()))
        write_limit(wall, request.POST.get("status", ""), form.cleaned_data["limit"])

    return _do(request, key, pk, action)
