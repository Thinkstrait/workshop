from django import forms

from workshop.forms import BaseForm, day_field
from workshop.says import later

from .models import Kind


class FilterForm(BaseForm):
    filter_day = day_field(later("Day"))
    filter_person = forms.CharField(
        label=later("Person"),
        required=False,
        max_length=254,
        widget=forms.TextInput(attrs={"list": "names"}),
    )
    filter_kind = forms.ChoiceField(
        label=later("Kind"), required=False, choices=[("", later("— all —")), *Kind.choices]
    )
