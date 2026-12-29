from pathlib import PurePath

from django import forms

from custom.forms import NamedField
from custom.models import TaskType
from documents.models import MEGABYTE, Limits
from documents.reading import picture_type_of
from people.forms import PASSWORD_HINT, email_field, password_field
from people.passwords import refusal_of
from people.signing import why_wrong
from projects.access import workers_of
from tasks.forms import PersonField
from tasks.models import Priority
from workshop.amounts import shortest
from workshop.forms import BaseForm, FilesField, LongTextField, text_field
from workshop.says import later, say

from .models import Door
from .services import MOST_PHOTOS


class InviteForm(BaseForm):
    name = text_field(later("Name"), later("Enter the name of the client."), max_length=100)
    email = email_field(later("Enter the e-mail address of the client."))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["autocomplete"] = "off"

    def clean_email(self):
        return self.cleaned_data["email"].lower()


def _tick(label, help_text=""):
    return forms.BooleanField(label=label, required=False, help_text=help_text)


class DoorForm(BaseForm):
    show_milestones = _tick(later("Milestones"), later("Name, day and progress."))
    show_documents = _tick(
        later("Documents"),
        later("Only released versions, and only in folders that are marked for clients."),
    )
    show_invoices = _tick(later("Invoices"), later("The PDF, and whether they are paid."))
    show_tasks = _tick(
        later("Tasks"),
        later(
            "Only those marked as visible for clients: title, text for the client, last day, and whether they are planned, in work or done."
        ),
    )
    report_type = NamedField(label=later("A report becomes a task of the type"))
    report_to = PersonField(
        label=later("It goes to"),
        empty_label=later("— nobody: the managers are told —"),
        error_messages={
            "invalid_choice": later("It goes to: choose somebody who works in this project.")
        },
    )
    public_form = _tick(
        later("Public form"),
        later(
            "People without an account can report something, too. Whoever knows the address can use it."
        ),
    )

    NAMES = [
        "show_milestones", "show_documents", "show_invoices", "show_tasks",
        "report_type", "report_to", "public_form",
    ]  # fmt: skip

    def __init__(self, data=None, *, project):
        door = Door.of(project)
        types = list(TaskType.objects.exclude(unused_in=project))
        kind = door.report_type if door.report_type in types else types[0]
        initial = {name: getattr(door, name) for name in self.NAMES}
        initial |= {"report_type": kind.name, "report_to": door.report_to_id}
        super().__init__(data, initial=initial)
        self.fields["report_type"].offer(types)
        self.fields["report_to"].offer(workers_of(project))


class PasswordForm(BaseForm):
    """For somebody who is here for the first time: they choose it"""

    password = password_field("new-password", help_text=PASSWORD_HINT)

    def __init__(self, data=None, *, client):
        super().__init__(data)
        self.client = client

    def clean_password(self):
        password = self.cleaned_data["password"]
        if reason := refusal_of(password, self.client.name, self.client.email):
            raise forms.ValidationError(reason)
        return password


class KnownPasswordForm(BaseForm):
    """For a client who has an account already"""

    password = password_field("current-password", help_text=later("The one that you have already."))

    def __init__(self, data=None, *, client):
        super().__init__(data)
        self.client = client

    def clean_password(self):
        password = self.cleaned_data["password"]
        if reason := why_wrong(self.client, password, say("Wrong password at an invitation")):
            raise forms.ValidationError(reason)
        return password


PICTURES = {
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif", ".avif", ".bmp", ".tif", ".tiff"
}  # fmt: skip


class ReportForm(BaseForm):
    title = text_field(later("Title"), later("Say in a few words what it is about."))
    text = LongTextField(
        label=later("What has happened?"),
        rows=5,
        max_length=20_000,
        error_messages={
            "required": later("Describe what has happened."),
            "max_length": later("What has happened: at most 20000 characters, please."),
        },
    )
    photo = FilesField(label=later("Photos"), most=MOST_PHOTOS, what="photos")
    urgent = forms.ChoiceField(
        label=later("How urgent is it?"),
        choices=Priority,
        initial=Priority.NORMAL,
        error_messages=dict.fromkeys(
            ["required", "invalid_choice"], later("How urgent is it? Choose one from the list.")
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["photo"].widget.attrs["accept"] = "image/*"
        self.fields["photo"].help_text = say("Up to {MOST_PHOTOS}.", MOST_PHOTOS=MOST_PHOTOS)

    def clean_photo(self):
        """What our pages do with them doesn't depend on it, so the ending of the name is enough for
        kinds that we don't know by their content."""
        limit = Limits.now().file
        for photo in self.cleaned_data["photo"]:
            ending = PurePath(photo.name).suffix.lower()
            if ending not in PICTURES and picture_type_of(photo) in ("", "image/svg+xml"):
                raise forms.ValidationError(say("“{name}” isn't a photo.", name=photo.name))
            if photo.size > limit * MEGABYTE:
                raise forms.ValidationError(
                    say(
                        "“{name}” is too large. A photo can have {limit} megabytes.",
                        name=photo.name,
                        limit=shortest(limit),
                    )
                )
        return self.cleaned_data["photo"]


class PublicReportForm(ReportForm):
    name = text_field(later("Your name"), later("Enter your name."), max_length=100)
    # People don't see it, see .trap in app.css. Robots fill in everything.
    website = forms.CharField(
        label=later("Leave this empty"),
        required=False,
        widget=forms.TextInput(attrs={"tabindex": "-1", "autocomplete": "off"}),
    )

    field_order = ["name", "title", "text", "photo", "urgent", "website"]

    def clean_website(self):
        if self.cleaned_data["website"]:
            raise forms.ValidationError(
                say(
                    "This looks like it was sent by a robot. Load the page again, and leave the last field empty."
                )
            )
        return ""


class AnswerForm(BaseForm):
    answer = LongTextField(
        label=later("Your answer"),
        rows=3,
        max_length=20_000,
        error_messages={
            "required": later("Write something first."),
            "max_length": later("Your answer: at most 20000 characters, please."),
        },
    )


class NotAcceptForm(BaseForm):
    what_is_wrong = LongTextField(
        label=later("What is wrong?"),
        rows=2,
        max_length=5000,
        error_messages={
            "required": later("Write what is wrong, so that we can put it right."),
            "max_length": later("What is wrong: at most 5000 characters, please."),
        },
    )


class RateForm(BaseForm):
    stars = forms.IntegerField(
        label=later("Stars"),
        min_value=1,
        max_value=5,
        widget=forms.NumberInput(attrs={"min": 1, "max": 5, "step": 1}),
        help_text=later("From 1 (bad) to 5 (very good)"),
        error_messages=dict.fromkeys(
            ["required", "invalid", "min_value", "max_value"], later("Give 1, 2, 3, 4 or 5 stars.")
        ),
    )
    stars_text = LongTextField(
        label=later("What do you want to say about it?"),
        required=False,
        rows=2,
        max_length=5000,
        error_messages={"max_length": later("At most 5000 characters, please.")},
    )
