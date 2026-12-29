from django import forms
from django.utils import timezone

from projects.access import visible_projects
from workshop.forms import BaseForm, day_field, text_field
from workshop.says import later, listed, say


def read_keys(text):
    """The keys of projects with commas between them, in capitals"""
    return list(dict.fromkeys(part.strip().upper() for part in text.split(",") if part.strip()))


class KeyForm(BaseForm):
    name = text_field(
        later("Name"),
        later("The key needs a name."),
        max_length=100,
        help_text=later("Like “time clock at the gate”."),
    )
    may_write = forms.BooleanField(
        label=later("Reading and writing"),
        required=False,
        help_text=later("Without the tick it only reads."),
    )
    projects = text_field(
        later("Projects"),
        max_length=2000,
        help_text=later("Their keys with commas, like HALL, ROOF. Empty: all that you can see."),
    )
    last_day = day_field(later("Last day"))

    def __init__(self, data=None, *, user):
        super().__init__(data)
        self.user = user
        self.fields["last_day"].help_text = say(
            "It still works on this day. Empty: until you withdraw it."
        )

    def clean_projects(self):
        keys = read_keys(self.cleaned_data["projects"])
        found = {
            project.key: project for project in visible_projects(self.user).filter(key__in=keys)
        }
        if missing := [key for key in keys if key not in found]:
            raise forms.ValidationError(
                say(
                    "Projects: there is no project {missing}, or you can't see it.",
                    missing=listed(missing),
                )
            )
        return list(found.values())

    def clean_last_day(self):
        day = self.cleaned_data["last_day"]
        if day and day < timezone.localdate():
            raise forms.ValidationError(say("Last day: this day is over already."))
        return day
