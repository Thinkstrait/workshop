from django import forms

from projects.forms import KeyField, clean_key_of
from tasks.forms import TaskNumberField
from tasks.models import Task
from workshop.forms import BaseForm, day_field, text_field
from workshop.says import later, say

from .services import ONLY_TASKS, Parts


def _box(label, help_text=""):
    return forms.BooleanField(label=label, help_text=help_text, initial=True, required=False)


class SourceField(forms.ModelChoiceField):
    """A choice of keys"""

    def __init__(self, label, missing, **kwargs):
        super().__init__(
            label=label,
            queryset=None,
            to_field_name="key",
            empty_label=later("— choose —"),
            error_messages=dict.fromkeys(["required", "invalid_choice"], missing),
            **kwargs,
        )

    def label_from_instance(self, project):
        more = (
            say(" (template)")
            if project.is_template
            else say(" (archive)")
            if project.archived
            else ""
        )
        return f"{project.key} – {project.name}{more}"


class CopyForm(BaseForm):
    source = SourceField(
        later("Make it from"), later("Choose the template or project from which it is made.")
    )
    name = text_field(later("Name"), later("A project needs a name."))
    key = KeyField()
    first_day = day_field(later("First day"), later("Enter the first day of the new project."))
    with_tasks = _box(
        later("Tasks"),
        later("With subtasks, dependencies, checklists, own fields, estimates, points."),
    )
    with_milestones = _box(later("Milestones"))
    with_boards = _box(later("Boards"))
    with_members = _box(later("Members"), later("With their roles. Only they stay on the tasks."))
    with_folders = _box(later("Folders"), later("Without the documents."))
    with_pages = _box(later("Pages of the wiki"))

    PARTS = ["tasks", "milestones", "boards", "members", "folders", "pages"]

    def __init__(self, data=None, *, projects, initial=None):
        super().__init__(data, initial=initial)
        self.fields["source"].queryset = projects

    clean_key = clean_key_of

    @property
    def boxes(self):
        return [self[f"with_{name}"] for name in self.PARTS]

    @property
    def parts(self):
        return Parts(**{name: self.cleaned_data[f"with_{name}"] for name in self.PARTS})


class InsertForm(BaseForm):
    source = SourceField(later("Template"), later("Choose the template."))
    under = TaskNumberField(
        label=later("Under the task"),
        required=False,
        help_text=later("Its number. Empty: the tasks aren't put under another one."),
    )
    first_day = day_field(
        later("First day"), later("Enter the day on which the first task begins.")
    )

    parts = ONLY_TASKS

    def __init__(self, data=None, *, projects, project, initial=None):
        super().__init__(data, initial=initial)
        self.project = project
        self.fields["source"].queryset = projects

    def clean_under(self):
        number = self.cleaned_data["under"]
        if number is None:
            return None
        task = Task.objects.filter(project=self.project, pk=number).select_related("status").first()
        if task is None:
            raise forms.ValidationError(
                say("There is no task {number} in this project.", number=number)
            )
        return task


class WordsForm(BaseForm):
    """One field for each word in curly brackets"""

    def __init__(self, data, words):
        super().__init__(data)
        self.words = words
        for word in words:
            field = text_field(
                word, say("Enter what is to stand instead of {{{word}}}.", word=word)
            )
            field.widget.attrs |= {"data-testid": "word", "data-word": word, "autocomplete": "off"}
            self.fields[f"word-{word}"] = field

    @property
    def answers(self):
        return {word: self.cleaned_data[f"word-{word}"] for word in self.words}
