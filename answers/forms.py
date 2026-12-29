from django import forms

from tasks.models import Priority
from workshop.forms import BaseForm, NumberField
from workshop.says import later


def _hours(label):
    return NumberField(label=label, places=2, most=9999, example=later("4 or 1.5"))


class TimeForm(BaseForm):
    priority = forms.ChoiceField(
        label=later("Priority"),
        choices=Priority,
        initial=Priority.NORMAL,
        error_messages=dict.fromkeys(
            ["required", "invalid_choice"], later("Priority: choose one from the list.")
        ),
    )
    first_answer = _hours(later("First answer (hours)"))
    solution = _hours(later("Solution (hours)"))
