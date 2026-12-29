from django import forms

from projects.access import managed_projects
from projects.models import LISTED
from workshop.forms import BaseForm
from workshop.says import later, say

from .address import AddressField
from .models import Event


class HookForm(BaseForm):
    address = AddressField(
        label=later("Address"),
        max_length=1000,
        help_text=later(
            "Where the other system receives messages, like https://example.org/tasks."
        ),
        error_messages={
            "required": later("Enter the address of the other system."),
            "max_length": later("Address: at most 1000 characters, please."),
        },
    )
    hook_project = forms.ChoiceField(
        label=later("Project"),
        required=False,
        error_messages={"invalid_choice": later("Project: choose one from the list.")},
    )
    event = forms.MultipleChoiceField(
        label=later("Events"),
        choices=Event,
        widget=forms.CheckboxSelectMultiple,
        error_messages=dict.fromkeys(
            ["required", "invalid_choice"], later("Choose at least one event.")
        ),
    )

    def __init__(self, data=None, *, user):
        super().__init__(data)
        self.user = user
        self.found = {p.key: p for p in managed_projects(user).filter(LISTED).order_by("key")}
        empty = say("— everything —") if user.is_admin else say("— choose —")
        self.fields["hook_project"].choices = [("", empty), *((key, key) for key in self.found)]

    def clean_hook_project(self):
        key = self.cleaned_data["hook_project"]
        if not key and not self.user.is_admin:
            raise forms.ValidationError(
                say("Project: choose one. Only the administrator can do this for everything.")
            )
        return self.found.get(key)
