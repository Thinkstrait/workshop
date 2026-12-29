from django import forms
from django.utils import timezone

from documents.models import MEGABYTE, Limits
from people.models import choice_labels
from workshop.amounts import shortest
from workshop.forms import BaseForm, FilesField, LongTextField, day_field
from workshop.says import later, say

from .models import Answer, Rule
from .services import possible_approvers


class AskForm(BaseForm):
    question = LongTextField(
        label=later("Question"),
        rows=2,
        max_length=2000,
        help_text=later("For example: Is the colour of the window frames all right?"),
        error_messages={
            "required": later("Write what has to be decided."),
            "max_length": later("Question: at most 2000 characters, please."),
        },
    )
    files = FilesField(label=later("Files"), most=20)
    approver = forms.MultipleChoiceField(
        label=later("Who decides?"),
        error_messages={
            "required": later("Tick at least one person who decides."),
            "invalid_choice": later("Somebody whom you have ticked can't be asked any more."),
        },
    )
    rule = forms.ChoiceField(
        label=later("How many have to agree?"),
        choices=Rule,
        error_messages={
            "invalid_choice": later("How many have to agree? Choose one from the list.")
        },
    )
    last_day = day_field(later("Last day"))
    without_answer = forms.ChoiceField(
        label=later("Whoever hasn't answered by then"),
        choices=Answer.choices,
        initial=Answer.REFUSED,
        required=False,
        help_text=later("Only with a last day"),
        error_messages={"invalid_choice": later("Without an answer: choose agreed or refused.")},
    )
    is_condition = forms.BooleanField(
        label=later("The task can't be finished before this is agreed"), required=False
    )

    def __init__(self, data=None, files=None, *, project):
        super().__init__(data, files)
        self.fields["files"].widget.attrs["data-testid"] = "question-files"
        ours, clients = possible_approvers(project)
        self.people = {str(one.pk): one for one in [*ours, *clients]}
        self.labels = {str(pk): text for pk, text in choice_labels(self.people.values()).items()}
        self.fields["approver"].choices = list(self.labels.items())
        ticked = set(self.data.getlist("approver")) if self.is_bound else set()
        self.groups = [
            (name, [(str(one.pk), self.labels[str(one.pk)], str(one.pk) in ticked) for one in some])
            for name, some in ((say("Clients"), clients), (say("Ours"), ours))
            if some
        ]

    def clean_approver(self):
        return [self.people[number] for number in dict.fromkeys(self.cleaned_data["approver"])]

    def clean_last_day(self):
        day = self.cleaned_data["last_day"]
        if day and day < timezone.localdate():
            raise forms.ValidationError(say("Last day: {day} is over already.", day=day))
        return day

    def clean_without_answer(self):
        return self.cleaned_data["without_answer"] or Answer.REFUSED

    def clean_files(self):
        limit = Limits.now().file
        for upload in self.cleaned_data["files"]:
            if upload.size > limit * MEGABYTE:
                raise forms.ValidationError(
                    say(
                        "“{name}” is too large. A file can have {limit} megabytes.",
                        name=upload.name,
                        limit=shortest(limit),
                    )
                )
        return self.cleaned_data["files"]
