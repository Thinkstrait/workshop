from contextlib import nullcontext

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST, require_safe

from inbox.tell import NewMembers, tell_member
from people.models import Team, User
from people.views import require_admin
from tasks.services import Refused
from workshop.says import say

from .access import listed_projects, open_project, visible_projects
from .archive import archive
from .archive import bring_back as open_again
from .forms import HolidayForm, MemberForm, NewProjectForm, ProjectSettingsForm, TeamRoleForm
from .models import LISTED, Holiday, Membership, Project, TeamRole
from .tree import as_tree


@require_safe
def projects(request):
    return render(
        request, "projects/projects.html", {"tree": as_tree(listed_projects(request.user))}
    )


def new_project(request):
    require_admin(request.user)
    form = NewProjectForm(request.POST or None, user=request.user)
    if request.method == "POST":
        with transaction.atomic():
            project = Project.objects.create(**form.cleaned_data) if form.is_valid() else None
        if project:
            return redirect("project", project.key)
    return render(
        request,
        "projects/new_project.html",
        {"form": form, "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )


@require_safe
def project(request, key):
    project, rights = open_project(request.user, key)
    visible = visible_projects(request.user)
    return render(
        request,
        "projects/project.html",
        {
            "project": project,
            "rights": rights,
            "parent": visible.filter(pk=project.parent_id).first(),
            "children": (
                visible if project.archived or project.is_template else visible.filter(LISTED)
            ).filter(parent=project),
            "open_tasks": project.tasks.open().count(),
        },
    )


def settings(request, key):
    with transaction.atomic() if request.method == "POST" else nullcontext():
        project, rights = open_project(request.user, key)
        if request.method == "POST":
            rights.require_manage()
        else:
            rights.require_reads_all()
        form, parent_hidden = _settings_form(request.user, project, request.POST or None)
        reasons, status = [], 200
        if request.method == "POST":
            valid = form.is_valid()
            values = form.cleaned_data
            if values.get("version") != project.version:
                reasons, status = (
                    [
                        say(
                            "Not saved: somebody else has changed these settings since you opened them. Open the settings again to see the current state."
                        )
                    ],
                    409,
                )
            elif valid:
                project.name = values["name"]
                project.description = values["description"]
                project.public = values["public"]
                project.works_on = form.works_on
                project.is_template = values.get("template", project.is_template)
                for name in form.FOR_INVOICES:
                    setattr(project, name, values[name])
                if values["parent"] or not parent_hidden:
                    project.parent = values["parent"]
                project.version += 1
                project.save()
                project.unused_types.set(form.unused)
                messages.success(request, say("The settings are saved."))
                return redirect("project", project.key)
            else:
                reasons, status = form.reasons(), 422
    return _settings_page(request, project, rights, form, reasons, status)


def _settings_form(user, project, data=None):
    # A parent that this manager can't see is not mentioned, and it stays.
    parent_hidden = (
        project.parent_id is not None
        and not visible_projects(user).filter(pk=project.parent_id).exists()
    )
    form = ProjectSettingsForm(
        data,
        user=user,
        project=project,
        initial={
            "name": project.name,
            "description": project.description,
            "public": project.public,
            "parent": project.parent and project.parent.key if not parent_hidden else None,
            "version": project.version,
        },
    )
    return form, parent_hidden


def _settings_page(request, project, rights, form, reasons, status=200):
    return render(
        request,
        "projects/settings.html",
        {"project": project, "rights": rights, "form": form, "reasons": reasons},
        status=status,
    )


# Templates and the archive


@require_safe
def templates(request):
    """All that the person can see: of the others only the administrator can make projects, but
    everybody can put a part of one in a project where they work."""
    found = visible_projects(request.user).filter(is_template=True)
    return render(request, "projects/templates.html", {"templates": found})


@require_safe
def archived(request):
    return _archive_page(request)


def _archive_page(request, reasons=()):
    found = visible_projects(request.user).exclude(archived_at=None).select_related("archived_by")
    return render(
        request,
        "projects/archive.html",
        {"tree": as_tree(found), "reasons": reasons},
        status=422 if reasons else 200,
    )


def _reasons(refusal):
    return list(dict.fromkeys(reason for _, reason in refusal.reasons))


@require_POST
def put_away(request, key):
    try:
        with transaction.atomic():
            project, rights = open_project(request.user, key)
            rights.require_manage()
            notes = archive(project, request.user)
    except Refused as refusal:
        project, rights = open_project(request.user, key)
        form, _ = _settings_form(request.user, project)
        return _settings_page(request, project, rights, form, _reasons(refusal), 422)
    messages.success(request, say("{project} is in the archive now.", project=project))
    for note in notes:
        messages.info(request, note)
    return redirect("project", project.key)


@require_POST
def bring_back(request, key):
    require_admin(request.user)
    try:
        with transaction.atomic():
            project, _ = open_project(request.user, key)
            open_again(project)
    except Refused as refusal:
        return _archive_page(request, _reasons(refusal))
    messages.success(request, say("{project} is open again.", project=project))
    return redirect("project", project.key)


def members(request, key):
    project, rights = open_project(request.user, key)
    form = MemberForm(request.POST or None, project=project)
    if request.method == "POST":
        with transaction.atomic():
            project, rights = open_project(request.user, key)
            rights.require_manage()
            if form.is_valid():
                membership, new = Membership.objects.update_or_create(
                    project=project,
                    user=form.person,
                    defaults={"role": form.cleaned_data["role"]},
                )
                if new:
                    tell_member(request.user, membership)
        if form.is_valid():
            return _after_member_change(request, project)
    return _members_page(request, project, rights, form, TeamRoleForm(), form.reasons())


def _members_page(request, project, rights, form, team_form, reasons):
    return render(
        request,
        "projects/members.html",
        {
            "project": project,
            "rights": rights,
            "form": form,
            "team_form": team_form,
            "any_teams": Team.objects.exists(),
            "reasons": reasons,
            "memberships": project.memberships.select_related("user"),
            "team_roles": project.team_roles.select_related("team").prefetch_related(
                "team__people"
            ),
            "people": User.objects.working() if rights.manage else [],
        },
        status=422 if reasons else 200,
    )


def add_team(request, key):
    """The same team again only gets another role."""
    if request.method != "POST":
        return redirect("project-members", key)
    form = TeamRoleForm(request.POST)
    with transaction.atomic():
        project, rights = open_project(request.user, key)
        rights.require_manage()
        if form.is_valid():
            new_members = NewMembers(request.user, [project])
            TeamRole.objects.update_or_create(
                project=project,
                team=form.cleaned_data["team"],
                defaults={"role": form.cleaned_data["team_role"]},
            )
            new_members.tell()
    if form.errors:
        blank = MemberForm(project=project)
        return _members_page(request, project, rights, blank, form, form.reasons())
    return _after_member_change(request, project)


@require_POST
def remove_team(request, key, pk):
    with transaction.atomic():
        project, rights = open_project(request.user, key)
        rights.require_manage()
        get_object_or_404(project.team_roles, pk=pk).delete()
    return _after_member_change(request, project)


@require_POST
def remove_member(request, key, pk):
    with transaction.atomic():
        project, rights = open_project(request.user, key)
        rights.require_manage()
        get_object_or_404(project.memberships, pk=pk).delete()
    return _after_member_change(request, project)


def _after_member_change(request, project):
    """Managers can remove themselves, and then perhaps don't see the project any more."""
    if visible_projects(request.user).filter(pk=project.pk).exists():
        return redirect("project-members", project.key)
    return redirect("projects")


def holidays(request):
    """For all projects. The tasks stay where they are when it changes."""
    require_admin(request.user)
    form = HolidayForm(request.POST or None)
    if request.method == "POST":
        with transaction.atomic():
            saved = Holiday.objects.create(**form.cleaned_data) if form.is_valid() else None
        if saved:
            messages.success(
                request, say("{day} “{name}” is a holiday now.", day=saved.day, name=saved.name)
            )
            return redirect("holidays")
    return render(
        request,
        "projects/holidays.html",
        {"form": form, "holidays": Holiday.objects.all(), "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )


@require_POST
def remove_holiday(request, pk):
    require_admin(request.user)
    with transaction.atomic():
        get_object_or_404(Holiday, pk=pk).delete()
    return redirect("holidays")
