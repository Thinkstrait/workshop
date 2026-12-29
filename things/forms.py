from django import forms

from workshop.forms import BaseForm, day_field, text_field
from workshop.says import later, say

from .models import Thing


class ThingForm(BaseForm):
    name = text_field(later("Name"), later("A thing needs a name."), max_length=100)
    how_many = forms.IntegerField(
        label=later("How many"),
        min_value=0,
        max_value=9999,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
        error_messages=dict.fromkeys(
            ["required", "invalid", "min_value", "max_value"],
            later("How many: enter a whole number, like 2."),
        ),
    )


class ReservationForm(BaseForm):
    thing = forms.ModelChoiceField(
        label=later("Thing"),
        queryset=Thing.objects.none(),
        empty_label=later("— choose —"),
        error_messages=dict.fromkeys(["required", "invalid_choice"], later("Choose a thing.")),
    )
    to = day_field(later("To, including that day"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["thing"].queryset = Thing.objects.filter(how_many__gt=0)

    def clean(self):
        values = super().clean()
        if "to" not in self.errors:
            values["to"] = values.get("to") or values.get("from")
            if values.get("from") and values["to"] < values["from"]:
                self.add_error("to", say("The last day can't be before the first day."))
        return values


# In a class, Python doesn't allow this name.
_fields = ReservationForm.base_fields
ReservationForm.base_fields = {
    "thing": _fields["thing"],
    "from": day_field(later("From"), later("Enter the first day of the reservation.")),
    "to": _fields["to"],
}
