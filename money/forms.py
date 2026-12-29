from datetime import timedelta

from django import forms
from django.utils import timezone

from hours.services import EARLIEST
from people.models import User
from projects.models import LISTED, Project
from tasks.forms import PersonField, TaskNumberField
from workshop.forms import (
    BaseForm,
    MoneyField,
    NumberField,
    day_field,
    text_field,
    version_field,
)
from workshop.says import later, say

from .models import COST_KINDS, BudgetLine, Cost, Kind, Rate


def _sensible(label, day):
    if day and not EARLIEST <= day <= timezone.localdate() + timedelta(days=3660):
        raise forms.ValidationError(
            say("{label}: is the year of {day} right?", label=label, day=day)
        )
    return day


def _choice(label, choices):
    return forms.ChoiceField(
        label=label,
        choices=choices,
        error_messages=dict.fromkeys(
            ["required", "invalid_choice"], later("{label}: choose one.", label=label)
        ),
    )


class RateForm(BaseForm):
    person = PersonField(
        label=later("Person"),
        empty_label=later("— choose —"),
        error_messages=dict.fromkeys(["required", "invalid_choice"], later("Choose the person.")),
    )
    rate = MoneyField(
        label=later("Rate per hour (€)"),
        example=later("80 or 62.50"),
        missing=later("Enter the rate per hour."),
    )
    valid_from = day_field(
        later("Valid from"), later("Enter the day from which the rate is valid.")
    )
    project = forms.ModelChoiceField(
        label=later("Only for the project"),
        queryset=Project.objects.filter(LISTED),
        to_field_name="key",
        required=False,
        empty_label=later("— all projects —"),
        error_messages={"invalid_choice": later("Project: choose one from the list.")},
    )

    def __init__(self, data=None):
        super().__init__(data)
        self.fields["person"].offer(User.objects.ours())
        self.fields["person"].required = True

    def clean_valid_from(self):
        return _sensible(say("Valid from"), self.cleaned_data["valid_from"])

    def save(self):
        """Another one for the same day takes the place of the first."""
        values = self.cleaned_data
        rate, _ = Rate.objects.update_or_create(
            user=values["person"],
            project=values["project"],
            valid_from=values["valid_from"],
            defaults={"cents": values["rate"]},
        )
        return rate


class CostForm(BaseForm):
    day = day_field(later("Day"), later("Enter the day."))
    text = text_field(later("Text"), later("Write what the cost is for."), max_length=500)
    cost_kind = _choice(later("Kind"), COST_KINDS)
    amount = NumberField(
        label=later("Amount"),
        places=3,
        most=999_999,
        example="12.5",
        missing=later("Enter the amount, like 12.5."),
    )
    unit = text_field(later("Unit"), max_length=50)
    price = MoneyField(
        label=later("Price per unit (€)"), missing=later("Enter the price per unit.")
    )
    task_number = TaskNumberField(label=later("Task number"), required=False)
    version = version_field()

    def __init__(self, data=None, *, project, cost=None):
        """cost: the one that is to be changed; otherwise it is for a new one"""
        self.project, self.cost = project, cost
        initial = {"day": timezone.localdate()}
        if cost:
            initial = {
                "day": cost.day,
                "text": cost.text,
                "cost_kind": cost.kind,
                "amount": cost.amount,
                "unit": cost.unit,
                "price": cost.price,
                "task_number": cost.task_id,
                "version": cost.version,
            }
        super().__init__(data, initial=initial)
        self.fields["unit"].widget.attrs["placeholder"] = say("m², h, piece")

    def clean_day(self):
        return _sensible(say("Day"), self.cleaned_data["day"])

    def clean_amount(self):
        if not self.cleaned_data["amount"]:
            raise forms.ValidationError(say("Amount: enter more than 0."))
        return self.cleaned_data["amount"]

    def clean_task_number(self):
        number = self.cleaned_data["task_number"]
        if number and not self.project.tasks.filter(pk=number).exists():
            raise forms.ValidationError(
                say("Task number: there is no task {number} in this project.", number=number)
            )
        return number

    def save(self):
        values, cost = self.cleaned_data, self.cost or Cost(project=self.project, version=0)
        for name in ("day", "text", "amount", "unit", "price"):
            setattr(cost, name, values[name])
        cost.kind, cost.task_id = values["cost_kind"], values["task_number"]
        cost.version += 1
        cost.save()
        return cost


class BudgetForm(BaseForm):
    name = text_field(later("Name"), later("The line needs a name."))
    budget_kind = _choice(later("Kind"), Kind.choices)
    amount = MoneyField(label=later("Amount (€)"), missing=later("Enter the amount."))

    def save(self, project):
        values = self.cleaned_data
        return BudgetLine.objects.create(
            project=project, name=values["name"], kind=values["budget_kind"], cents=values["amount"]
        )


class PeriodForm(BaseForm):
    to = day_field(later("To"), later("Enter the last day of the period."))

    def clean(self):
        values = super().clean()
        if values.get("from") and values.get("to") and values["to"] < values["from"]:
            self.add_error("to", say("The period ends before it begins."))
        return values


# In a class, Python doesn't allow this name.
PeriodForm.base_fields = {
    "from": day_field(later("From"), later("Enter the first day of the period.")),
    **PeriodForm.base_fields,
}


class PaidForm(BaseForm):
    paid_on = day_field(later("Paid on"))

    def clean_paid_on(self):
        return _sensible(say("Paid on"), self.cleaned_data["paid_on"])
