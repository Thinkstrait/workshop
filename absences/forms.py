from datetime import timedelta

from django import forms
from django.utils import timezone

from hours.services import EARLIEST
from workshop.forms import BaseForm, NumberField, day_field
from workshop.says import later, say

from .models import Why


class AbsenceForm(BaseForm):
    first = day_field(later("First day"), later("Enter the first day."))
    last = day_field(later("Last day"))
    why = forms.ChoiceField(
        label=later("Why"),
        choices=Why,
        error_messages=dict.fromkeys(
            ["required", "invalid_choice"], later("Why: choose holiday, training or sick.")
        ),
    )
    half = forms.BooleanField(label=later("Only half days"), required=False)

    def clean(self):
        values = super().clean()
        first = values.get("first")
        if "last" not in self.errors:
            values["last"] = last = values.get("last") or first
            if first and last < first:
                self.add_error("last", say("The last day can't be before the first day."))
        far = timezone.localdate() + timedelta(days=3660)
        for name in ("first", "last"):
            day = values.get(name)
            if day and not EARLIEST <= day <= far:
                self.add_error(name, say("Is the year of {day} right?", day=day))
        return values


class HolidaysForm(BaseForm):
    holidays_per_year = NumberField(
        label=later("Holidays per year"),
        places=1,
        most=366,
        example=later("30 or 27.5"),
        missing=later("Enter the number of holidays per year."),
    )

    def clean_holidays_per_year(self):
        number = self.cleaned_data["holidays_per_year"]
        if number * 2 % 1:
            raise forms.ValidationError(say("Holidays per year: only whole and half days."))
        return number
