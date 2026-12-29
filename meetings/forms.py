from datetime import timedelta

from django import forms
from django.utils import timezone

from hours.services import EARLIEST
from people.models import choice_labels
from tasks.forms import TaskNumberField
from workshop.forms import BaseForm, LongTextField, day_field, text_field, version_field
from workshop.says import later, say

from .days import days_of_series
from .models import Answer, EntryKind, Repeat
from .people import Who, WhoField, members_of
from .services import fingerprint

NUMBER = {"inputmode": "numeric", "autocomplete": "off"}
LONGEST_SERIES = timedelta(days=5 * 366)


def _sensible(label, day):
    if day and not EARLIEST <= day <= timezone.localdate() + timedelta(days=3660):
        raise forms.ValidationError(
            say("{label}: is the year of {day} right?", label=label, day=day)
        )
    return day


def _minutes(label, smallest, missing=None):
    reason = later(
        "{label}: enter a whole number of minutes from {smallest} to 1440.",
        label=label,
        smallest=smallest,
    )
    return forms.IntegerField(
        label=label,
        required=bool(missing),
        min_value=smallest,
        max_value=1440,
        widget=forms.TextInput(attrs=NUMBER),
        error_messages=dict.fromkeys(["invalid", "min_value", "max_value"], reason)
        | {"required": missing},
    )


def _long_text(label, missing=None, rows=3, longest=50_000):
    return LongTextField(
        label=label,
        required=bool(missing),
        rows=rows,
        max_length=longest,
        error_messages={
            "required": missing,
            "max_length": later(
                "{label}: at most {longest} characters, please.", label=label, longest=longest
            ),
        },
    )


class MeetingForm(BaseForm):
    title = text_field(later("Title"), later("A meeting needs a title."))
    day = day_field(later("Day"), later("A meeting needs a day."))
    begin = forms.TimeField(
        label=later("Begins at"),
        input_formats=["%H:%M"],
        widget=forms.TimeInput(
            format="%H:%M", attrs={"placeholder": "HH:MM", "autocomplete": "off", "maxlength": 5}
        ),
        error_messages={
            "required": later("Enter the time at which the meeting begins."),
            "invalid": later("Begins at: enter a time like 9:30 or 14:00."),
        },
    )
    minutes = _minutes(later("Minutes"), 1, later("Enter how many minutes the meeting takes."))
    place = text_field(later("Place"))
    guests = _long_text(later("Guests from outside, one per line"), longest=5000)
    person = forms.MultipleChoiceField(
        label=later("Who takes part"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        error_messages={"invalid_choice": later("Only people of this project can take part.")},
    )

    def __init__(self, data=None, *, project, taking=(), **kwargs):
        """taking: the numbers of those who take part already"""
        super().__init__(data, **kwargs)
        self.people = {one.pk: one for one in members_of(project, taking)}
        self.fields["person"].choices = [
            (str(pk), label) for pk, label in choice_labels(self.people.values()).items()
        ]

    def clean_day(self):
        return _sensible(say("Day"), self.cleaned_data["day"])

    def clean_guests(self):
        """A list of names, each one once"""
        names = {}
        for line in self.cleaned_data["guests"].split("\n"):
            if name := " ".join(line.split()):
                names.setdefault(name.casefold(), name)
        if any(len(name) > 100 for name in names.values()):
            raise forms.ValidationError(say("Guests: a name can have at most 100 characters."))
        return list(names.values())

    def clean_person(self):
        return [self.people[int(pk)] for pk in self.cleaned_data["person"]]


class NewMeetingForm(MeetingForm):
    repeat = forms.ChoiceField(
        label=later("Repeat"),
        choices=Repeat,
        initial=Repeat.NONE,
        error_messages=dict.fromkeys(
            ["required", "invalid_choice"], later("Repeat: choose one from the list.")
        ),
    )
    until = day_field(later("Until"))

    def clean(self):
        values = super().clean()
        first, repeat, until = values.get("day"), values.get("repeat"), values.get("until")
        if repeat == Repeat.NONE:
            self.errors.pop("until", None)  # it means nothing then
            values["until"] = None
        elif repeat and first and "until" not in self.errors:
            if not until:
                self.add_error("until", say("Enter until when the meeting is repeated."))
            elif until < first:
                self.add_error("until", say("Until: this is before the first meeting."))
            elif until - first > LONGEST_SERIES:
                self.add_error(
                    "until", say("Until: a meeting can be repeated for at most five years.")
                )
        if not self.errors:
            self.days = days_of_series(first, repeat, values["until"])
        return values


class EditMeetingForm(MeetingForm):
    for_later = forms.BooleanField(
        label=later("Change this one and all later ones"),
        required=False,
        help_text=later(
            "What you have changed here is changed in all of them. Meetings that already have minutes stay as they are."
        ),
    )
    version = version_field()

    def __init__(self, data=None, *, meeting, participants):
        taking = [one.user_id for one in participants if one.user_id]
        initial = {
            name: getattr(meeting, name)
            for name in ("title", "day", "begin", "minutes", "place", "version")
        }
        initial["guests"] = "\n".join(one.guest for one in participants if one.guest)
        initial["person"] = [str(pk) for pk in taking]
        super().__init__(data, project=meeting.project, taking=taking, initial=initial)
        if not meeting.series_id:
            del self.fields["for_later"]


class AnswerForm(BaseForm):
    answer = forms.ChoiceField(
        label=later("Do you come?"),
        choices=Answer,
        error_messages=dict.fromkeys(
            ["required", "invalid_choice"], later("Choose yes, no or maybe.")
        ),
    )

    def __init__(self, data=None, *, now=""):
        super().__init__(data, initial={"answer": now})
        if not now:
            self.fields["answer"].widget.choices = [("", "—"), *Answer.choices]


class PointForm(BaseForm):
    """For a new point"""

    point_title = text_field(later("New point"), max_length=250)
    task_number = TaskNumberField(label=later("or task number"), required=False)
    point_minutes = _minutes(later("Minutes"), 0)
    presenter = WhoField(later("Who presents"))

    def __init__(self, data=None, *, meeting, participants):
        super().__init__(data)
        self.fields["presenter"].offer(meeting, participants)

    def clean(self):
        values = super().clean()
        if self.errors:
            return values
        if values["point_title"] and values["task_number"]:
            self.add_error(
                "task_number", say("Enter either a title or the number of a task, not both.")
            )
        elif not values["point_title"] and not values["task_number"]:
            self.add_error("point_title", say("A point needs a title, or the number of a task."))
        return values


class EditPointForm(PointForm):
    def __init__(self, data=None, *, meeting, participants, point):
        now = Who(point.presenter, point.presenter_guest)
        BaseForm.__init__(
            self,
            data,
            initial={
                "point_title": point.title,
                "point_minutes": point.minutes,
                "presenter": now.value,
            },
        )
        self.fields["presenter"].offer(meeting, participants, now)
        self.fields["point_title"].label = say("Title")
        del self.fields["task_number"]
        if point.task_id:
            del self.fields["point_title"]

    def clean(self):
        if self.cleaned_data.get("point_title") == "":
            self.add_error("point_title", say("A point needs a title."))
        return self.cleaned_data


class TextForm(BaseForm):
    """The minutes of one point"""

    point_text = _long_text(later("Minutes"))
    seen = forms.CharField(required=False, widget=forms.HiddenInput(attrs={"autocomplete": "off"}))

    def __init__(self, data=None, *, point):
        initial = {"point_text": point.text, "seen": fingerprint(point.text)}
        super().__init__(data, initial=initial, auto_id=f"id_{point.root}_%s")
        self.fields["point_text"].widget.attrs["rows"] = min(max(3, point.text.count("\n") + 2), 20)


class EntryForm(BaseForm):
    """Something that came out of a point; also to correct one"""

    entry_kind = forms.ChoiceField(
        label=later("Kind"),
        choices=EntryKind,
        error_messages=dict.fromkeys(["required", "invalid_choice"], later("Kind: choose one.")),
    )
    entry_text = _long_text(
        later("Text"), later("Write the information, the decision or what is to be done."), 1, 5000
    )
    entry_person = WhoField(later("To do: who"))
    entry_due = day_field(later("To do: last day"))
    replaces = text_field(later("Decision: replaces"), max_length=20)

    def __init__(self, data=None, *, meeting, participants, prefix_id="entry", entry=None):
        initial, now = {}, None
        if entry:
            now = Who(entry.person, entry.person_guest)
            initial = {
                "entry_kind": entry.kind,
                "entry_text": entry.text,
                "entry_person": now.value,
                "entry_due": entry.due,
                "replaces": entry.replaces.label if entry.replaces else "",
            }
            data = data and data.dict() | {"entry_kind": entry.kind}
        super().__init__(data, initial=initial, auto_id=f"id_{prefix_id}_%s")
        self.fields["entry_person"].offer(meeting, participants, now)
        self.fields["replaces"].widget.attrs |= {
            "placeholder": "D-1", "autocomplete": "off", "list": "decisions"
        }  # fmt: skip
        self.entry = entry

    @property
    def used(self):
        """Whether somebody has begun to fill it in"""
        return bool(self.data.get("entry_text", "").strip())

    def clean_entry_due(self):
        return _sensible(say("Last day"), self.cleaned_data["entry_due"])

    def clean_replaces(self):
        """Its number, or None"""
        text = self.cleaned_data["replaces"]
        if not text:
            return None
        digits = text.casefold().removeprefix("d").removeprefix("-").strip()
        if not (digits.isascii() and digits.isdigit() and len(digits) < 10):
            raise forms.ValidationError(say("Replaces: enter the number of a decision, like D-1."))
        return int(digits)

    def clean(self):
        values = super().clean()
        if self.errors:
            return values
        kind, who = values["entry_kind"], values["entry_person"]
        if kind == EntryKind.TO_DO:
            if not who.value:
                self.add_error("entry_person", say("Choose who has to do it."))
            if not values["entry_due"]:
                self.add_error("entry_due", say("Enter the last day for what is to be done."))
        elif who.value or values["entry_due"]:
            field = "entry_person" if who.value else "entry_due"
            self.add_error(field, say("Only something to do has a person and a last day."))
        if values.get("replaces") and kind != EntryKind.DECISION:
            self.add_error("replaces", say("Only a decision can replace another one."))
        return values


class ObjectionForm(BaseForm):
    objection = _long_text(later("Objection"), later("Write what you object to."), longest=5000)


class ReopenForm(BaseForm):
    reopen_reason = _long_text(
        later("Reason for opening the minutes again"),
        later("Give the reason for opening the minutes again."),
        2,
        2000,
    )


class SearchForm(BaseForm):
    search = forms.CharField(
        label=later("Words or number"),
        required=False,
        widget=forms.TextInput(attrs={"type": "search"}),
    )
