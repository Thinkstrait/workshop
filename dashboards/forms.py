from django import forms

from inbox.forms import ProjectField
from projects.access import listed_projects, managed_projects, manages_any, own_projects
from workshop.forms import BaseForm
from workshop.says import later, say

from .blocks import find_view
from .models import Kind


class BlockForm(BaseForm):
    block = forms.ChoiceField(
        label=later("Block"),
        choices=Kind.choices,
        error_messages={
            "required": later("Choose a block."),
            "invalid_choice": later("Block: choose one from the list."),
        },
    )
    block_project = ProjectField(later("— all projects —"), label=later("Project"))
    block_view = forms.CharField(
        label=later("Name of the view"),
        required=False,
        max_length=100,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
        help_text=later("Only for a saved view"),
    )

    def __init__(self, data=None, *, user):
        super().__init__(data)
        self.user = user
        self.fields["block_project"].offer(listed_projects(user))

    def clean(self):
        values = super().clean()
        kind, project = values.get("block"), values.get("block_project")
        if self.errors:
            return values
        if kind == Kind.BUDGET:
            allowed = (
                managed_projects(self.user).filter(pk=project.pk).exists()
                if project
                else manages_any(self.user)
            )
            if not allowed:
                self.add_error("block", say("Only managers can see the budget of a project."))
        if kind == Kind.VIEW:
            self._find_view(values.get("block_view", ""), project)
        else:
            values["block_view"] = ""
        return values

    def _find_view(self, name, project):
        if not name:
            self.add_error("block_view", say("Name of the view: enter the name of a saved view."))
        elif view := find_view(name, self.user, project):
            self.cleaned_data["block_view"] = view.name
        else:
            where = say("in {key}", key=project.key) if project else say("over all projects")
            self.add_error(
                "block_view",
                say(
                    "Name of the view: there is no view “{name}” {where}. A view belongs to the project in whose list it was saved.",
                    name=name,
                    where=where,
                ),
            )


class ShareForm(BaseForm):
    share_with = forms.CharField(
        label=later("Share it with the project"),
        required=False,
        max_length=20,
        widget=forms.TextInput(
            attrs={"autocomplete": "off", "placeholder": "HALL", "list": "own-projects"}
        ),
    )

    def __init__(self, data=None, *, user):
        super().__init__(data)
        self.projects = own_projects(user) & listed_projects(user)

    def clean_share_with(self):
        key = self.cleaned_data["share_with"].strip().upper()
        if not key:
            raise forms.ValidationError(say("Enter the key of the project, like HALL."))
        project = self.projects.filter(key=key).first()
        if not project:
            raise forms.ValidationError(
                say("There is no project {key} in which you are a member.", key=key)
            )
        return project
