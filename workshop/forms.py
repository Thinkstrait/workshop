import re
from decimal import Decimal

from django import forms

from .amounts import as_plain, hundredths
from .says import comma, is_german, later, plain_day, plain_number, read_day, say, shown


class BaseForm(forms.Form):
    """Marks every input with its data-testid and leaves all checking to the server,
    so that each refusal is explained in the same place."""

    use_required_attribute = False

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("label_suffix", "")
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if not field.widget.is_hidden:
                field.widget.attrs.setdefault("data-testid", name.replace("_", "-"))
        self.tidy()

    def tidy(self):
        """Days and numbers that were typed the German way are in .data like the others. To be called
        again when fields were added."""
        if not self.is_bound or not is_german():
            return
        tidied = {}
        for name, field in self.fields.items():
            if isinstance(field.widget, (DayInput, NumberInput)) and name in self.data:
                tidied[name] = field.widget.value_from_datadict(
                    self.data, self.files, self.add_prefix(name)
                )
        if tidied:
            self.data = self.data.copy()
            for name, value in tidied.items():
                self.data[name] = value  # not |=, a QueryDict keeps lists

    def reasons(self):
        """All reasons for a refusal, each one a full sentence."""
        return list(dict.fromkeys(reason for errors in self.errors.values() for reason in errors))


def text_field(label, missing=None, max_length=200, **kwargs):
    """A line of text; required when there is a sentence for the case that it's missing."""
    return forms.CharField(
        label=label,
        required=bool(missing),
        max_length=max_length,
        error_messages={
            "required": missing,
            "max_length": later(
                "{label}: at most {max_length} characters, please.",
                label=label,
                max_length=max_length,
            ),
        },
        **kwargs,
    )


# For a plain text input: the browser's date input shows days in its own way.
DAY = {"placeholder": later("YYYY-MM-DD"), "autocomplete": "off", "data-day": "", "maxlength": 10}


class DayInput(forms.DateInput):
    """Shows a day like 2027-05-14, in German like 14.05.2027, and understands both there. Behind it
    there is only the first way: forms and services never see the other one."""

    def __init__(self, attrs=None):
        super().__init__(format="%Y-%m-%d", attrs=DAY | (attrs or {}))

    def format_value(self, value):
        text = super().format_value(value)
        try:
            return shown(read_day(text)) if text and is_german() else text
        except ValueError:
            return text

    def value_from_datadict(self, data, files, name):
        return plain_day(super().value_from_datadict(data, files, name))


class NumberInput(forms.TextInput):
    """The same for numbers, with their comma. places: how many digits there can be behind it"""

    def __init__(self, attrs=None, places=2):
        super().__init__(attrs={"inputmode": "decimal", "autocomplete": "off"} | (attrs or {}))
        self.places = places

    def format_value(self, value):
        text = super().format_value(value)
        # What isn't a number stays as it was typed.
        return comma(text) if text and re.fullmatch(r"-?[0-9]*\.?[0-9]*", text) else text

    def value_from_datadict(self, data, files, name):
        typed = super().value_from_datadict(data, files, name)
        return typed and plain_number(typed, self.places)


def day_field(label, missing=None):
    """missing: a sentence for the case that it's empty, if it has to be there"""
    return forms.DateField(
        label=label,
        required=bool(missing),
        input_formats=["%Y-%m-%d"],
        widget=DayInput(),
        error_messages={
            "invalid": later("{label}: enter a day like 2027-05-14.", label=label),
            "required": missing,
        },
    )


class LongTextField(forms.CharField):
    """Several lines of text. Browsers send them with CRLF; we keep plain line feeds."""

    def __init__(self, *, rows=6, **kwargs):
        kwargs.setdefault("widget", forms.Textarea(attrs={"rows": rows}))
        super().__init__(**kwargs)

    def to_python(self, value):
        return super().to_python(value).replace("\r\n", "\n").replace("\r", "\n")


class NumberField(forms.CharField):
    """A number from 0 on, with a point or a comma. Strict, because 1.234,50 must not be taken for
    something else. most: how much there can be before the point"""

    def __init__(self, *, places, most, example, missing=None, **kwargs):
        """missing: a sentence for the case that it's empty, if it has to be there"""
        self.places, self.most, self.example = places, most, example
        kwargs.setdefault("widget", NumberInput(places=places))
        errors = {"required": missing}
        super().__init__(required=bool(missing), error_messages=errors, **kwargs)

    def clean(self, value):
        text = super().clean(value)
        if not text:
            return None
        match = re.fullmatch(r"(-?)([0-9]*)(?:[.,]([0-9]*))?", text)
        if not match or not (match[2] or match[3]):
            raise forms.ValidationError(
                say(
                    "{label}: enter a number like {example}.",
                    label=self.label,
                    example=self.example,
                )
            )
        if len(match[3] or "") > self.places:
            raise forms.ValidationError(
                say(
                    "{label}: at most {places} digits after the point, please.",
                    label=self.label,
                    places=self.places,
                )
            )
        number = Decimal(f"{match[2] or 0}.{match[3] or 0}")
        if match[1] and number:
            raise forms.ValidationError(
                say("{label}: this can't be less than 0.", label=self.label)
            )
        if number >= self.most + 1:
            raise forms.ValidationError(say("{label}: this is too large.", label=self.label))
        return self.result(number)

    def result(self, number):
        return number

    def prepare_value(self, value):
        return as_plain(value) if isinstance(value, Decimal) else value


class _Files(forms.ClearableFileInput):
    allow_multiple_selected = True


class FilesField(forms.FileField):
    """Any number of files up to a limit, as a list"""

    def __init__(self, *, most, what="files", **kwargs):
        self.most, self.what = most, what
        super().__init__(widget=_Files(), required=False, max_length=255, **kwargs)

    def clean(self, data, initial=None):
        uploads = [one for one in data or [] if one]
        if len(uploads) > self.most:
            raise forms.ValidationError(
                say(
                    "{label}: at most {most} {what}, please.",
                    label=self.label,
                    most=self.most,
                    what=self.what,
                )
            )
        for upload in uploads:
            if len(upload.name) > self.max_length:
                raise forms.ValidationError(
                    say("{label}: the name of a file is too long.", label=self.label)
                )
        return uploads


class MoneyField(NumberField):
    """Its value is in cents."""

    def __init__(self, **kwargs):
        options = {"places": 2, "most": 99_999_999, "example": "1234.50"}
        super().__init__(**options | kwargs)

    def result(self, number):
        return hundredths(number)

    def prepare_value(self, value):
        return f"{value // 100}.{value % 100:02}" if isinstance(value, int) else value


def percent_field(label, **kwargs):
    return NumberField(label=label, places=2, most=999, example=later("19 or 7.5"), **kwargs)


def version_field():
    """Which state of the thing the person had before their eyes when they opened the form."""
    return forms.IntegerField(
        required=False, widget=forms.HiddenInput(attrs={"autocomplete": "off"})
    )
