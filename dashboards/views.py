from django.contrib import messages
from django.db import transaction
from django.db.models import F, Max
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST, require_safe

from projects.access import open_project, visible_projects
from workshop.says import say

from .blocks import box_of
from .forms import BlockForm, ShareForm
from .models import Block, Dashboard


def _boxes(dashboard, user):
    """[(block, its Box or None)]"""
    blocks = dashboard.blocks.select_related("project", "dashboard__user") if dashboard else []
    return [(block, box_of(block, user)) for block in blocks]


@require_safe
def dashboard(request):
    return _own_page(request)


def _own_page(request, form=None, share_form=None):
    user = request.user
    own = Dashboard.objects.filter(user=user).first()
    found = _boxes(own, user)
    reasons = [reason for one in (form, share_form) if one for reason in one.reasons()]
    share_form = share_form or ShareForm(user=user)
    return render(
        request,
        "dashboards/own.html",
        {
            "boxes": [box for _, box in found if box],
            "left_out": [block for block, box in found if not box],
            "form": form or BlockForm(user=user),
            "share_form": share_form,
            "shares": own.shared_with.filter(pk__in=visible_projects(user).values("pk"))
            if own
            else [],
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


@require_safe
def shared(request, pk):
    """The dashboard of somebody else, with what the person who looks at it can see"""
    found = get_object_or_404(Dashboard.objects.select_related("user"), pk=pk)
    if found.user == request.user:
        return redirect("dashboard")
    if not found.shared_with.filter(pk__in=visible_projects(request.user).values("pk")).exists():
        raise Http404
    boxes = [box for _, box in _boxes(found, request.user) if box]
    return render(request, "dashboards/shared.html", {"owner": found.user, "boxes": boxes})


@require_safe
def of_project(request, key):
    project, rights = open_project(request.user, key)
    found = project.dashboards.select_related("user").order_by("user__name", "pk")
    return render(
        request,
        "dashboards/of_project.html",
        {"project": project, "rights": rights, "dashboards": found},
    )


# Changing the own one


def add(request):
    if request.method != "POST":
        return redirect("dashboard")
    form = BlockForm(request.POST, user=request.user)
    if not form.is_valid():
        return _own_page(request, form=form)
    values = form.cleaned_data
    with transaction.atomic():
        own, _ = Dashboard.objects.get_or_create(user=request.user)
        last = own.blocks.aggregate(last=Max("place"))["last"] or 0
        own.blocks.create(
            kind=values["block"],
            project=values["block_project"],
            view=values["block_view"],
            place=last + 1,
        )
    return redirect("dashboard")


def _own_block(request, pk):
    return get_object_or_404(Block, dashboard__user=request.user, pk=pk)


@require_POST
def remove(request, pk):
    _own_block(request, pk).delete()
    return redirect("dashboard")


@require_POST
def move(request, pk):
    """Called by dashboard.js: places the block before the other one, or at the end"""
    before = request.POST.get("before", "")
    with transaction.atomic():
        block = _own_block(request, pk)
        others = block.dashboard.blocks.exclude(pk=pk)
        if before:
            place = get_object_or_404(others, pk=before if before.isdecimal() else 0).place
            others.filter(place__gte=place).update(place=F("place") + 1)
        else:
            place = (others.aggregate(last=Max("place"))["last"] or 0) + 1
        block.place = place
        block.save(update_fields=["place"])
    return HttpResponse(status=204)


def share(request):
    if request.method != "POST":
        return redirect("dashboard")
    form = ShareForm(request.POST, user=request.user)
    if not form.is_valid():
        return _own_page(request, share_form=form)
    project = form.cleaned_data["share_with"]
    with transaction.atomic():
        own, _ = Dashboard.objects.get_or_create(user=request.user)
        own.shared_with.add(project)
    messages.success(
        request,
        say("Everybody who sees {project} can look at your dashboard now.", project=project),
    )
    return redirect("dashboard")


@require_POST
def unshare(request, key):
    own = get_object_or_404(Dashboard, user=request.user)
    own.shared_with.remove(get_object_or_404(own.shared_with, key=key))
    messages.success(request, say("Your dashboard isn't shared with {key} any more.", key=key))
    return redirect("dashboard")
