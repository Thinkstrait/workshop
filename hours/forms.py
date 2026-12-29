from datetime import timedelta

from django import forms
from django.db.models import Q
from django.utils import timezone

from people.models import User
from projects.models import WORKING_ROLES
from tasks.forms import PersonField, TaskNumberField
from workshop.forms import BaseForm, day_field, text_field, version_field
from workshop.says import later, say

from .amounts import HOW, read_minutes, show
from .models import WorkKind
from .services import EARLIEST, kind_for

MOST_IN_A_WEEK = 7 * 24 * 60


class TimeField(forms.CharField):
    """Hours, as a number of minutes."""

    def __init__(self, **kwargs):
        attrs = {"autocomplete": "off", "placeholder": "1:30", "maxlength": 20}
        super().__init__(widget=forms.TextInput(attrs=attrs), **kwargs)

    def clean(self, value):
        minutes = read_minutes(super().clean(value))
        if minutes is None:
            raise forms.ValidationError(
                say("{label}: enter the hours {HOW}.", label=self.label, HOW=HOW)
            )
        return minutes

    def prepare_value(self, value):
        return show(value) if isinstance(value, int) else value


class EntryForm(BaseForm):
    day = day_field(later("Day"), later("Enter the day."))
    time = TimeField(
        label=later("Hours"), error_messages={"required": later("Enter the hours, {HOW}.", HOW=HOW)}
    )
    work_kind = forms.ModelChoiceField(
        label=later("Kind of work"),
        queryset=WorkKind.objects.none(),
        empty_label=None,
        error_messages={
            "required": later("Choose the kind of work."),
            "invalid_choice": later("Kind of work: choose one from the list."),
        },
    )
    note = text_field(later("Note"), max_length=500)
    for_person = PersonField(
        label=later("Person"),
        empty_label=None,
        error_messages={
            "invalid_choice": later(
                "Hours are only possible for a manager or worker of this project."
            )
        },
    )
    version = version_field()

    def __init__(self, data=None, *, task, user, rights, entry=None):
        """entry: the one that is to be changed; otherwise it is for a new one"""
        self.owner = entry.user if entry else user
        kinds = Q(active=True)
        if entry:
            initial = {
                "day": entry.day,
                "time": entry.minutes,
                "work_kind": entry.kind_id,
                "note": entry.note,
                "for_person": entry.user_id,
                "version": entry.version,
            }
            kinds |= Q(pk=entry.kind_id)
        else:
            initial = {
                "day": timezone.localdate(),
                "work_kind": kind_for(user, task).pk,
                "for_person": user.pk,
            }
        super().__init__(data, initial=initial)
        self.fields["work_kind"].queryset = WorkKind.objects.filter(kinds)
        if rights.manage:
            workers = Q(member_of__project=task.project_id, member_of__role__in=WORKING_ROLES)
            people = User.objects.filter(workers | Q(pk__in=[self.owner.pk, user.pk]))
            self.fields["for_person"].offer(people.distinct())
        else:
            del self.fields["for_person"]

    def values(self):
        """As in hours.services.change"""
        values = self.cleaned_data
        return {
            "user": values.get("for_person") or self.owner,
            "day": values["day"],
            "minutes": values["time"],
            "kind": values["work_kind"],
            "note": values["note"],
        }


class RowForm(BaseForm):
    task_number = TaskNumberField(
        label=later("Task number"),
        error_messages={"required": later("Enter the number of the task.")},
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["task_number"].widget.attrs["list"] = "tasks"


class KindForm(BaseForm):
    name = text_field(later("Name"), later("The kind of work needs a name."), max_length=100)

    def clean_name(self):
        """One that was taken out before can come back."""
        name = self.cleaned_data["name"]
        kinds = {kind.name.casefold(): kind for kind in WorkKind.objects.all()}
        self.kind = kinds.get(name.casefold()) or WorkKind()
        if self.kind.pk and self.kind.active:
            raise forms.ValidationError(
                say("There is already a kind of work “{kind}”.", kind=self.kind)
            )
        return name

    def save(self):
        self.kind.name, self.kind.active = self.cleaned_data["name"], True
        self.kind.save()
        return self.kind


class WeekHoursForm(BaseForm):
    week_hours = TimeField(
        label=later("Hours per week"),
        error_messages={"required": later("Enter the hours per week, like 38:30.")},
    )
    valid_from = day_field(
        later("Valid from"), later("Enter the day from which the hours are valid.")
    )

    def clean_week_hours(self):
        minutes = self.cleaned_data["week_hours"]
        if minutes > MOST_IN_A_WEEK:
            raise forms.ValidationError(say("A week has only 168 hours."))
        return minutes

    def clean_valid_from(self):
        day = self.cleaned_data["valid_from"]
        if not EARLIEST <= day <= timezone.localdate() + timedelta(days=3660):
            raise forms.ValidationError(say("Valid from: is the year of {day} right?", day=day))
        return day


DIMENSIONS = [
    ("person", later("person")),
    ("project", later("project")),
    ("task", later("task")),
    ("kind", later("kind of work")),
    ("month", later("month")),
]


def _dimension(label):
    return forms.ChoiceField(
        label=label,
        choices=DIMENSIONS,
        error_messages=dict.fromkeys(
            ["required", "invalid_choice"], later("{label}: choose one.", label=label)
        ),
    )


class ReportForm(BaseForm):
    to = day_field(later("To"))
    rows = _dimension(later("Rows"))
    across = _dimension(later("Across"))

    def clean(self):
        values = super().clean()
        if values.get("from") and values.get("to") and values["to"] < values["from"]:
            self.add_error("to", say("The period ends before it begins."))
        if values.get("rows") and values.get("rows") == values.get("across"):
            self.add_error("across", say("Choose two different things for the rows and across."))
        return values


# In a class, Python doesn't allow this name.
ReportForm.base_fields = {"from": day_field(later("From")), **ReportForm.base_fields}
