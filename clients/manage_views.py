"""The page on which a manager opens the door of a project"""

from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from documents.models import Folder
from projects.access import open_project
from tasks.services import Refused
from workshop.says import say

from .forms import DoorForm, InviteForm
from .models import Door, Invitation
from .services import invite, remove_access, save_door


def _open(user, key):
    """A template is nobody's project, so nobody is let in."""
    project, rights = open_project(user, key)
    rights.require_reads_all()
    if project.is_template:
        raise Http404
    return project, rights


def clients(request, key):
    """Sent to this address is what clients see."""
    project, rights = _open(request.user, key)
    if request.method != "POST":
        return _page(request, project, rights)
    with transaction.atomic():
        project, rights = _open(request.user, key)
        rights.require_manage()
        form = DoorForm(request.POST, project=project)
        if form.is_valid():
            save_door(project, form.cleaned_data)
    if form.errors:
        return _page(request, project, rights, door_form=form)
    messages.success(request, say("Saved."))
    return redirect("clients", project.key)


def _page(request, project, rights, door_form=None, invite_form=None):
    door = Door.of(project)
    reasons = [reason for form in (door_form, invite_form) if form for reason in form.reasons()]
    chosen = request.GET.get("invited", "")
    invited = Invitation.objects.filter(
        access__project=project, pk=int(chosen) if chosen.isdecimal() and len(chosen) < 19 else 0
    ).first()
    return render(
        request,
        "clients/manage.html",
        {
            "project": project,
            "rights": rights,
            "door": door,
            "door_form": door_form or DoorForm(project=project),
            "invite_form": invite_form or InviteForm(),
            "access": project.access.select_related("user", "invitation"),
            "invited": invited if rights.manage else None,
            "invite_link": invited
            and request.build_absolute_uri(reverse("invitation", args=[invited.secret])),
            "form_link": door.public_form
            and request.build_absolute_uri(reverse("public-form", args=[door.form_secret])),
            "folders": Folder.objects.filter(project=project, for_clients=True, deleted_at=None),
            "marked": project.tasks.filter(for_clients=True).count(),
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


def invite_client(request, key):
    if request.method != "POST":
        return redirect("clients", key)
    form = InviteForm(request.POST)
    invitation = None
    try:
        with transaction.atomic():
            project, rights = _open(request.user, key)
            rights.require_manage()
            if form.is_valid():
                values = form.cleaned_data
                invitation = invite(project, request.user, values["name"], values["email"])
    except Refused as refusal:
        for field, reason in refusal.reasons:
            form.add_error(field, reason)
    if form.errors:
        return _page(request, project, rights, invite_form=form)
    return redirect(f"{reverse('clients', args=[project.key])}?invited={invitation.pk}")


@require_POST
@transaction.atomic
def remove(request, key, pk):
    project, rights = _open(request.user, key)
    rights.require_manage()
    access = get_object_or_404(project.access.select_related("user"), pk=pk)
    remove_access(access)
    messages.success(
        request, say("{name} doesn't see this project any more.", name=access.user.name)
    )
    return redirect("clients", project.key)
