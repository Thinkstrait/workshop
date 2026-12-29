import re

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.http import require_POST, require_safe

from boards.models import Board, Lanes
from boards.wall import Wall
from dashboards.models import Dashboard
from dashboards.views import _boxes
from projects.access import Rights, own_projects, visible_projects
from projects.models import LISTED
from tables.models import SavedTable
from tables.table import Table
from workshop.forms import BaseForm
from workshop.says import later, say

from .models import DASHBOARD, Screen

# Without frame-ancestors: this page, and no other, can be shown in a frame on another website.
POLICY = (
    "default-src 'self'; img-src 'self' data: https: http:; object-src 'none'; base-uri 'none'; "
    "form-action 'self'"
)
ONLY_LOOKING = Rights(role=None, is_admin=False)


def _choices(user):
    """{value: (kind, name, thing)}: what somebody can put on a screen"""
    seen = visible_projects(user)
    tables = SavedTable.objects.filter(owner=user).filter(Q(project=None) | Q(project__in=seen))
    boards = Board.objects.filter(
        project__in=own_projects(user).filter(LISTED), for_stretch=False
    ).select_related("project")
    own = Dashboard.objects.filter(user=user)
    found = {f"table-{one.pk}": ("table", one.name, one) for one in tables}
    found |= {f"board-{one.pk}": ("board", one.name, one) for one in boards}
    return found | {f"dashboard-{one.pk}": ("dashboard", DASHBOARD, one) for one in own}


class ScreenForm(BaseForm):
    what = forms.ChoiceField(
        label=later("What it shows"),
        error_messages=dict.fromkeys(
            ["required", "invalid_choice"], later("Choose what it shows.")
        ),
    )

    def __init__(self, data=None, *, user):
        super().__init__(data)
        self.found = _choices(user)
        names = [name for _, name, _ in self.found.values()]
        groups = {"table": [], "board": [], "dashboard": []}
        for value, (kind, name, thing) in self.found.items():
            if names.count(name) > 1:
                where = say("board of {key}", key=thing.project.key) if kind == "board" else kind
                name = f"{name} ({where})"
            groups[kind].append((value, name))
        titles = {
            "table": say("Saved tables"),
            "board": say("Boards"),
            "dashboard": say("Dashboards"),
        }
        self.fields["what"].choices = [
            (titles[kind], choices) for kind, choices in groups.items() if choices
        ]


def screens(request):
    form = ScreenForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        kind, name, thing = form.found[form.cleaned_data["what"]]
        request.user.screens.create(**{kind: thing})
        messages.success(request, say("“{name}” can be shown on a screen now.", name=name))
        return redirect("screens")
    found = list(request.user.screens.select_related("table", "board__project"))
    for one in found:
        one.address = request.build_absolute_uri(f"/screen/{one.secret}")
    return render(
        request,
        "screens/screens.html",
        {"form": form, "screens": found, "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )


@require_POST
def withdraw(request, pk):
    get_object_or_404(request.user.screens, pk=pk).delete()
    messages.success(request, say("The address doesn't show anything any more."))
    return redirect("screens")


# What the screen shows


@login_not_required
@xframe_options_exempt
@require_safe
def screen(request, secret):
    found = Screen.objects.select_related("owner", "table__project", "board__project", "dashboard")
    found = found.filter(secret=secret, owner__is_active=True).first()
    if not found:
        raise Http404
    title, content = _content(found)
    answer = render(
        request,
        "screens/screen.html",
        {"title": title, "content": _without_links(content), "now": timezone.now()},
    )
    answer["Content-Security-Policy"] = POLICY
    return answer


def _content(found):
    """The name and the HTML, with what the owner sees at this moment. Whoever stands in front of the
    screen isn't known, so nothing here depends on the request."""
    user, seen = found.owner, visible_projects(found.owner)
    about = found.table or found.board
    project = about and about.project_id
    if project and not seen.filter(pk=project).exists():
        raise Http404
    if found.table:
        table = Table(user, found.table.entries, found.table.project)
        figures = table.figures() if table.found else None
        return found.name, render_to_string("screens/table.html", {"figures": figures})
    if found.board:
        wall = Wall(found.board.project, found.board.pk)
        content = {
            "rights": ONLY_LOOKING,
            "wall": wall,
            "divided": wall.board.lanes != Lanes.NONE,
            "lanes": wall.lanes() if wall.is_there else [],
        }
        name = f"{found.name} · {found.board.project.name}"
        return name, render_to_string("screens/board.html", content)
    boxes = [box for _, box in _boxes(found.dashboard, user) if box]
    return say("{DASHBOARD} of {name}", DASHBOARD=DASHBOARD, name=user.name), render_to_string(
        "screens/dashboard.html", {"boxes": boxes}
    )


def _without_links(content):
    """The pages behind them are only for those who sign in."""
    content = re.sub(r"<a\b([^>]*)>", lambda match: f"<span{_other(match[1])}>", content)
    return mark_safe(content.replace("</a>", "</span>"))


def _other(attributes):
    return re.sub(r"\s(?:href|download|target|rel|draggable)=(\"[^\"]*\"|'[^']*')", "", attributes)
