from django import forms

from people.models import User, choice_labels
from projects.access import reported_projects
from projects.models import Project
from workshop.forms import BaseForm, text_field
from workshop.says import later, say

from .models import SEND_ON
from .table import SHOWS


class TableForm(BaseForm):
    """What stands in the rows, the columns and the cells. The filters are those of tasks.forms.ListForm."""

    rows = forms.ChoiceField(label=later("Rows"))
    across = forms.ChoiceField(label=later("Columns"))
    cell_shows = forms.ChoiceField(label=later("In the cells"), choices=list(SHOWS.items()))
    for_project = forms.ModelChoiceField(
        label=later("Project"),
        queryset=Project.objects.none(),
        to_field_name="key",
        required=False,
        empty_label=later("— all projects —"),
    )

    def __init__(self, table):
        """table: a tables.table.Table. The form only shows it; Table reads the address itself."""
        names = [(one.name, one.label) for one in table.dimensions.values()]
        super().__init__(
            initial={
                "rows": table.down.name if table.down else "project",
                "across": table.beside.name if table.beside else "status",
                "cell_shows": table.shows,
                "for_project": table.project and table.project.key,
            }
        )
        self.fields["rows"].choices = self.fields["across"].choices = names
        project = self.fields["for_project"]
        project.queryset = reported_projects(table.user).order_by("key")
        project.label_from_instance = lambda one: one.key


class NameForm(BaseForm):
    table_name = text_field(
        later("Save this table as"), later("Give the table a name first."), max_length=100
    )


class PeopleField(forms.CharField):
    """Names with commas in between. A name can have a comma itself, so the longest that fits counts."""

    def __init__(self, **kwargs):
        super().__init__(required=False, max_length=5000, **kwargs)

    def clean(self, value):
        parts = [part.strip() for part in super().clean(value).split(",")]
        people = {one.pk: one for one in User.objects.working()}
        by_name = {}
        for pk, label in choice_labels(people.values()).items():
            for name in {people[pk].name, people[pk].email, label}:
                by_name.setdefault(name.casefold(), []).append(people[pk])
        found, reasons = [], []
        while parts:
            if not parts[0]:
                parts.pop(0)
                continue
            for size in range(min(len(parts), 5), 0, -1):
                name = ", ".join(parts[:size])
                if same := by_name.get(name.casefold()):
                    break
            else:
                reasons.append(
                    say(
                        "{label}: there is nobody called “{parts}”.",
                        label=self.label,
                        parts=parts[0],
                    )
                )
            if same and len(same) > 1:
                reasons.append(
                    say(
                        "{label}: there are several people called “{name}”. Write the e-mail address instead.",
                        label=self.label,
                        name=name,
                    )
                )
            elif same:
                found.append(same[0])
            del parts[:size]
        if reasons:
            raise forms.ValidationError(reasons)
        return list(dict.fromkeys(found))


class SendingForm(BaseForm):
    send_to = PeopleField(
        label=later("Send to"), widget=forms.TextInput(attrs={"autocomplete": "off"})
    )
    send_on = forms.MultipleChoiceField(
        label=later("On"),
        choices=[(label, later(label)) for label in SEND_ON.values()],
        required=False,
        widget=forms.SelectMultiple(attrs={"size": len(SEND_ON)}),
        error_messages={"invalid_choice": later("On: choose days from the list.")},
    )

    def __init__(self, data=None, *, table):
        everybody = choice_labels(User.objects.working())
        names = [everybody[one.pk] for one in table.send_to.all() if one.pk in everybody]
        super().__init__(
            data,
            prefix=None,
            auto_id=f"id_%s_{table.pk}",
            initial={
                "send_to": ", ".join(names),
                "send_on": [label for day, label in SEND_ON.items() if day in table.send_on],
            },
        )

    def clean(self):
        values = super().clean()
        if self.errors:
            return values
        people, days = values["send_to"], values["send_on"]
        if people and not days:
            self.add_error("send_on", say("Choose the days on which the table is sent."))
        if days and not people:
            self.add_error("send_to", say("Name the people who get the table."))
        return values

    @property
    def days(self):
        return [day for day, label in SEND_ON.items() if label in self.cleaned_data["send_on"]]
