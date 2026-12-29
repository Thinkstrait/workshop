"""The teams, for the administrator. What a team can do in a project is on the page of its members."""

from django import forms
from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from inbox.tell import NewMembers
from workshop.forms import BaseForm, text_field
from workshop.says import later, say

from .models import Team, User, choice_labels
from .views import require_admin


class OnePersonField(forms.ModelChoiceField):
    """People who share a name are shown with their e-mail address."""

    def __init__(self, missing, **kwargs):
        errors = dict.fromkeys(["required", "invalid_choice"], missing)
        super().__init__(
            User.objects.none(), empty_label=later("— choose —"), error_messages=errors, **kwargs
        )

    def offer(self, people):
        self.queryset = people
        self.labels = choice_labels(people)

    def label_from_instance(self, person):
        return self.labels[person.pk]


class TeamForm(BaseForm):
    name = text_field(later("Name"), later("A team needs a name."), max_length=100)
    lead = OnePersonField(later("Choose the lead of the team."), label=later("Lead"))

    def __init__(self, data=None, *, team=None):
        self.team = team
        initial = {"name": team.name, "lead": team.lead_id} if team else None
        super().__init__(data, initial=initial)
        possible = Q(is_active=True)
        if team:  # a lead who is locked by now stays until there is another one
            possible |= Q(pk=team.lead_id)
        self.fields["lead"].offer(User.objects.staff().filter(possible))

    def clean_name(self):
        name = self.cleaned_data["name"]
        others = Team.objects.exclude(pk=self.team and self.team.pk).values_list("name", flat=True)
        if name.casefold() in (other.casefold() for other in others):
            raise forms.ValidationError(say("There is already a team “{name}”.", name=name))
        return name


class AddPersonForm(BaseForm):
    person = OnePersonField(later("Choose the person to add."), label=later("Person"))

    def __init__(self, data=None):
        super().__init__(data)
        self.fields["person"].offer(User.objects.working())


def _change(actor, team, change):
    """Does it, and tells everybody who gets into a project by that."""
    projects = [role.project for role in team.roles.select_related("project")] if team.pk else []
    new_members = NewMembers(actor, projects)
    change()
    new_members.tell()


def teams(request):
    require_admin(request.user)
    form = TeamForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        saved = None
        with transaction.atomic():
            if form.is_valid():
                saved = Team.objects.create(**form.cleaned_data)
                saved.people.add(saved.lead)
        if saved:
            messages.success(
                request, say("The team “{name}” is made. Now add its people.", name=saved.name)
            )
            return redirect("team", saved.pk)
    found = Team.objects.select_related("lead").prefetch_related("people")
    return render(
        request,
        "people/teams.html",
        {"form": form, "teams": found, "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )


def _team_page(request, team, form=None, add_form=None, reasons=()):
    reasons = [*reasons, *(r for one in (form, add_form) if one for r in one.reasons())]
    return render(
        request,
        "people/team.html",
        {
            "team": team,
            "form": form or TeamForm(team=team),
            "add_form": add_form or AddPersonForm(),
            "people": team.people.all(),
            "roles": team.roles.select_related("project"),
            "task_count": team.tasks.open().count(),
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


def team(request, pk):
    require_admin(request.user)
    team = get_object_or_404(Team, pk=pk)
    if request.method != "POST":
        return _team_page(request, team)
    with transaction.atomic():
        team = get_object_or_404(Team, pk=pk)
        form = TeamForm(request.POST, team=team)
        if form.is_valid():
            team.name, team.lead = form.cleaned_data["name"], form.cleaned_data["lead"]
            team.save()
            _change(request.user, team, lambda: team.people.add(team.lead))
    if form.errors:
        return _team_page(request, get_object_or_404(Team, pk=pk), form=form)
    messages.success(request, say("Saved."))
    return redirect("team", pk)


def add_person(request, pk):
    require_admin(request.user)
    if request.method != "POST":
        return redirect("team", pk)
    form = AddPersonForm(request.POST)
    with transaction.atomic():
        team = get_object_or_404(Team, pk=pk)
        if form.is_valid():
            _change(request.user, team, lambda: team.people.add(form.cleaned_data["person"]))
    if form.errors:
        return _team_page(request, team, add_form=form)
    return redirect("team", pk)


def remove_person(request, pk, person):
    require_admin(request.user)
    if request.method != "POST":
        return redirect("team", pk)
    with transaction.atomic():
        team = get_object_or_404(Team, pk=pk)
        is_lead = team.lead_id == person
        if not is_lead:
            team.people.remove(get_object_or_404(team.people, pk=person))
    if is_lead:
        reason = say("{name} is the lead. Choose another lead first.", name=team.lead.name)
        return _team_page(request, team, reasons=[reason])
    return redirect("team", pk)


@require_POST
def delete(request, pk):
    require_admin(request.user)
    with transaction.atomic():
        team = get_object_or_404(Team, pk=pk)
        count = team.tasks.count()
        if not count:
            team.delete()
    if count:
        reason = say(
            f"“{{name}}” can't be deleted: {{count}} task{'s are' if count > 1 else ' is'} given to it.",
            name=team.name,
            count=count,
        )
        return _team_page(request, team, reasons=[reason])
    messages.success(request, say("The team “{name}” is deleted.", name=team.name))
    return redirect("teams")
