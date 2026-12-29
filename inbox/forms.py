from django import forms

from people.models import User
from projects.access import listed_projects
from projects.models import Project
from tasks.forms import PersonField
from workshop.forms import BaseForm, day_field
from workshop.says import later, say

from .models import Reason

# In the order in which people know them from the settings and the inbox
REASONS = [
    (reason.value, reason.label)
    for reason in (
        Reason.MENTIONED,
        Reason.GIVEN,
        Reason.WATCHED,
        Reason.LATE,
        Reason.DUE_TOMORROW,
        Reason.WAITING,
        Reason.NEW_PROJECT,
        Reason.SUMMARY,
        Reason.REPORT,
    )
]
# These can't be switched off
_ALWAYS = [(reason.value, reason.label) for reason in (Reason.ACCOUNT, Reason.KEEP)]
YES, NO, AS_USUAL = "yes", "no", "as usual"


class ProjectField(forms.ModelChoiceField):
    """A choice of keys, of the projects that the person sees"""

    def __init__(self, empty, missing=None, **kwargs):
        """missing: a sentence for the case that none is chosen, if there has to be one"""
        super().__init__(
            queryset=Project.objects.none(),
            to_field_name="key",
            empty_label=empty,
            required=bool(missing),
            error_messages={
                "required": missing,
                "invalid_choice": later("Project: choose one from the list."),
            },
            **kwargs,
        )

    def offer(self, projects):
        self.queryset = projects.order_by("key")

    def label_from_instance(self, project):
        return project.key


def _reason(**kwargs):
    return forms.ChoiceField(
        label=later("Reason"),
        error_messages={"invalid_choice": later("Reason: choose one from the list.")},
        **kwargs,
    )


class FilterForm(BaseForm):
    filter_project = ProjectField(later("— all projects —"), label=later("Project"))
    filter_reason = _reason(
        choices=[("", later("— all reasons —")), *REASONS, *_ALWAYS], required=False
    )
    unread_only = forms.BooleanField(label=later("Only unread"), required=False)

    def __init__(self, data, *, user):
        super().__init__(data)
        self.fields["filter_project"].offer(listed_projects(user))


class LaterForm(BaseForm):
    later_day = day_field(
        later("Remind me on"), later("Enter the day on which the message should come back.")
    )


class ProjectReasonForm(BaseForm):
    project = ProjectField(
        later("— choose —"), later("Choose the project."), label=later("Project")
    )
    project_reason = _reason(choices=REASONS)
    project_wanted = forms.ChoiceField(
        label=later("Messages"),
        choices=[(value, later(str(value))) for value in (YES, NO, AS_USUAL)],
        error_messages=dict.fromkeys(
            ["required", "invalid_choice"], later("Messages: choose yes, no or as usual.")
        ),
    )

    def __init__(self, data=None, *, user):
        super().__init__(data)
        self.fields["project"].offer(listed_projects(user))


class MuteForm(BaseForm):
    mute_project = ProjectField(
        later("— choose —"), later("Choose the project to mute."), label=later("Project")
    )
    mute_until = day_field(
        later("Until, including that day"), later("Enter the day until which it is muted.")
    )

    def __init__(self, data=None, *, user):
        super().__init__(data)
        self.fields["mute_project"].offer(listed_projects(user))


class StandInForm(BaseForm):
    stand_in = PersonField(
        label=later("Person"),
        empty_label=later("— nobody —"),
        error_messages={"invalid_choice": later("Person: choose somebody from the list.")},
    )
    to = day_field(later("To, including that day"))

    def __init__(self, data=None, *, user, now=None):
        """now: the models.StandIn that there is, or None"""
        initial = {"stand_in": now.person_id, "from": now.first, "to": now.last} if now else {}
        super().__init__(data, initial=initial)
        self.fields["stand_in"].offer(User.objects.working().exclude(pk=user.pk))

    def clean(self):
        values = super().clean()
        if not values.get("stand_in"):
            return values
        for name in ("from", "to"):
            if name not in self.errors and not values.get(name):
                self.add_error(name, say(f"Enter the {'first' if name == 'from' else 'last'} day."))
        if values.get("from") and values.get("to") and values["to"] < values["from"]:
            self.add_error("to", say("The period ends before it begins."))
        return values


# In a class, Python doesn't allow this name.
_fields = StandInForm.base_fields
StandInForm.base_fields = {
    "stand_in": _fields["stand_in"], "from": day_field(later("From")), "to": _fields["to"]
}  # fmt: skip


class DayForm(BaseForm):
    day = day_field(later("Day"), later("Enter the day, like 2027-05-14."))

    def clean_day(self):
        day = self.cleaned_data["day"]
        if not 2000 <= day.year <= 2999:
            raise forms.ValidationError(say("Is the year of {day} right?", day=day))
        return day
