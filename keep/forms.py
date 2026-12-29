from django import forms

from projects.models import Project
from workshop.forms import BaseForm
from workshop.says import later, listed, say


class KeepForm(BaseForm):
    years = forms.IntegerField(
        label=later("Years"),
        required=False,
        min_value=0,
        max_value=100,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
        help_text=later(
            "Since the project was put in the archive. 0: at once. Empty: everything stays."
        ),
        error_messages={
            name: later("Years: enter a whole number from 0 to 100, or nothing.")
            for name in ("invalid", "min_value", "max_value")
        },
    )

    def __init__(self, data=None, *, rule):
        keys = ", ".join(sorted(rule.excluded.values_list("key", flat=True))) if rule.pk else ""
        super().__init__(data, initial={"years": rule.years, "except": keys})
        self.fields["except"] = forms.CharField(
            label=say("Except"),
            required=False,
            widget=forms.TextInput(attrs={"autocomplete": "off", "data-testid": "except"}),
            help_text=say(
                "Keys of projects with commas between them, for example because of a lawsuit: they keep everything."
            ),
        )

    def clean(self):
        values = super().clean()
        keys = {key.strip().upper() for key in values.get("except", "").split(",")} - {""}
        projects = list(Project.objects.filter(key__in=keys))
        if unknown := sorted(keys - {project.key for project in projects}):
            self.add_error(
                "except", say("Except: there is no project {keys}.", keys=listed(unknown))
            )
        values["projects"] = projects
        return values
