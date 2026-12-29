from django import forms

from people.models import User
from tasks.forms import PersonField
from workshop.forms import BaseForm, day_field, text_field
from workshop.says import later, say

from .models import LEVELS, Skill


def _skill_field(label=later("Skill")):
    return forms.ModelChoiceField(
        label=label,
        queryset=Skill.objects.all(),
        empty_label=later("— choose —"),
        error_messages=dict.fromkeys(["required", "invalid_choice"], later("Choose a skill.")),
    )


def _level_field(label):
    return forms.TypedChoiceField(
        label=label,
        choices=[(level, level) for level in LEVELS],
        coerce=int,
        error_messages=dict.fromkeys(
            ["required", "invalid_choice"],
            later("{label}: choose a level from 1 to 3.", label=label),
        ),
    )


class SkillForm(BaseForm):
    name = text_field(later("Name"), later("A skill needs a name."), max_length=100)

    def clean_name(self):
        name = self.cleaned_data["name"]
        names = Skill.objects.values_list("name", flat=True)
        if name.casefold() in (other.casefold() for other in names):
            raise forms.ValidationError(say("There is already a skill “{name}”.", name=name))
        return name


class GiveSkillForm(BaseForm):
    person = PersonField(
        label=later("Person"),
        empty_label=later("— choose —"),
        error_messages=dict.fromkeys(["required", "invalid_choice"], later("Choose a person.")),
    )
    skill = _skill_field()
    level = _level_field(later("Level"))
    valid_until = day_field(later("Valid until"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["person"].offer(User.objects.working())
        self.fields["person"].required = True


class NeededSkillForm(BaseForm):
    skill = _skill_field()
    lowest_level = _level_field(later("Lowest level"))
