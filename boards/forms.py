from django import forms

from custom.models import Status, find
from workshop.forms import BaseForm, text_field
from workshop.says import later, say

from .models import Board, Lanes

MOST = 9999


def read_statuses(text, statuses):
    """The statuses in a text with commas, and the names in it that mean nothing. A name can have
    commas itself, so the longest one that fits counts."""
    parts, found, unknown = text.split(","), [], []
    while parts:
        if not parts[0].strip():
            parts.pop(0)
            continue
        for size in range(len(parts), 0, -1):
            if status := find(statuses, ",".join(parts[:size])):
                found.append(status)
                break
        else:
            size = 1
            unknown.append(parts[0].strip())
        del parts[:size]
    return found, unknown


class BoardForm(BaseForm):
    name = text_field(later("Name"), later("A board needs a name."), max_length=100)
    statuses = forms.CharField(
        label=later("Statuses"),
        max_length=5000,
        widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false"}),
        error_messages={"required": later("A board needs at least one status.")},
    )
    lanes = forms.ChoiceField(
        label=later("Lanes"),
        choices=Lanes,
        initial=Lanes.NONE,
        required=False,
        error_messages={"invalid_choice": later("Lanes: choose one from the list.")},
    )

    def __init__(self, data=None, *, project, board=None):
        self.project, self.board = project, board
        self.all_statuses = list(Status.objects.all())
        initial = {}
        if board:
            names = [column.status.shown for column in board.columns.select_related("status")]
            initial = {"name": board.name, "lanes": board.lanes, "statuses": ", ".join(names)}
        super().__init__(data, initial=initial)
        possible = ", ".join(status.shown for status in self.all_statuses)
        self.fields["statuses"].help_text = say(
            "One column for each, in this order, with commas between them. There are: {possible}.",
            possible=possible,
        )

    def clean_name(self):
        name = self.cleaned_data["name"]
        others = self.project.boards.filter(for_stretch=False).exclude(
            pk=self.board and self.board.pk
        )
        if any(name.casefold() == other.name.casefold() for other in others):
            raise forms.ValidationError(
                say("There is already a board “{name}” in this project.", name=name)
            )
        return name

    def clean_statuses(self):
        found, unknown = read_statuses(self.cleaned_data["statuses"], self.all_statuses)
        if unknown:
            names = ", ".join(f"“{name}”" for name in unknown)
            raise forms.ValidationError(say("Statuses: there is no status {names}.", names=names))
        if not found:
            raise forms.ValidationError(say("A board needs at least one status."))
        for status in found:
            if found.count(status) > 1:
                raise forms.ValidationError(
                    say("Statuses: “{status}” is there twice.", status=status)
                )
        return found

    def save(self):
        """The columns that stay keep their limits."""
        values = self.cleaned_data
        board = self.board or Board(project=self.project)
        board.name, board.lanes = values["name"], values["lanes"] or Lanes.NONE
        board.save()
        board.columns.exclude(status__in=values["statuses"]).delete()
        for position, status in enumerate(values["statuses"]):
            board.columns.update_or_create(status=status, defaults={"position": position})
        return board


class LimitForm(BaseForm):
    limit = forms.IntegerField(
        label=later("Limit"),
        required=False,
        min_value=1,
        max_value=MOST,
        error_messages=dict.fromkeys(
            ["invalid", "min_value", "max_value"],
            later(
                "The limit must be a whole number from 1 to {MOST}, or empty for no limit.",
                MOST=MOST,
            ),
        ),
    )
