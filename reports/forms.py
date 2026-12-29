from django import forms

from workshop.forms import BaseForm, LongTextField, version_field
from workshop.says import later

from .models import Colour

LONGEST = 20_000


def _colour(label):
    return forms.ChoiceField(
        label=label,
        choices=Colour.choices,
        error_messages={
            "required": later("{label}: choose a colour.", label=label),
            "invalid_choice": later("{label}: choose green, yellow or red.", label=label),
        },
    )


def _text(label, rows, **kwargs):
    return LongTextField(
        label=label,
        rows=rows,
        required=False,
        max_length=LONGEST,
        error_messages={
            "max_length": later(
                "{label}: at most {LONGEST} characters, please.", label=label, LONGEST=LONGEST
            )
        },
        **kwargs,
    )


class ReportForm(BaseForm):
    time = _colour(later("Time"))
    money = _colour(later("Money"))
    quality = _colour(later("Quality"))
    why_better = _text(
        later("Why better than suggested"),
        2,
        help_text=later("Only needed if you choose a better colour."),
    )
    text = _text(later("How it stands"), 8)
    next_steps = _text(later("What's planned next"), 5)
    version = version_field()
