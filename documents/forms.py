from django import forms

from workshop.forms import BaseForm, LongTextField, NumberField, text_field, version_field
from workshop.says import later, say

from .models import Folder, Kind
from .services import INTO_ITSELF


def _file_field(label, limit):
    return forms.FileField(
        label=label,
        max_length=255,
        allow_empty_file=True,
        help_text=say("At most {limit} megabytes.", limit=limit),
        error_messages={
            "required": say("Choose a file first."),
            "max_length": say("The name of the file is too long."),
        },
    )


class FolderChoice(forms.ModelChoiceField):
    """The folders that the person sees, with their way. The first entry is the top."""

    def __init__(self, label=later("Folder")):
        super().__init__(
            Folder.objects.none(),
            label=label,
            required=False,
            empty_label=later("— at the top —"),
            error_messages={
                "invalid_choice": later("This folder doesn't exist any more. Choose another.")
            },
        )

    def offer(self, folders, moving=None):
        """moving: the folder that is to be moved, if it isn't about a document"""
        self.moving = moving
        self.folders = {folder.pk: folder for folder in folders}
        possible = [folder for folder in folders if moving not in folder.path]
        self.choices = [("", self.empty_label)] + [(one.pk, one.way) for one in possible]

    def to_python(self, value):
        if value in self.empty_values:
            return None
        if not str(value).isdecimal() or int(value) not in self.folders:
            raise forms.ValidationError(self.error_messages["invalid_choice"], "invalid_choice")
        folder = self.folders[int(value)]
        if self.moving in folder.path:
            raise forms.ValidationError(INTO_ITSELF)
        return folder

    def validate(self, value):
        pass  # to_python has found it


def _managers_only(label=later("Only for managers"), **kwargs):
    return forms.BooleanField(label=label, required=False, **kwargs)


class NewFolderForm(BaseForm):
    folder_name = text_field(later("New folder"), later("A folder needs a name."), max_length=100)
    managers_only = _managers_only()

    def __init__(self, *args, manage, **kwargs):
        super().__init__(*args, **kwargs)
        if not manage:
            del self.fields["managers_only"]


class FolderForm(BaseForm):
    rename = text_field(later("Name"), later("A folder needs a name."), max_length=100)
    move_to = FolderChoice(later("In the folder"))
    limited = _managers_only(
        widget=forms.CheckboxInput(attrs={"data-testid": "limit-folder"}),
        help_text=later("With everything in it, also in the folders inside."),
    )
    for_clients = forms.BooleanField(
        label=later("Clients see what is released here"),
        required=False,
        help_text=later(
            "Only documents directly in this folder; a folder inside has its own tick. It counts when the project shows documents to its clients."
        ),
    )
    version = version_field()

    def __init__(self, *args, shelf, folder, **kwargs):
        initial = {
            "rename": folder.name,
            "move_to": folder.parent_id,
            "limited": folder.managers_only,
            "for_clients": folder.for_clients,
            "version": folder.edits,
        }
        super().__init__(*args, initial=initial, **kwargs)
        self.folder = folder
        self.fields["move_to"].offer(list(shelf.folders.values()), moving=folder)
        if not shelf.rights.manage:
            del self.fields["limited"], self.fields["for_clients"]

    def clean(self):
        values = super().clean()
        values.setdefault("limited", self.folder.managers_only)
        values.setdefault("for_clients", self.folder.for_clients)
        above = values.get("move_to")
        limited = values["limited"] or (above and above.limited)
        if "for_clients" in self.fields and values["for_clients"] and limited:
            self.add_error(
                "for_clients",
                say("What only managers see can't be for clients. Take out one of the two."),
            )
        return values


class DocumentForm(BaseForm):
    title = text_field(later("Title"), later("A document needs a title."), max_length=250)
    description = LongTextField(label=later("Description"), required=False, rows=3)
    kind = forms.ChoiceField(
        label=later("Kind"),
        choices=Kind,
        error_messages={"required": later("Choose what kind it is.")},
    )


class NewDocumentForm(DocumentForm):
    def __init__(self, *args, limit, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["file"] = _file_field(say("File"), limit)
        self.fields["file"].widget.attrs["data-testid"] = "file"


class EditDocumentForm(DocumentForm):
    move_to = FolderChoice()
    still_limited = _managers_only(
        widget=forms.CheckboxInput(attrs={"data-testid": "still-limited"}),
        help_text=later(
            "It comes from a folder that was only for managers. Without the tick everybody who sees its folder can see it."
        ),
    )
    version = version_field()

    def __init__(self, *args, shelf, document, **kwargs):
        initial = {
            "title": document.title,
            "description": document.description,
            "kind": document.kind,
            "move_to": document.folder_id,
            "still_limited": document.managers_only,
            "version": document.edits,
        }
        super().__init__(*args, initial=initial, **kwargs)
        self.fields["move_to"].offer(list(shelf.folders.values()))
        if not document.managers_only:
            del self.fields["still_limited"]


class VersionForm(BaseForm):
    note = LongTextField(label=later("What has changed"), required=False, rows=2)

    def __init__(self, *args, limit, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["new_file"] = _file_field(say("New version"), limit)
        self.fields["new_file"].widget.attrs["data-testid"] = "new-file"
        self.order_fields(["new_file", "note"])


class SendBackForm(BaseForm):
    reason = LongTextField(
        label=later("Reason"),
        rows=2,
        error_messages={
            "required": later("Give a reason, so that it's clear what has to be changed.")
        },
    )


class LinkForm(BaseForm):
    task_number = forms.CharField(
        label=later("Number of the task"),
        max_length=20,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
        error_messages={
            "required": later("Enter the number of a task."),
            "max_length": later("Enter the number of a task, like 12."),
        },
    )


class FindForm(BaseForm):
    search = forms.CharField(
        label=later("Words"), required=False, widget=forms.TextInput(attrs={"type": "search"})
    )


def _limit_field(label, help_text):
    return NumberField(
        label=label,
        places=6,
        most=999_999_999,
        example=later("20 or 0.5"),
        missing=later("{label}: enter a number.", label=label),
        help_text=help_text,
    )


class LimitsForm(BaseForm):
    file_limit = _limit_field(later("A file (megabytes)"), later("For each version of a document."))
    project_limit = _limit_field(
        later("All documents of a project (megabytes)"),
        later("Together with the older versions and with what is in the bin."),
    )
